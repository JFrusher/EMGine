import numpy as np
import pytest

from emgine.dsp import EMGPipeline
from emgine.recorder import Recorder
from emgine.sources import EmulatedEMGSource, EmulatorConfig, PacketProtocol, ReplayEMGSource
from emgine.calibration import Calibration
from emgine.dsp import PipelineConfig


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def make(**cfg):
    clk = Clock()
    src = EmulatedEMGSource(EmulatorConfig(seed=1, **cfg), clock=clk)
    src.start()
    return src, clk


def stream(src, clk, sec):
    out = []
    for _ in range(int(sec * 50)):
        clk.t += 0.02
        x = src.read()
        if len(x):
            out.append(x)
    return np.concatenate(out)


def env_of(x):
    return EMGPipeline().process(x).env


def test_emits_chunked_dual_channel_at_configured_rate():
    src, clk = make()
    clk.t = 0.02
    x = src.read()
    assert x.shape == (20, 2)
    assert src.read().shape == (0, 2)  # nothing new until the next chunk is due


def test_total_samples_match_fs():
    src, clk = make(fs=500.0)
    assert len(stream(src, clk, 3)) == pytest.approx(1500, abs=1)


def test_squeeze_raises_only_its_channel_and_co_raises_both():
    src, clk = make()
    rest = env_of(stream(src, clk, 2))[1000:].mean(0)
    src.trigger("a_max")
    a = env_of(stream(src, clk, 3))
    assert a[600:2300, 0].mean() > 10 * rest[0] and a[600:2300, 1].mean() < 3 * rest[1]
    src.trigger("co_contraction")
    co = env_of(stream(src, clk, 2))
    assert (co.max(0) > 8 * rest).all()


def test_mains_hum_present_and_switchable():
    src, clk = make()
    def hum_band(x):
        spec = np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x))))
        f = np.fft.rfftfreq(len(x), 1 / 1000)
        return spec[(f > 48) & (f < 52)].max()

    with_hum = hum_band(stream(src, clk, 4))
    src.hum_hz = 0
    assert hum_band(stream(src, clk, 4)) < 0.1 * with_hum


def test_artifact_is_rejected_by_pipeline_but_visible_raw():
    src, clk = make()
    pipe = EMGPipeline()
    pipe.process(stream(src, clk, 2))  # warm filters up on the baseline first
    src.trigger("artifact")
    x = stream(src, clk, 2)
    assert np.abs(x[:, 0] - x[:, 0].mean()).max() > 1.0  # large in raw mV
    assert Calibration.default().normalise(pipe.process(x).env).max() < 0.1  # no false squeeze
    assert len(src.pop_artifact_times()) == 1 and src.pop_artifact_times() == []


def test_script_and_unknown_gesture():
    src, clk = make()
    assert src.play_script(("a_pulse", "artifact"), gap_s=1.0) == pytest.approx(0.6 + 1 + 1 + 1)
    with pytest.raises(ValueError):
        src.trigger("wave")


def test_read_before_start_raises():
    with pytest.raises(RuntimeError):
        EmulatedEMGSource().read()


def test_ble_binary_decode_with_header_and_scale():
    p = PacketProtocol(characteristic_uuid="x", header_bytes=4, scale_mv=0.5)
    data = bytes(4) + np.array([[2, -4], [6, 8]], dtype="<i2").tobytes()
    np.testing.assert_allclose(p.decode(data), [[1, -2], [3, 4]])


def test_ble_big_endian_unsigned_with_offset():
    p = PacketProtocol(characteristic_uuid="x", dtype="uint16", endianness="big", offset_counts=2048, scale_mv=0.001)
    np.testing.assert_allclose(p.decode(np.array([2048, 3048], dtype=">u2").tobytes()), [[0, 1.0]])


def test_ble_ascii_decode_takes_last_two_columns():
    p = PacketProtocol(characteristic_uuid="x", encoding="ascii", scale_mv=0.1)
    np.testing.assert_allclose(p.decode(b"1,10,20;2,30,40"), [[1, 2], [3, 4]])


def test_ble_malformed_packet_raises():
    p = PacketProtocol(characteristic_uuid="x")
    with pytest.raises(ValueError):
        p.decode(b"\x01\x02\x03")
    with pytest.raises(ValueError):
        PacketProtocol(characteristic_uuid="x", encoding="ascii").decode(b"5")


def test_protocol_loads_json_and_yaml():
    j = PacketProtocol.load("configs/ble_default.json")
    y = PacketProtocol.load("configs/ble_ascii_example.yaml")
    assert j.header_bytes == 4 and y.encoding == "ascii" and y.offset_counts == 2048
    e = PacketProtocol.load("configs/ble_esp32_myoware.json")
    assert e.dtype == "uint16" and e.offset_counts == 2048


