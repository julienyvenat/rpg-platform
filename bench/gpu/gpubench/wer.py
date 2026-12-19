"""Taux d'erreur de mots et noms propres retrouvés, sans dépendance (testé en CI)."""

from __future__ import annotations

import re
import unicodedata

_SEPARATORS = re.compile(r"[’'\-‐–—]")
_NOT_WORD = re.compile(r"[^\w\s]")


def normalize(text: str) -> list[str]:
    """Minuscules, apostrophes et tirets en espaces, ponctuation retirée ; les accents comptent."""
    text = unicodedata.normalize("NFC", text).lower()
    text = _NOT_WORD.sub(" ", _SEPARATORS.sub(" ", text))
    return text.split()


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    previous = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, 1):
        current = [i]
        for j, other in enumerate(hyp, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (word != other)))
        previous = current
    return previous[-1]


def errors(reference: str, hypothesis: str) -> tuple[int, int]:
    """(erreurs, mots de la référence) : le taux d'un corpus est la somme des erreurs sur la somme des mots."""
    ref = normalize(reference)
    return edit_distance(ref, normalize(hypothesis)), len(ref)


def nouns_found(nouns: list[str], hypothesis: str) -> int:
    """Nombre de noms propres retrouvés mot pour mot (orthographe comprise) dans la transcription."""
    hyp = " " + " ".join(normalize(hypothesis)) + " "
    return sum(1 for noun in nouns if " " + " ".join(normalize(noun)) + " " in hyp)
