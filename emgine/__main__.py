import sys

from PyQt6.QtWidgets import QApplication

from .ui import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


main()
