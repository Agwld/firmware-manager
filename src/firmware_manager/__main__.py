"""Entry point: `python -m firmware_manager` or the packaged .exe."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sufst-fm", description="SUFST Firmware Manager")
    parser.add_argument("--simulate", action="store_true", help="use the simulated flasher (no hardware)")
    args, qt_args = parser.parse_known_args(argv)

    from PySide6.QtWidgets import QApplication

    from .config import APP_NAME, Settings
    from .ui.main_window import MainWindow
    from .ui.state import AppState
    from .ui.theme import STYLESHEET, apply_palette

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    apply_palette(app)

    settings = Settings.load()
    if args.simulate:
        settings.backend = "simulated"
    state = AppState(settings=settings)
    win = MainWindow(state)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
