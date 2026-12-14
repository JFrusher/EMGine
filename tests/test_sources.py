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
