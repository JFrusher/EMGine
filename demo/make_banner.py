"""Animated pipeline banner: noisy raw EMG flows through the filter stages into a hand-closing bar.

    python demo/make_banner.py
"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import signal

W, H, N = 1000, 260, 60
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "gifs", "banner.gif")
FONT = ImageFont.load_default(size=18)
rng = np.random.default_rng(1)

fs, T = 1000, 6.0
t = np.arange(int(fs * T)) / fs
burst = np.clip(np.sin(np.pi * t / T) ** 2 * 1.2 - 0.1, 0, 1) * (np.sin(2 * np.pi * 0.5 * t) > -0.3)
raw = burst * rng.normal(0, 1, t.size) + 0.5 * np.sin(2 * np.pi * 50 * t) + 0.6 * np.sin(2 * np.pi * 1.2 * t)
hp = signal.sosfilt(signal.butter(2, 15, "hp", fs=fs, output="sos"), raw)
nt = signal.lfilter(*signal.iirnotch(50, 30, fs=fs), hp)
bp = signal.sosfilt(signal.butter(2, [20, 450], "bp", fs=fs, output="sos"), nt)
env = signal.sosfilt(signal.butter(2, 6, "lp", fs=fs, output="sos"), np.abs(bp))
env = env / env.max()
STAGES = [("Raw", raw, "#8b949e"), ("High-pass", hp, "#58a6ff"), ("Notch 50 Hz", nt, "#d29922"), ("Band-pass", bp, "#3fb950"), ("Envelope", env, "#f78166")]
BW = W // len(STAGES)
frames = []
for f in range(N):
    i0 = int(f / N * (t.size - 600))
    im = Image.new("RGB", (W, H), "#0d1117")
    d = ImageDraw.Draw(im)
    for k, (name, y, col) in enumerate(STAGES):
        x0 = k * BW
        d.rounded_rectangle((x0 + 6, 8, x0 + BW - 6, 190), 10, outline="#30363d", fill="#161b22")
        seg = y[i0:i0 + 600][::4]
        sc = 70 / max(np.abs(y).max(), 1e-9)
        pts = [(x0 + 14 + j * (BW - 28) / len(seg), 99 - float(v) * sc) for j, v in enumerate(seg)]
        d.line(pts, fill=col, width=2)
        d.text((x0 + BW / 2, 206), name, fill="#e6edf3", font=FONT, anchor="mm")
        if k:
            d.polygon([(x0 - 4, 92), (x0 + 6, 99), (x0 - 4, 106)], fill="#8b949e")
    lvl = float(env[i0 + 599])
    d.rounded_rectangle((20, 232, W - 20, 248), 8, fill="#21262d")
    d.rounded_rectangle((20, 232, 20 + (W - 40) * lvl, 248), 8, fill="#f78166")
    d.text((W / 2, 222), f"hand closure {lvl * 100:3.0f} %", fill="#8b949e", font=ImageFont.load_default(size=12), anchor="mm")
    frames.append(im.quantize(32, dither=Image.Dither.NONE))
frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=80, loop=0, optimize=True)
print(OUT, os.path.getsize(OUT) // 1000, "KB")
