"""Jointure d'une boucle (MG-8) : le morceau se rejoue de la fin vers le début ; s'entend-il une coupure ?

Mesures sur le signal (numpy, importé seulement par le moteur réel) ; le jugement est dans `music_report.loop_ok`.
"""

from __future__ import annotations

from . import music_config as mc


def _db(rms: float) -> float:
    import math

    return 20 * math.log10(max(rms, 1e-9))


def _rms(x) -> float:
    import numpy as np

    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def _edge_silence(mono, sr: int, from_end: bool) -> float:
    """Durée de silence (trames de 50 ms sous SILENCE_DBFS) au début ou à la fin du morceau."""
    frame = max(1, sr // 20)
    frames = len(mono) // frame
    order = range(frames - 1, -1, -1) if from_end else range(frames)
    silent = 0
    for i in order:
        if _db(_rms(mono[i * frame:(i + 1) * frame])) >= mc.SILENCE_DBFS:
            break
        silent += 1
    return silent * frame / sr


def _bands(x, bands: int = 32):
    """Spectre moyen en bandes logarithmiques (timbre d'une fenêtre), normalisé."""
    import numpy as np

    spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    edges = np.unique(np.geomspace(1, len(spectrum), bands + 1).astype(int))
    values = np.array([spectrum[a:b].mean() for a, b in zip(edges[:-1], edges[1:])])
    values = np.log1p(values)
    norm = np.linalg.norm(values)
    return values / norm if norm else values


def seam(audio, sr: int) -> dict:
    """`audio` : tableau (canaux, échantillons) ou (échantillons,), flottant entre -1 et 1."""
    import numpy as np

    data = np.asarray(audio, dtype=np.float32)
    mono = data.mean(axis=0) if data.ndim == 2 else data
    if not np.all(np.isfinite(mono)):
        return {"level_dbfs": None, "finite": False}
    level = _db(_rms(mono))
    start_silence = _edge_silence(mono, sr, from_end=False)
    end_silence = _edge_silence(mono, sr, from_end=True)
    # Les fenêtres de part et d'autre de la jointure sont prises hors des silences de bord : c'est le fondu enchaîné
    # de la fin vers le début qui les rapprochera dans la boucle.
    head = mono[int(start_silence * sr):]
    tail = mono[:len(mono) - int(end_silence * sr)]
    win, spec = int(mc.SEAM_WINDOW_S * sr), int(mc.SEAM_SPECTRUM_S * sr)
    jump = abs(_db(_rms(tail[-win:])) - _db(_rms(head[:win]))) if len(head) >= win and len(tail) >= win else None
    similarity = (float(np.dot(_bands(tail[-spec:]), _bands(head[:spec])))
                  if len(head) >= spec and len(tail) >= spec else None)
    return {"finite": True, "level_dbfs": level, "duration_s": len(mono) / sr, "start_silence_s": start_silence,
            "end_silence_s": end_silence, "jump_db": jump, "similarity": similarity}


def excerpt(audio, sr: int):
    """Extrait d'écoute de la jointure : fin du morceau, fondu enchaîné à puissance constante, début du morceau."""
    import numpy as np

    data = np.asarray(audio, dtype=np.float32)
    data = data if data.ndim == 2 else data[None, :]
    keep, fade = int(mc.EXCERPT_S * sr), int(mc.LOOP_XFADE_S * sr)
    tail, head = data[:, -(keep + fade):], data[:, :keep + fade]
    t = np.linspace(0, np.pi / 2, fade, dtype=np.float32)
    mixed = tail[:, -fade:] * np.cos(t) + head[:, :fade] * np.sin(t)
    return np.concatenate([tail[:, :-fade], mixed, head[:, fade:]], axis=1)
