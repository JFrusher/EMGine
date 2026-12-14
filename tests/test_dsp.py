from dataclasses import replace

import numpy as np
import pytest

from emgine.dsp import EMGPipeline, PipelineConfig

FS = 1000.0


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def tone(f, sec=5.0, amp=1.0):
    t = np.arange(int(sec * FS)) / FS
    return np.column_stack([amp * np.sin(2 * np.pi * f * t)] * 2)


def test_chunked_equals_one_shot():
    x = np.random.default_rng(1).standard_normal((3000, 2)) + 0.5
    whole = EMGPipeline().process(x)
    p = EMGPipeline()
    parts = [p.process(x[i:i + n]) for i, n in zip(np.cumsum([0, 7, 20, 50, 333, 1]), [7, 20, 50, 333, 1, 2589])]
    for stage in range(5):
        np.testing.assert_allclose(np.concatenate([q[stage] for q in parts]), whole[stage], atol=1e-9)


def test_highpass_removes_dc_and_slow_drift():
    out = EMGPipeline().process(tone(0.3, amp=1.0) + 2.0)
    assert rms(out.hp[2000:]) < 0.02


def test_notch_kills_mains_but_hp_alone_does_not():
    out = EMGPipeline().process(tone(50.0))
    assert rms(out.notch[2000:]) < 0.05 * rms(out.hp[2000:])


def test_bypass_passes_input_through():
    cfg = PipelineConfig(hp_on=False, notch_on=False, bp_on=False)
    x = tone(50.0, sec=1)
    out = EMGPipeline(cfg).process(x)
    np.testing.assert_array_equal(out.hp, x)
    np.testing.assert_array_equal(out.notch, x)
    np.testing.assert_array_equal(out.bp, x)


def test_toggle_live_keeps_state_continuous():
    x = tone(80.0, sec=2)
    ref = EMGPipeline().process(x)
    p = EMGPipeline()
    p.process(x[:1000])
    p.configure(replace(p.cfg, notch_on=False))
    p.process(x[1000:1500])
    p.configure(replace(p.cfg, notch_on=True))
    b = p.process(x[1500:])
    np.testing.assert_allclose(b.notch, ref.notch[1500:], atol=1e-9)  # state kept running while bypassed


def test_bandpass_high_edge_is_clamped_below_nyquist():
    cfg = PipelineConfig(fs=500.0)
    assert cfg.bp_hi_eff < 250.0
    out = EMGPipeline(cfg).process(np.random.default_rng(0).standard_normal((1000, 2)))
    assert np.isfinite(out.bp).all()


def test_invalid_config_raises():
    with pytest.raises(ValueError):
        PipelineConfig(fs=100.0, notch_hz=60.0)
    with pytest.raises(ValueError):
        EMGPipeline().process(np.zeros((10, 3)))


def test_envelope_tracks_amplitude_and_is_nonnegative():
    rng = np.random.default_rng(2)
    quiet = rng.standard_normal((1500, 2)) * 0.05
    loud = rng.standard_normal((1500, 2)) * 0.5
    out = EMGPipeline().process(np.vstack([quiet, loud]))
    assert out.env.min() >= 0
    assert out.env[2500:].mean() > 5 * out.env[1000:1400].mean()


def test_smoothing_off_returns_rectified_signal():
    out = EMGPipeline(PipelineConfig(smooth_on=False)).process(np.random.default_rng(3).standard_normal((500, 2)))
    np.testing.assert_allclose(out.env, np.abs(out.bp))


def test_no_startup_transient_on_dc_offset_input():
    """Filters start in steady state for x[0]: a constant input must give ~0 out of every stage."""
    out = EMGPipeline().process(np.column_stack([np.full(500, 0.4), np.full(500, -0.7)]))
    assert np.abs(out.hp).max() < 1e-9 and np.abs(out.bp).max() < 1e-9 and out.env.max() < 1e-9
