"""Render feature GIFs by driving the real window headless on a simulated clock.

    QT_QPA_PLATFORM=offscreen python demo/make_gifs.py [name ...]
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw, ImageFont
from PyQt6.QtWidgets import QApplication

from emgine import ui
from emgine.sources import EmulatedEMGSource

OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "gifs")
FPS, TICK = 8, 0.02  # capture rate; simulated tick (50 Hz)
SIZE = (1360, 840)
OUT_W = 880
FONT = ImageFont.load_default(size=26)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class Demo:
    def __init__(self, app):
        self.app, self.frames, self.caption = app, [], ""
        self.clk = Clock()
        self.w = ui.MainWindow()
        self.w.timer.stop()
        self.w.resize(*SIZE)
        self.w.source = EmulatedEMGSource(clock=self.clk)
        self.w.source.start()
        self.w._build_chain(1000.0)
        self.w._set_emulator_enabled(True)
        self.w.connect_btn.setText("Disconnect")
        self.w.show()

    def run(self, sec, caption=None, record=True):
        if caption is not None:
            self.caption = caption
        n_cap = round(1 / (FPS * TICK))
        for i in range(round(sec / TICK)):
            self.clk.t += TICK
            self.w._tick()
            if record and i % n_cap == 0:
                self.app.processEvents()
                self._grab()

    def _grab(self):
        img = self.w.grab().toImage().convertToFormat(self.w.grab().toImage().Format.Format_RGBA8888)
        pil = Image.frombuffer("RGBA", (img.width(), img.height()), bytes(img.constBits().asarray(img.sizeInBytes())), "raw", "RGBA", 0, 1).convert("RGB")
        bar = Image.new("RGB", (pil.width, 56), "#1f2328")
        ImageDraw.Draw(bar).text((24, 12), self.caption, fill="white", font=FONT)
        full = Image.new("RGB", (pil.width, pil.height + 56))
        full.paste(pil, (0, 0))
        full.paste(bar, (0, pil.height))
        self.frames.append(full.resize((OUT_W, round(full.height * OUT_W / full.width)), Image.LANCZOS))

    def calibrate_silently(self):
        self.run(1, record=False)
        self.w._calibrate()
        self.run(8.2, record=False)
        assert self.w.calibrated

    def save(self, name):
        path = os.path.join(OUT, name + ".gif")
        pal = [f.quantize(64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f in self.frames]
        pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / FPS), loop=0, optimize=True)
        print(f"{name}.gif  {len(self.frames)} frames  {os.path.getsize(path) / 1e6:.1f} MB")
        self.w.close()


def overview(d):
    d.calibrate_silently()
    d.run(1.5, "Emulated dry-electrode sEMG: two channels at 1 kHz, filtered live in four stages")
    d.w._gesture("a_pulse"); d.run(2.2, "Muscle A squeeze: envelope crosses threshold, hand closes")
    d.w._gesture("a_pulse"); d.run(2.2)
    d.w._gesture("b_ramp"); d.run(3.4, "Muscle B squeeze: hand opens, speed follows squeeze strength")
    d.w._gesture("co_contraction"); d.run(2.6, "Co-contraction (A + B together): switches to wrist rotation mode")
    d.w._gesture("a_ramp"); d.run(3.2, "Now Muscle A rotates the wrist")
    d.w._gesture("co_contraction"); d.run(2.6, "Co-contract again: back to hand open / close")


def proportional(d):
    d.calibrate_silently()
    d.run(1.2, "Velocity-proportional control: harder squeeze = faster hand")
    d.w.style_box.setCurrentText("Proportional")
    d.w._gesture("a_proportional"); d.run(4.2, "Muscle A in steps of 30 %, 60 %, 90 %: grip closes faster each step")
    d.run(0.8)
    d.w._gesture("b_proportional"); d.run(4.2, "Muscle B in the same steps: hand opens")


def mode_switch(d):
    d.calibrate_silently()
    d.run(1.0, "Standard two-site scheme: co-contraction switches the controlled joint")
    d.w._gesture("a_ramp"); d.run(2.8, "Hand mode: A closes the hand")
    d.w._gesture("co_contraction"); d.run(2.4, "Co-contraction detected -> WRIST ROTATION mode")
    d.w._gesture("a_ramp"); d.run(3.0, "Wrist mode: A pronates")
    d.w._gesture("b_ramp"); d.run(3.2, "Wrist mode: B supinates")
    d.w._gesture("co_contraction"); d.run(2.4, "Co-contraction again -> back to HAND mode")
    d.w._gesture("b_ramp"); d.run(3.0, "B opens the hand again")


def filters(d):
    d.calibrate_silently()
    d.w._gesture("a_proportional")
    d.run(2.0, "Stage 1-2: high-pass 15 Hz removes drift, 50 Hz notch removes mains hum")
    d.w.stage_checks["notch_on"].setChecked(False); d.run(3.0, "Notch OFF: hum leaks through, resting Muscle B reads ~25 % with no squeeze")
    d.w.stage_checks["notch_on"].setChecked(True); d.run(1.5, "Notch back ON: hum gone")
    d.w.stage_checks["hp_on"].setChecked(False); d.run(3.0, "High-pass OFF: baseline wander and DC offset return")
    d.w.stage_checks["hp_on"].setChecked(True)
    d.w.stage_checks["smooth_on"].setChecked(False); d.run(3.0, "Envelope smoothing OFF: raw rectified signal, jittery control input")
    d.w.stage_checks["smooth_on"].setChecked(True)
    d.w.hum_box.setCurrentIndex(1); d.run(3.0, "Emulator hum switched to 60 Hz, notch still 50 Hz: mismatch shows")
    d.w.notch_box.setCurrentText("60"); d.run(2.5, "Notch retuned to 60 Hz: clean again")


def artifact(d):
    d.calibrate_silently()
    d.run(1.2, "Dry electrodes pick up motion artifact: large, slow, low-frequency")
    d.w._gesture("artifact"); d.run(3.5, "Filters ON: raw swings +-2 mV, envelope stays quiet, hand does not move")
    d.w.stage_checks["hp_on"].setChecked(False); d.w.stage_checks["bp_on"].setChecked(False)
    d.run(1.0, "Now high-pass and band-pass OFF")
    d.w._gesture("artifact"); d.run(3.5, "Filters OFF: artifact leaks through and triggers false co-contractions")


def inspector(d):
    d.calibrate_silently()
    d.w._gesture("a_ramp")
    for i, text in enumerate(("Raw input", "High-pass", "Notch", "Band-pass", "Rectified envelope"), start=1):
        d.w.view_box.setCurrentIndex(i)
        d.run(2.0, f"Stage inspector: {text}")
    d.w.view_box.setCurrentIndex(0); d.run(1.5, "Back to the stacked view of all stages")


def calibration(d):
    d.run(1.0, "Calibration: normalise each channel to its own rest and max squeeze")
    d.w._calibrate()
    for sec, text in ((2.1, "1/3  Relax both muscles: captures rest level"), (2.5, "2/3  Squeeze Muscle A as hard as possible"), (2.7, "3/3  Squeeze Muscle B as hard as possible")):
        d.run(sec, text)
    d.run(1.8, "Done: activation is now 0-100 % of each muscle's own range")


SCENES = {"01_overview": overview, "02_proportional_control": proportional, "03_co_contraction_mode_switch": mode_switch,
          "04_filter_stages": filters, "05_artifact_rejection": artifact, "06_stage_inspector": inspector, "07_calibration": calibration}

if __name__ == "__main__":
    app = QApplication([])
    os.makedirs(OUT, exist_ok=True)
    for name, fn in SCENES.items():
        if len(sys.argv) > 1 and name not in sys.argv[1:] and name[3:] not in sys.argv[1:]:
            continue
        d = Demo(app)
        fn(d)
        d.save(name)