def test_record_then_replay_roundtrip(tmp_path):
    src, clk = make()
    x = stream(src, clk, 1)
    rec = Recorder(str(tmp_path), 1000.0, PipelineConfig(), Calibration.default())
    rec.write(x, np.zeros_like(x), np.zeros_like(x))
    path = rec.close([])
    assert rec.json_path.exists()
    clk2 = Clock()
    rp = ReplayEMGSource(str(path), clock=clk2)
    rp.start()
    clk2.t = 0.5
    y = rp.read()
    assert rp.fs == 1000 and y.shape == (500, 2)
    np.testing.assert_allclose(y, x[:500], atol=1e-4)


def test_manual_source_follows_levels_per_channel():
    from emgine.sources import ManualEMGSource

    clk = Clock()
    src = ManualEMGSource(EmulatorConfig(seed=1), clock=clk)
    src.start()
    stream(src, clk, 2)
    src.levels[0] = 1.0
    env = env_of(np.concatenate([stream(src, clk, 3)]))
    act = Calibration.default().normalise(env[-1000:]).mean(0)
    assert 0.6 < act[0] <= 1.0 and act[1] < 0.1  # full A key ~ full-scale activation, B untouched
    assert not src.scripted and EmulatedEMGSource().scripted


def _mat(tmp_path, **extra):
    from scipy.io import savemat

    x = np.arange(40, dtype=float).reshape(20, 2)
    savemat(tmp_path / "s.mat", {"emg": np.column_stack([x, -x]), **extra})
    return str(tmp_path / "s.mat")


def test_replay_mat_picks_channels_and_reads_frequency(tmp_path):
    clk = Clock()
    rp = ReplayEMGSource(_mat(tmp_path, frequency=np.array([[2000]])), clock=clk, channels=(1, 2))
    rp.start()
    clk.t = 0.02  # one 40-sample chunk at 2 kHz
    y = rp.read()
    assert rp.fs == 2000 and y.shape == (40, 2) and y[1, 0] == 3.0 and y[1, 1] == -2.0


def test_replay_mat_errors_are_loud(tmp_path):
    with pytest.raises(ValueError, match="frequency"):
        ReplayEMGSource(_mat(tmp_path))
    with pytest.raises(ValueError, match="channels"):
        ReplayEMGSource(_mat(tmp_path), fs=1000, channels=(0, 9))


def test_calibration_from_envelope_and_flat_recording_rejected():
    env = np.concatenate([np.full((800, 2), 0.02), np.full((200, 2), 0.5)])
    cal = Calibration.from_envelope(env)
    assert cal.rest == pytest.approx((0.02, 0.02)) and cal.peak == pytest.approx((0.5, 0.5))
    with pytest.raises(ValueError):
        Calibration.from_envelope(np.full((1000, 2), 0.02))


def test_test_signal_sweep_gain_matches_theory():
    from emgine.dsp import gain_at, response
    from emgine.sources import TestSignalSource

    clk = Clock()
    src = TestSignalSource("sweep", clock=clk)
    src.start()
    pipe, cfg, pts = EMGPipeline(), PipelineConfig(), []
    for _ in range(1000):  # 20 s
        clk.t += 0.02
        x = src.read()
        if len(x):
            pts.append((pipe.process(x), src.last_phase))
    bp = np.concatenate([o.bp[:, 0] for o, _ in pts])
    ph = np.concatenate([p for _, p in pts])
    for i in (4000, 6000, 12000, 15000):  # 0.3 s lock-in windows on the sweep, away from the 50 Hz notch (too narrow to follow a chirp)
        w = slice(i, i + 300)
        f = np.mean(np.diff(ph[w])) * 1000 / (2 * np.pi)
        want = response(cfg, np.array([f]))["bp"][0]
        assert gain_at(bp[w], ph[w]) == pytest.approx(want, abs=0.05)


def test_manual_tap_builds_and_falls_naturally():
    from emgine.sources import ManualEMGSource

    clk = Clock()
    src = ManualEMGSource(EmulatorConfig(seed=1), clock=clk)
    src.start()
    src.levels[0] = 1.0
    clk.t = 0.1
    src.read()
    src.levels[0] = 0.0  # 100 ms tap
    lvl = []
    for _ in range(40):
        clk.t += 0.02
        src.read()
        lvl.append(src._lvl[0])
    assert 0.3 < max(lvl) < 0.7  # rounded burst, not a square pulse
    assert lvl[-1] < 0.5 * max(lvl)  # and it fades


def test_held_manual_squeeze_builds_then_ripples_instead_of_a_flat_plateau():
    from emgine.sources import ManualEMGSource

    src = ManualEMGSource()
    src._reset_state()
    src.levels[0] = 1.0
    lvl = src._activation(np.arange(3000) / src.fs)[:, 0]
    held = lvl[1000:]
    assert lvl[0] < 0.1 and held.min() > 0.7  # builds up, stays on
    assert held.max() - held.min() > 0.05  # but never sits flat
