"""BLE sEMG receiver. bleak runs on its own thread; the UI only polls a queue."""
from __future__ import annotations

import asyncio
import json
import queue
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .base import EMGSource


@dataclass(frozen=True)
class PacketProtocol:
    """Byte layout of one notification: [header_bytes][ch A, ch B] x k samples (interleaved)."""

    characteristic_uuid: str
    sample_rate_hz: float = 1000.0
    service_uuid: str | None = None  # optional scan filter
    encoding: str = "binary"  # binary | ascii ("ts,a,b;ts,a,b" or one "a,b" per line)
    dtype: str = "int16"  # any numpy dtype name, binary only
    endianness: str = "little"
    header_bytes: int = 0  # e.g. 4 for a uint32 timestamp
    scale_mv: float = 1.0  # mV per count
    offset_counts: float = 0.0  # subtract for unsigned ADCs (mid-scale)

    def __post_init__(self) -> None:
        if self.encoding not in ("binary", "ascii") or self.endianness not in ("little", "big"):
            raise ValueError("encoding must be binary|ascii and endianness little|big")
        np.dtype(self.dtype)  # raises TypeError on unknown dtype

    @classmethod
    def load(cls, path: str) -> "PacketProtocol":
        p = Path(path)
        if p.suffix in (".yml", ".yaml"):
            import yaml

            cfg = yaml.safe_load(p.read_text())
        else:
            cfg = json.loads(p.read_text())
        return cls(**cfg)

    def decode(self, data: bytes) -> np.ndarray:
        """One notification -> (k, 2) mV. Raises ValueError on a malformed packet."""
        if self.encoding == "ascii":
            rows = [r for r in re.split(r"[;\n]", data.decode("ascii")) if r.strip()]
            counts = np.array([[float(v) for v in r.split(",")][-2:] for r in rows], dtype=np.float64)
            if counts.ndim != 2 or counts.shape[1] != 2:
                raise ValueError(f"ascii packet needs >= 2 comma-separated values per sample: {data!r}")
        else:
            dt = np.dtype(self.dtype).newbyteorder("<" if self.endianness == "little" else ">")
            body = data[self.header_bytes:]
            if not body or len(body) % (dt.itemsize * 2):
                raise ValueError(f"payload of {len(body)} bytes is not a whole number of 2 x {dt} samples")
            counts = np.frombuffer(body, dtype=dt).reshape(-1, 2).astype(np.float64)
        return (counts - self.offset_counts) * self.scale_mv


def scan(timeout: float = 4.0, service_uuid: str | None = None) -> list[tuple[str, str]]:
    """Blocking scan -> [(name, address)]; call from a worker thread."""
    from bleak import BleakScanner

    found = asyncio.run(BleakScanner.discover(timeout=timeout, service_uuids=[service_uuid] if service_uuid else None))
    return [(d.name or "?", d.address) for d in found]


class BleEMGSource(EMGSource):
    def __init__(self, address: str, protocol: PacketProtocol) -> None:
        self.address, self.protocol, self.fs = address, protocol, protocol.sample_rate_hz
        self._q: queue.SimpleQueue[np.ndarray] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None

    def start(self) -> None:
        self._stop.clear()
        self._error = None
        self.status = "connecting"
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True, name="ble")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.status = "disconnected"

    def read(self) -> np.ndarray:
        if self._error:
            raise self._error
        chunks = []
        while not self._q.empty():
            chunks.append(self._q.get())
        return np.concatenate(chunks) if chunks else np.empty((0, 2))

    async def _main(self) -> None:
        from bleak import BleakClient

        try:
            async with BleakClient(self.address, disconnected_callback=lambda _: self._stop.set()) as client:
                await client.start_notify(self.protocol.characteristic_uuid, self._on_data)
                self.status = "streaming"
                while not self._stop.is_set():
                    await asyncio.sleep(0.1)
                if client.is_connected:
                    await client.stop_notify(self.protocol.characteristic_uuid)
            if self._error is None and self.status == "streaming":
                self.status = "disconnected"
        except Exception as e:  # surfaced to the UI via read()
            self._error = e
            self.status = f"error: {e}"

    def _on_data(self, _char, data: bytearray) -> None:
        try:
            self._q.put(self.protocol.decode(bytes(data)))
        except ValueError as e:
            self._error = e
            self._stop.set()
