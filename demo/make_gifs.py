"""Render feature GIFs by driving the real window headless on a simulated clock.

    QT_QPA_PLATFORM=offscreen python demo/make_gifs.py [name ...]
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))

from PIL import Image, ImageDraw, ImageFont
from PyQt6.QtWidgets import QApplication

from emgine import ui
from emgine.lab import INPUTS
from emgine.sources import EmulatedEMGSource, EmulatorConfig, ManualEMGSource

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
        self.target = self.w  # the window that gets recorded
        self.fps, self.out_w = FPS, OUT_W

    def run(self, sec, caption=None, record=True):
        if caption is not None:
            self.caption = caption
        n_cap = round(1 / (self.fps * TICK))
        for i in range(round(sec / TICK)):
            self.clk.t += TICK
            self.w._tick()
            if self.w.lab:
                self.w.lab._tick()
            if record and i % n_cap == 0:
                self.app.processEvents()
                self._grab()

    def _grab(self):
        img = self.target.grab().toImage()
        img = img.convertToFormat(img.Format.Format_RGBA8888)
        pil = Image.frombuffer("RGBA", (img.width(), img.height()), bytes(img.constBits().asarray(img.sizeInBytes())), "raw", "RGBA", 0, 1).convert("RGB")
        bar = Image.new("RGB", (pil.width, 56), "#1f2328")
        ImageDraw.Draw(bar).text((24, 12), self.caption, fill="white", font=FONT)
        full = Image.new("RGB", (pil.width, pil.height + 56))
        full.paste(pil, (0, 0))
        full.paste(bar, (0, pil.height))
        self.frames.append(full.resize((self.out_w, round(full.height * self.out_w / full.width)), Image.LANCZOS))

    def calibrate_silently(self):
        self.run(1, record=False)
        self.w._calibrate()
        self.run(8.2, record=False)
        assert self.w.calibrated

    def save(self, name):
        path = os.path.join(OUT, name + ".gif")
        pal = [f.quantize(64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f in self.frames]
        pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / self.fps), loop=0, optimize=True)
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
    d.w._gesture("co_contraction"); d.run(2.4, "Co-contraction detected: wrist rotation mode")
    d.w._gesture("a_ramp"); d.run(3.0, "Wrist mode: A pronates")
    d.w._gesture("b_ramp"); d.run(3.2, "Wrist mode: B supinates")
    d.w._gesture("co_contraction"); d.run(2.4, "Co-contraction again: back to hand mode")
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


def kids(d):
    w = d.w
    w.source.stop()
    w.source = ManualEMGSource(EmulatorConfig(seed=3), clock=d.clk)
    w.source.start()
    w._build_chain(1000.0)
    w.source_box.setCurrentText(ui.SOURCES[1])
    w.audience_box.setCurrentText("Kids")
    d.run(1.5, "Kids view, no electrodes needed: hold the A key (or button) to squeeze muscle A")
    w.strength.setValue(80); w._hold(0, True); d.run(0.8, "Squeeze A: the hand closes on the ball"); w._hold(0, False)
    d.run(2.4, "Keep just the right force for 2 seconds")
    assert w.game.score == 1, w._gs
    w._hold(1, True); d.run(2.0, "Squeeze B opens the hand. Next: a fragile egg"); w._hold(1, False)
    d.run(1.0)  # pause: B fading while A rises would count as co-contraction
    w.strength.setValue(100); w._hold(0, True); d.run(0.8, "Squeeze too hard..."); w._hold(0, False)
    d.run(1.5, "The egg is crushed! Open the hand and try again")
    assert w._gs.crushed
    w._hold(1, True); d.run(2.2, "Open the hand"); w._hold(1, False)
    d.run(1.0)
    w.strength.setValue(70); w._hold(0, True); d.run(0.6, "This time squeeze gently"); w._hold(0, False)
    d.run(2.6, "Green zone: the egg survives. The force is also sent to a vibration motor")
    assert w.game.score == 2, w._gs


def manual(d):
    w = d.w
    w.source.stop()
    w.source = ManualEMGSource(EmulatorConfig(seed=5), clock=d.clk)
    w.source.start()
    w._build_chain(1000.0)
    w.source_box.setCurrentText(ui.SOURCES[1])
    w.audience_box.setCurrentText("General")
    d.run(1.5, "No electrodes: hold a key to seed a muscle. A = muscle A, B = muscle B, C = both")
    w._hold(0, True); d.run(3.0, "Hold A: activation builds, then ripples like a real sustained squeeze"); w._hold(0, False)
    d.run(2.0, "Release: it decays naturally, the hand keeps its position")
    w._hold(1, True); d.run(2.0, "Hold B: the hand opens"); w._hold(1, False)
    d.run(1.0)
    w._hold(2, True); d.run(0.6, "Hold C: both muscles together"); w._hold(2, False)
    d.run(1.6, "Co-contraction switches to wrist rotation")
    w._hold(0, True); d.run(2.0, "Hold A: the wrist twists"); w._hold(0, False)
    d.run(1.5)


def lab(d):
    w = d.w
    w._auto_demo()
    w._open_lab()
    lb = w.lab
    lb.timer.stop()
    lb.clock = d.clk
    d.target = lb
    d.fps = 4  # spectra change slowly; keeps the file small
    d.run(5.0, "Signal Lab: live spectrum after every filter stage. Raw = muscle band + a 50 Hz hum spike")
    lb._set(notch_on=False); d.run(3.0, "Notch OFF: the hum spike now passes through every later stage")
    lb._set(notch_on=True); d.run(2.0, "Notch back ON: the spike is cut")
    lb.tabs.setCurrentIndex(1); d.run(4.0, "Waterfall: a squeeze lights up 20-450 Hz, the hum is the bright line at 50 Hz")
    lb.tabs.setCurrentIndex(2); d.run(2.5, "Filter designer: response of the whole chain and the measured delay")
    lb._set(env_hz=3.0); d.run(2.5, "Smoother envelope (3 Hz): steadier, but the delay grows. Lines drag live too")
    lb._set(env_hz=8.0)
    lb.tabs.setCurrentIndex(3); d.run(14.0, record=False)
    d.run(6.0, "Sweep: a 1 mV sine rises 8-480 Hz. The dots are measured, the lines are theory")
    lb.input_box.setCurrentText(INPUTS[1]); lb.tabs.setCurrentIndex(4)
    d.run(4.0, "Graphic EQ: normal envelope (grey) and the EQ'd one (colour) while muscle bursts arrive")
    lb._set_eq((100, 100, 0, 0, 0, 0, 0, 0, 0, 0)); d.run(6.0, "Kill the muscle band (30-450 Hz): the envelope goes flat, no frequencies, no signal")


def demo(d):
    """Full walkthrough: calibrate, control, mode switch, artifact, hum, Signal Lab."""
    d.out_w, d.fps = 640, 6
    w = d.w
    d.run(1.0, "EMGine: two-channel sEMG to prosthetic hand. First, calibrate")
    w._calibrate()
    for sec, text in ((2.1, "Calibrate 1/3  Relax: captures rest level"), (2.5, "Calibrate 2/3  Squeeze Muscle A hard"), (2.7, "Calibrate 3/3  Squeeze Muscle B hard"), (1.2, "Each channel is now scaled to its own 0-100 % range")):
        d.run(sec, text)
    w._gesture("a_pulse"); d.run(2.4, "Squeeze A: envelope crosses threshold, hand closes")
    w._gesture("b_ramp"); d.run(3.4, "Squeeze B: hand opens, speed follows squeeze strength")
    w._gesture("co_contraction"); d.run(2.6, "A + B together: switch to wrist rotation")
    w._gesture("a_ramp"); d.run(3.0, "Wrist mode: A rotates the wrist")
    w._gesture("co_contraction"); d.run(2.4, "Co-contract again: back to hand mode")
    w._gesture("artifact"); d.run(3.5, "Electrode motion artifact: raw swings wildly, the hand stays still")
    w.stage_checks["notch_on"].setChecked(False); d.run(3.0, "Notch off: 50 Hz hum leaks into the envelope")
    w.stage_checks["notch_on"].setChecked(True); d.run(1.5, "Notch on: hum removed")
    w._open_lab(); lb = w.lab
    lb.timer.stop(); lb.clock = d.clk; d.target = lb; d.fps = 4
    d.run(4.0, "Signal Lab: spectrum after every stage, so each filter's job is visible")
    lb._set(notch_on=False); d.run(2.5, "Notch off: the 50 Hz spike survives every later stage")
    lb._set(notch_on=True); d.run(2.0, "Notch on: spike cut")
    lb.tabs.setCurrentIndex(1); d.run(3.5, "Waterfall: squeezes light up 20-450 Hz over time")


SCENES = {"00_demo": demo, "01_overview": overview, "02_proportional_control": proportional, "03_co_contraction_mode_switch": mode_switch,
          "04_filter_stages": filters, "05_artifact_rejection": artifact, "06_stage_inspector": inspector, "07_calibration": calibration,
          "08_kids_grasp_challenge": kids, "09_signal_lab": lab, "10_manual_keys": manual}

if __name__ == "__main__":
    app = QApplication([])
    os.makedirs(OUT, exist_ok=True)
    for name, fn in SCENES.items():
        if len(sys.argv) > 1 and name not in sys.argv[1:] and name[3:] not in sys.argv[1:]:
            continue
        d = Demo(app)
        fn(d)
        d.save(name)
