import argparse
import sys

from PyQt6.QtWidgets import QApplication

from .ui import MainWindow


def main() -> None:
    ap = argparse.ArgumentParser(prog="emgine", description="Dual-channel sEMG myoelectric control demo")
    ap.add_argument("--kiosk", action="store_true", help="unattended exhibit: fullscreen, kids view, manual source, grasp challenges (Esc quits)")
    ap.add_argument("--text-scale", type=float, default=1.0, help="scale interface text, e.g. 1.5 (plot labels keep their size)")
    args = ap.parse_args()
    if not 0.5 <= args.text_scale <= 3.0:
        ap.error("--text-scale must be between 0.5 and 3")
    app = QApplication(sys.argv[:1])
    font = app.font()
    font.setPointSizeF(font.pointSizeF() * args.text_scale)
    app.setFont(font)
    win = MainWindow()
    if args.kiosk:
        win.start_kiosk()
    else:
        win.connect_manual()
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
