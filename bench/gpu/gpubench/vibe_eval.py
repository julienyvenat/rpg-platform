"""Vérité terrain du salon et mesures du banc VibeVoice-ASR, sans dépendance (testé en CI).

Une réplique de référence : {"id", "speaker", "text", "start", "end"} en secondes depuis le début de l'audio.
Un segment reconnu : {"start", "end", "speaker" (None pour Whisper), "chunk", "text"}, ramené au même temps.
"""

from __future__ import annotations

import itertools
import math
import random
import re

from . import vibe_config as vc
from . import wer

LEAD_S = 0.5
# Bruits annoncés par le modèle (« [Silence] », « [Music] ») : pas des paroles.
_TAG = re.compile(r"^\s*\[[^\]]*\]\s*$")


def timeline(durations: dict[str, float], seed: int = vc.SALON_SEED) -> tuple[list[dict], float]:
    """Place les répliques les unes après les autres, pauses tirées au hasard (graine fixe) ; rend aussi la durée."""
    rng = random.Random(seed)
    at, previous, placed = LEAD_S, None, []
    for line in vc.lines():
        if previous is not None:
            at += vc.SAME_SPEAKER_GAP_S if line["speaker"] == previous else rng.uniform(*vc.GAP_S)
        end = at + durations[line["id"]]
        placed.append({**line, "start": round(at, 3), "end": round(end, 3)})
        at, previous = end, line["speaker"]
    return placed, round(at + 1.0, 3)


def repeat(lines: list[dict], period: float, total_s: float) -> tuple[list[dict], int]:
    """Le dialogue bout à bout jusqu'à dépasser `total_s` : (répliques datées, nombre de répétitions)."""
    count = max(1, math.ceil(total_s / period))
    return [{**line, "rep": k, "start": round(line["start"] + k * period, 3), "end": round(line["end"] + k * period, 3)}
            for k in range(count) for line in lines], count


def chunks(total_s: float, chunk_s: float | None) -> list[tuple[float, float]]:
    if not chunk_s:
        return [(0.0, total_s)]
    count = math.ceil(total_s / chunk_s - 1e-9)
    return [(k * chunk_s, min((k + 1) * chunk_s, total_s)) for k in range(count)]


def is_speech(text: str) -> bool:
    return bool(text.strip()) and not _TAG.match(text)


def word_errors(reference: list[dict], hypothesis: list[dict], period: float) -> dict:
    """Taux d'erreur de mots, dialogue par dialogue : chaque segment reconnu va à la répétition de son milieu."""
    reps = sorted({line.get("rep", 0) for line in reference})
    hyp_by_rep: dict[int, list[dict]] = {rep: [] for rep in reps}
    for seg in hypothesis:
        if is_speech(seg["text"]):
            rep = min(max(int(((seg["start"] + seg["end"]) / 2) // period), reps[0]), reps[-1])
            hyp_by_rep[rep].append(seg)
    total_errors = total_words = 0
    for rep in reps:
        ref_text = " ".join(line["text"] for line in reference if line.get("rep", 0) == rep)
        hyp_text = " ".join(seg["text"] for seg in sorted(hyp_by_rep[rep], key=lambda s: s["start"]))
        errors, words = wer.errors(ref_text, hyp_text)
        total_errors, total_words = total_errors + errors, total_words + words
    nouns = [noun for line in reference for noun in vc.VOCABULARY if noun in line["text"]]
    found = sum(wer.nouns_found([noun], " ".join(s["text"] for s in hypothesis)) for noun in set(nouns))
    return {"errors": total_errors, "words": total_words, "wer": total_errors / total_words if total_words else None,
            "nouns": len(set(nouns)), "nouns_found": found}


def _overlap(a: dict, b: dict) -> float:
    return max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))


def _best_assignment(matrix: dict[object, dict[str, float]]) -> float:
    """Secondes bien attribuées avec la meilleure correspondance une voix reconnue ↔ une personne."""
    labels = list(matrix)
    speakers = sorted({speaker for row in matrix.values() for speaker in row})
    if not labels or not speakers:
        return 0.0
    best = 0.0
    slots = labels + [None] * len(speakers)
    for chosen in itertools.permutations(slots, len(speakers)):
        score = sum(matrix[label].get(speaker, 0.0) for label, speaker in zip(chosen, speakers) if label is not None)
        best = max(best, score)
    return best


def speaker_scores(reference: list[dict], hypothesis: list[dict]) -> dict | None:
    """Temps de parole attribué à la bonne voix : morceau par morceau (les numéros repartent de zéro à chaque morceau)
    et sur toute la séance (« voix 1 » désigne-t-elle la même personne d'un bout à l'autre ?)."""
    labelled = [s for s in hypothesis if s.get("speaker") is not None and is_speech(s["text"])]
    if not labelled:
        return None if all(s.get("speaker") is None for s in hypothesis) else {
            "per_chunk": 0.0, "global": 0.0, "voices_found": 0.0, "voices_true": None, "unlabelled_s": None}
    speech_s = sum(line["end"] - line["start"] for line in reference)
    per_chunk: dict[int, dict[object, dict[str, float]]] = {}
    whole: dict[object, dict[str, float]] = {}
    covered = 0.0
    for line in reference:
        duration = line["end"] - line["start"]
        # Par réplique et par voix reconnue, jamais plus que la réplique : des segments qui se chevauchent ne
        # comptent pas deux fois le même temps.
        line_chunk: dict[tuple, float] = {}
        line_whole: dict[object, float] = {}
        for seg in labelled:
            seconds = _overlap(line, seg)
            if seconds > 0:
                key = (seg["chunk"], seg["speaker"])
                line_chunk[key] = min(duration, line_chunk.get(key, 0.0) + seconds)
                line_whole[seg["speaker"]] = min(duration, line_whole.get(seg["speaker"], 0.0) + seconds)
        for (chunk, label), seconds in line_chunk.items():
            row = per_chunk.setdefault(chunk, {}).setdefault(label, {})
            row[line["speaker"]] = row.get(line["speaker"], 0.0) + seconds
        for label, seconds in line_whole.items():
            row = whole.setdefault(label, {})
            row[line["speaker"]] = row.get(line["speaker"], 0.0) + seconds
        covered += bool(line_whole) * duration
    chunk_ids = sorted({s["chunk"] for s in labelled})
    found = [len({s["speaker"] for s in labelled if s["chunk"] == c}) for c in chunk_ids]
    true = [len({line["speaker"] for line in reference
                 if any(_overlap(line, s) > 0 for s in labelled if s["chunk"] == c)}) for c in chunk_ids]
    return {"per_chunk": sum(_best_assignment(m) for m in per_chunk.values()) / speech_s,
            "global": _best_assignment(whole) / speech_s,
            "voices_found": sum(found) / len(found), "voices_true": sum(true) / len(true),
            "unlabelled_s": round(speech_s - covered, 1)}
