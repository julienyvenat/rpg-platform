"""Surcoût de la collecte de santé pour un service (page santé, lot 1 ; CDC §7 : moins de 1 %).

À lancer avec le venv de rpg-rules, depuis son dépôt (`PYTHONPATH=. .venv/bin/python ../rpg-platform/bench/collecte.py`) :

- coût d'une ligne gardée dans l'anneau des journaux (anneau actif contre anneau coupé) ;
- coût d'une sonde `GET /healthz` avec mesures détaillées, appelée toutes les 30 s par le collecteur ;
- coût d'une relève `GET /healthz/journaux` de 5 000 lignes (anneau plein), appelée toutes les 10 s.

Surcoût = temps de service occupé par les sondes et relèves, par seconde (pire cas : anneau plein à chaque relève).
"""
from __future__ import annotations

import logging
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

JETON = "jeton-banc"


def mediane_ms(action, n):
    durees = []
    for _ in range(n):
        debut = time.perf_counter()
        action()
        durees.append((time.perf_counter() - debut) * 1000)
    return statistics.median(durees)


def main() -> int:
    os.environ["RPG_SANTE_TOKEN"] = JETON
    from fastapi.testclient import TestClient
    from rpg_rules.api.app import create_app
    from rpg_rules.core import observability
    from rpg_rules.core.database import DEFAULT_DATA, build_database

    chemin = Path(tempfile.mkdtemp()) / "rules.sqlite"
    build_database(DEFAULT_DATA, chemin)
    gestionnaire = observability.JournalHandler(open(os.devnull, "w"))
    gestionnaire.setFormatter(observability.JsonFormatter())
    enregistrement = logging.LogRecord("rpg.rules", logging.INFO, __file__, 1, "x", (), None)
    enregistrement.event, enregistrement.route, enregistrement.status = "http_request", "/api/v1/editions", 200
    simple = logging.StreamHandler(open(os.devnull, "w"))
    simple.setFormatter(observability.JsonFormatter())
    avec = mediane_ms(lambda: [gestionnaire.handle(enregistrement) for _ in range(1000)], 30) / 1000
    sans = mediane_ms(lambda: [simple.handle(enregistrement) for _ in range(1000)], 30) / 1000
    print(f"ligne de journal : {sans * 1000:.1f} µs sans anneau, {avec * 1000:.1f} µs avec "
          f"({(avec - sans) / sans * 100:+.1f} % du coût d'une ligne)")

    entetes = {"X-Sante-Token": JETON}
    with TestClient(create_app(db_path=chemin, rebuild=False)) as client:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        sonde = mediane_ms(lambda: client.get("/healthz", headers=entetes).raise_for_status(), 200)
        for _ in range(5000):
            gestionnaire.handle(enregistrement)
        releve = mediane_ms(lambda: client.get("/healthz/journaux?after=0&limit=5000", headers=entetes)
                            .raise_for_status(), 20)
    part = (sonde / 30_000 + releve / 10_000) * 100
    print(f"sonde /healthz : {sonde:.2f} ms toutes les 30 s ; relève de 5 000 lignes : {releve:.1f} ms toutes les 10 s")
    print(f"surcoût de la collecte : {part:.3f} % du temps du service (CDC : moins de 1 %)")
    return 0 if part < 1 else 1


if __name__ == "__main__":
    sys.exit(main())
