import logging
import os
import sys
from pathlib import Path


def main() -> int:
    for name in ("stdout", "stderr"):  # a windowed app has none, and some libraries print
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    if sys.argv[1:2] == ["--check"]:
        from .check import check

        return check(sys.argv[2:])

    # Imported here so the page-reading helpers do not load the window
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .one_copy import OneCopy
    from .storage import FOLDER
    from .theme import ICONS

    if sys.platform == "win32":  # its own picture on the taskbar
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFReader.App")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(f"{ICONS}/app.ico"))
    FOLDER.mkdir(parents=True, exist_ok=True)
    path = str(Path(sys.argv[1]).absolute()) if len(sys.argv) > 1 else ""
    copy = OneCopy(FOLDER)
    if not copy.first and copy.tell_the_other(path):
        return 0

    logging.basicConfig(
        filename=FOLDER / "log.txt",
        filemode="w",
        level=logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    sys.excepthook = lambda *error: logging.error("unexpected error", exc_info=error)
    from .window import Window

    window = Window()
    window.show()
    if path:
        window.open_file(path)
    copy.when_started_again(window.come_forward)
    try:
        return app.exec()
    finally:
        copy.close()


if __name__ == "__main__":
    sys.exit(main())
