"""Échantillonnage de la VRAM totale de la carte via nvidia-smi (inclut le bureau Windows)."""

from __future__ import annotations

import subprocess
import threading


def query_used_mib() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def gpu_info() -> dict:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
        name, total, driver = [p.strip() for p in out.strip().splitlines()[0].split(",")]
        return {"name": name, "memory_total_mib": int(total), "driver": driver}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {}


class PeakSampler:
    """Relève le pic de VRAM pendant l'exécution d'un cas."""

    def __init__(self, interval: float = 0.5):
        self.interval = interval
        self.baseline = query_used_mib()
        self.peak = self.baseline
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            used = query_used_mib()
            if used is not None and (self.peak is None or used > self.peak):
                self.peak = used

    def __enter__(self) -> "PeakSampler":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()

    def summary(self) -> dict:
        delta = None
        if self.baseline is not None and self.peak is not None:
            delta = self.peak - self.baseline
        return {"baseline_mib": self.baseline, "peak_mib": self.peak, "delta_mib": delta}
