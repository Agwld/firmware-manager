"""Entry point: `python -m firmware_manager` or the packaged .exe."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sufst-fm", description="SUFST Firmware Manager")
    parser.add_argument("--simulate", action="store_true", help="use the simulated flasher (no hardware)")
    parser.add_argument("--program", nargs="?", const="", metavar="BOARD_OR_FOLDER",
                        help="open the program dialog for the newest build of a board's repo (default: the "
                             "current folder), e.g. from a VS Code task")
    parser.add_argument("--file", help="with --program: this file instead of the newest build")
    args, qt_args = parser.parse_known_args(argv)

    import os

    from PySide6.QtWidgets import QApplication

    from . import handoff

    from .config import APP_NAME, Settings
    from .ui.main_window import MainWindow
    from .ui.state import AppState

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    # 2K laptops usually run at 125-175 %: scale exactly rather than rounding, so nothing is resampled
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0], *qt_args])
    program = args.program is not None
    payload = handoff.request(program, args.program or None, os.getcwd(), args.file)
    if handoff.send(payload):   # already running: that copy takes it (two would fight over the adapter)
        return 0
    app.setEffectEnabled(Qt.UI_FadeTooltip, True)   # tooltips fade in instead of popping
    app.setEffectEnabled(Qt.UI_FadeMenu, True)        # and menus
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")

    settings = Settings.load()
    if args.simulate:
        settings.backend = "simulated"
    state = AppState(settings=settings)
    win = MainWindow(state)
    win.show()
    win.handoff = handoff.serve(win, win.handle_request)
    if program:
        import json
        from PySide6.QtCore import QTimer
        QTimer.singleShot(300, lambda: win.handle_request(json.loads(payload)))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
