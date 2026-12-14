"""Session recording: per-sample CSV plus a JSON sidecar with events and settings."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np

from .calibration import Calibration
from .control import Event
from .dsp import PipelineConfig

HEADER = "t_s,raw_a_mv,raw_b_mv,env_a_mv,env_b_mv,act_a,act_b"


class Recorder:
    def __init__(self, directory: str, fs: float, pcfg: PipelineConfig, calib: Calibration) -> None:
        Path(directory).mkdir(parents=True, exist_ok=True)
        self.csv_path = Path(directory) / f"emgine_{datetime.now():%Y%m%d_%H%M%S}.csv"
        self.json_path = self.csv_path.with_suffix(".json")
        self._f = open(self.csv_path, "w")
        self._f.write(HEADER + "\n")
        self._meta = {"fs": fs, "pipeline": asdict(pcfg), "calibration": asdict(calib)}
        self._n = 0
        self.fs = fs

    def write(self, raw: np.ndarray, env: np.ndarray, act: np.ndarray) -> None:
        t = (self._n + np.arange(len(raw))) / self.fs
        np.savetxt(self._f, np.column_stack([t, raw, env, act]), fmt="%.6g", delimiter=",")
        self._n += len(raw)

    def close(self, events: list[Event]) -> Path:
        self._f.close()
        self.json_path.write_text(json.dumps({**self._meta, "events": [asdict(e) for e in events]}, indent=2))
        return self.csv_path
