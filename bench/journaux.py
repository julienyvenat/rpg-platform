"""Surcoût des journaux structurés (page santé, lot 0 ; CDC §7 : moins de 1 %).

Deux mesures, à lancer avec le venv du service mesuré (`rpg-<service>/.venv/bin/python bench/journaux.py <service>`) :

- coût d'une ligne : contexte de l'action + format JSON + filtre des secrets, pour la ligne de requête du service ;
- pour rpg-rules seulement (`--requete`) : requête REST réelle (TestClient), journaux actifs contre journaux coupés,
  mesurées en alternance pour neutraliser la dérive de la machine.

Le surcoût est le coût des lignes d'une requête rapporté à la durée médiane d'une requête.
"""
from __future__ import annotations

import argparse
import importlib
import logging
import statistics
import sys
import time
from uuid import uuid4

FIELDS = {"method": "GET", "route": "/api/v1/editions/{edition}/entities/{type}/{slug}", "status": 200, "duration_ms": 1.234}


def line_cost(service: str, n: int) -> float:
    """Micro-secondes pour produire une ligne de requête avec son contexte."""
    package = "rpg_" + service.replace("-", "_")
    if service == "table":
        module = importlib.import_module("rpg_table.logging_utils")
        produce = lambda: module.line("http.completed", "Request completed", **FIELDS)  # noqa: E731
    else:
        name = "rpg_gm_agents.logging_utils" if service == "gm-agents" else package + ".core.observability"
        module = importlib.import_module(name)
        formatter, logger = module.JsonFormatter(), "rpg_gm_agents" if service == "gm-agents" else "rpg." + service
        record = logging.LogRecord(logger, logging.INFO, __file__, 1, "x", (), None)
        if service == "gm-agents":
            record.event, record.fields = "http.request", FIELDS
        else:
            record.event = "http_request"
            record.__dict__.update(FIELDS)
        produce = lambda: formatter.format(record)  # noqa: E731
    token = module.begin(str(uuid4()))
    module.bind(user_id="user/" + str(uuid4()), session_id=str(uuid4()))
    try:
        for _ in range(1000):
            produce()
        started = time.perf_counter()
        for _ in range(n):
            produce()
        return (time.perf_counter() - started) / n * 1e6
    finally:
        module.CONTEXT.reset(token)


def rules_requests(rounds: int, per_round: int) -> tuple[float, float]:
    """Durée médiane (ms) d'une lecture de règle, journaux actifs puis coupés."""
    import tempfile
    from pathlib import Path
    from fastapi.testclient import TestClient
    from rpg_rules.api.app import create_app
    from rpg_rules.core.database import DEFAULT_DATA, build_database

    path = Path(tempfile.mkdtemp()) / "rules.sqlite"
    build_database(DEFAULT_DATA, path)
    sink = open("/dev/null", "w")
    with TestClient(create_app(db_path=path, rebuild=False)) as client:
        root = logging.getLogger()
        for handler in root.handlers:
            if isinstance(handler, logging.StreamHandler):
                handler.setStream(sink)
        url = "/api/v1/editions/dnd5e-srd-5.2.1/entities/spell/fireball"
        on, off = [], []
        for index in range(rounds):
            for enabled, out in ((True, on), (False, off)) if index % 2 == 0 else ((False, off), (True, on)):
                logging.disable(logging.NOTSET if enabled else logging.CRITICAL)
                for _ in range(per_round):
                    started = time.perf_counter()
                    assert client.get(url).status_code == 200
                    out.append((time.perf_counter() - started) * 1000)
        logging.disable(logging.NOTSET)
    return statistics.median(on), statistics.median(off)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("service", choices=("rules", "characters", "codex", "hub", "media", "table", "gm-agents"))
    parser.add_argument("--lignes", type=int, default=20000)
    parser.add_argument("--requete", action="store_true", help="rpg-rules : requêtes réelles, journaux actifs/coupés")
    args = parser.parse_args(argv)
    cost = line_cost(args.service, args.lignes)
    print(f"{args.service} : {cost:.1f} µs par ligne de journal (contexte + JSON + filtre des secrets)")
    if args.requete:
        if args.service != "rules":
            parser.error("--requete ne s'applique qu'à rules")
        on, off = rules_requests(20, 50)
        print(f"rules : requête médiane {off:.3f} ms sans journaux, {on:.3f} ms avec ; "
              f"surcoût mesuré {(on - off) / off * 100:+.2f} % ; une ligne = {cost / 10 / off:.2f} % d'une requête")
    return 0


if __name__ == "__main__":
    sys.exit(main())
