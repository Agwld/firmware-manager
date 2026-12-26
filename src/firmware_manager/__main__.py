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
    parser.add_argument("--check", action="store_true",
                        help="check this copy has everything it needs (LibOpenBLT, OpenOCD, CAN drivers), "
                             "then exit: 0 if so")
    args, qt_args = parser.parse_known_args(argv)
    if args.check:
        return check()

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


def check() -> int:
    """What a packaged copy needs, loaded for real. CI runs it on the built .exe, since a
    missing DLL or a python-can driver PyInstaller didn't see would only show at the track."""
    import importlib

    from .config import Settings
    from .flasher.libopenblt import library_version
    from .flasher.stlink import find_openocd

    problems = []
    try:
        library_version(Settings())
    except Exception as exc:
        problems.append(f"LibOpenBLT: {exc}")
    if find_openocd() is None:
        problems.append("OpenOCD: not found")
    for mod in ("can.interfaces.pcan",):   # PEAK, what the team uses; the others are optional
        try:
            importlib.import_module(mod)
        except Exception as exc:
            problems.append(f"{mod}: {exc}")
    from .ui import theme   # resources (fonts, logo) packaged
    del theme
    text = "\n".join(problems) or "OK"
    try:
        from .config import user_data_dir
        (user_data_dir() / "check.txt").write_text(text + "\n", encoding="utf-8")   # no console on Windows
    except OSError:
        pass
    if sys.stdout:
        print(text)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
