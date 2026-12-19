"""Set up a board's development environment the first time; afterwards just open it."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QWidget

from .. import devenv
from . import theme
from .sheet import Section, Sheet, notify
from .workers import CallJob


def open_dev_environment(board, settings, parent=None) -> None:
    path = settings.workspaces.get(board.id)
    if devenv.is_workspace(path):
        devenv.open_workspace(Path(path))
        return
    DevEnvSheet(board, settings, parent).exec()


class DevEnvSheet(Sheet):
    def __init__(self, board, settings, parent=None):
        super().__init__(f"Set up {board.name} for development", parent=parent, width=520)
        self.board, self.s = board, settings
        self.parent_dir = devenv.default_parent()

        where = Section()
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self.folder = QLabel()
        h.addWidget(self.folder, 1)
        change = QPushButton("Change…")
        change.setCursor(Qt.PointingHandCursor)
        change.clicked.connect(self._pick)
        h.addWidget(change)
        where.row("folder", "Folder", row)
        self.add(where)

        need = Section("Tools")
        self.tools = devenv.check_tools()
        for t in self.tools:
            state = QLabel("Installed" if t.found else "Will be installed")
            state.setStyleSheet(f"color:{theme.GOOD if t.found else theme.P.muted};")
            need.row(t.command, t.name, state)
        self.add(need)

        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.hide()
        self.add(self.status)

        self.button("Cancel", self.reject)
        self.go = self.button("Set up and open", self._start, primary=True)
        self._show_folder()

    def _dest(self) -> Path:
        return devenv.folder_for(self.parent_dir, self.board.repo)

    def _show_folder(self) -> None:
        self.folder.setText(str(self._dest()))

    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Where should the code go?", str(self.parent_dir))
        if d:
            self.parent_dir = Path(d)
            self._show_folder()

    def _work(self) -> Path:
        for t in self.tools:
            if not t.found:
                devenv.install(t)
        dest = self._dest()
        if not devenv.is_workspace(dest):
            devenv.clone(self.board.repo, dest, self.s.github_token)
        return dest

    def _start(self) -> None:
        self.go.setEnabled(False)
        self.status.setText("Setting up… this can take a few minutes the first time.")
        self.status.show()
        self.adjustSize()
        job = CallJob(self._work)
        job.signals.done.connect(self._done)
        job.signals.failed.connect(self._failed)
        self._job = job
        QThreadPool.globalInstance().start(job)

    def _done(self, dest: Path) -> None:
        self.s.workspaces[self.board.id] = str(dest)
        self.s.save()
        devenv.open_workspace(dest)
        self.accept()

    def _failed(self, exc) -> None:
        self.go.setEnabled(True)
        self.status.hide()
        notify(self, "Setup didn't finish", str(exc), "error")
