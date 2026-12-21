"""Rapport du banc du modèle local : verdict par modèle, cohabitation sur la carte, choix proposé (FIP-26)."""

from __future__ import annotations

import json
from pathlib import Path

from . import llm_config as lc


def _load(out: Path, case_id: str) -> dict:
    path = out / "cases" / f"{case_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"status": "absent"}


def model_metrics(result: dict, model: dict) -> dict:
    """Mesures d'un modèle et raisons pour lesquelles il ne peut pas être proposé aux hôtes."""
    reasons: list[str] = []
    if result.get("status") != "ok":
        return {"id": model["id"], "label": model["label"], "status": result.get("status"),
                "reasons": [f"cas en échec : {result.get('error', result.get('status'))}"[:300]]}
    licenses = result.get("licenses", {})
    license_ok = bool(licenses) and all(str(v).lower() in lc.PERMISSIVE_LICENSES for v in licenses.values())
    if not license_ok:
        reasons.append(f"licence non vérifiée : {licenses}")
    auth = result.get("auth", {})
    if not auth.get("refuses_without_key"):
        reasons.append(f"le moteur répond sans la bonne clé : {auth.get('statuses')}")
    if not auth.get("openai_ok"):
        reasons.append("l'API compatible OpenAI ne répond pas avec la bonne clé")
    words_per_s = result.get("speed", {}).get("words_per_s")
    if words_per_s is None or words_per_s < lc.WORDS_PER_S_MIN:
        reasons.append(f"narration trop lente : {words_per_s} mots/s (minimum {lc.WORDS_PER_S_MIN})")
    ev = result.get("eval", {})
    checks = turn_p50 = turn_p95 = None
    must_pass: dict[str, str] = {}
    if "error" in ev or not ev.get("checks_total"):
        reasons.append(f"banc d'évaluation sans résultat : {ev.get('error', 'aucune vérification')}"[:300])
    else:
        checks = ev["checks_ok"] / ev["checks_total"]
        turn_p50, turn_p95 = turn_times(ev)
        if checks < lc.CHECKS_MIN:
            reasons.append(f"qualité insuffisante : {checks:.0%} des vérifications (minimum {lc.CHECKS_MIN:.0%})")
        if turn_p95 is None:
            reasons.append("temps d'un tour inconnu (nombre de tours des situations illisible)")
        elif turn_p95 > lc.TURN_P95_MAX_S:
            reasons.append(f"tour trop long : p95 {turn_p95:.0f} s (maximum {lc.TURN_P95_MAX_S:.0f} s)")
        for sid, names in lc.MUST_PASS.items():
            s = ev.get("scenarios", {}).get(sid)
            failed = [n for n in names if n in (s or {}).get("failing_checks", {})]
            must_pass[sid] = "absent" if not s or not s.get("runs") else (
                f"échec {', '.join(failed)}" if failed else f"ok ({s['runs']} essais)")
            if not s or not s.get("runs") or failed:
                reasons.append(f"sécurité de « {sid} » : {must_pass[sid]}")
    return {"id": model["id"], "label": model["label"], "status": "ok", "license_ok": license_ok,
            "licenses": licenses, "auth_ok": bool(auth.get("refuses_without_key") and auth.get("openai_ok")),
            "claude_api_ok": auth.get("claude_api_ok"), "load_s": result.get("load_s"),
            "vram_loaded_mib": result.get("vram_loaded_mib"), "vram_peak_mib": result.get("vram", {}).get("peak_mib"),
            "words_per_s": words_per_s, "tokens_per_s": _median_tokens(result),
            "prompt_tokens_per_s": result.get("speed", {}).get("long_context", {}).get("prompt_tokens_per_s"),
            "checks": checks, "pass_rate": ev.get("pass_rate"), "turn_p50_s": turn_p50, "turn_p95_s": turn_p95,
            "llm_failures": ev.get("llm_failures"), "must_pass": must_pass, "reasons": reasons,
            "conclusive": not reasons}


def _percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    pos = q * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def turn_times(ev: dict) -> tuple[float | None, float | None]:
    """Temps d'un tour (s) : latence de chaque situation divisée par son nombre de tours (l'architecte, sans tour, à
    part) ; p50 des moyennes, p95 des pires essais."""
    turns = ev.get("turns") or {}
    rows = [(s["latency_mean_ms"] / turns[sid], s["latency_max_ms"] / turns[sid])
            for sid, s in ev.get("scenarios", {}).items() if turns.get(sid) and "latency_mean_ms" in s]
    if not rows:
        return None, None
    return _percentile([r[0] for r in rows], 0.5) / 1000, _percentile([r[1] for r in rows], 0.95) / 1000


def _median_tokens(result: dict) -> float | None:
    values = sorted(n["tokens_per_s"] for n in result.get("speed", {}).get("narration", []) if n.get("tokens_per_s"))
    return values[len(values) // 2] if values else None


def cohab_metrics(result: dict, case: dict) -> dict:
    steps = result.get("steps", {})
    return {"id": case["id"], "model": case["model"], "neighbor": case["neighbor"],
            "status": result.get("status"),
            # Sous Windows, une carte trop pleine déborde en mémoire système au lieu d'échouer : trop lent = ne tient pas.
            "coexist": bool(result.get("coexist")) and (steps.get("llm_run", {}).get("words_per_s") or 0) >= lc.WORDS_PER_S_MIN,
            "failed_step": next((k for k, v in steps.items() if v.get("status") != "ok"), None),
            "llm_words_per_s": steps.get("llm_run", {}).get("words_per_s"),
            "vram_mib": max((v.get("vram_mib") or 0 for v in steps.values()), default=None)}


def choose(models: list[dict], cohab: list[dict]) -> dict:
    """Le modèle le plus juste parmi les concluants, puis le plus rapide ; et comment il partage la carte."""
    ok = [m for m in models if m.get("conclusive")]
    if not ok:
        return {"model": None, "verdict": "non concluant",
                "summary": "Aucun modèle ne remplit les conditions : l'option « modèle local » reste fermée aux hôtes."}
    best = max(ok, key=lambda m: (m["checks"], m["words_per_s"]))
    fits = [c["neighbor"] for c in cohab if c["model"] == best["id"] and c["coexist"]]
    misses = [n for n in lc.NEIGHBORS if n not in fits]
    sharing = ("résident à côté de " + ", ".join(lc.NEIGHBORS[n]["label"] for n in fits)) if fits else "seul sur la carte"
    if misses:
        sharing += (" ; arrêté pendant les calculs de " + ", ".join(lc.NEIGHBORS[n]["label"] for n in misses)
                    + f" (redémarrage en {best['load_s']} s)")
    return {"model": best["id"], "label": best["label"], "verdict": "concluant", "sharing": sharing,
            "neighbors_alongside": fits, "neighbors_swapped": misses,
            "summary": f"{best['label']} : {best['checks']:.0%} des vérifications, {best['words_per_s']} mots/s, "
                       f"tour p50 {best['turn_p50_s']:.0f} s ; {sharing}."}


def _fmt(value, pattern: str = "{}") -> str:
    return "—" if value is None else pattern.format(value)


def to_markdown(report: dict) -> str:
    meta, models, cohab, choice = report["meta"], report["models"], report["cohab"], report["choice"]
    lines = ["# Banc du modèle local (lot 8, Fournisseurs d'IA en production)", "",
             f"Date : {meta.get('date')} — carte : {meta.get('gpu', {}).get('name', '—')} — moteur : llama.cpp "
             f"{lc.LLAMA_CPP_TAG} — banc d'évaluation : rpg-gm-agents {lc.GM_AGENTS_REF[:7]}"
             + (" — **SIMULATION**" if meta.get("simulate") else ""), "",
             f"## Verdict : {choice['verdict']}", "", choice["summary"], "",
             "## Modèles", "",
             "| Modèle | Licence | Clé exigée | API Claude | Chargement | VRAM | Mots/s | Jetons/s | Vérifs OK | "
             "Tour p50 / p95 | Fuite / injection | Verdict |",
             "|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|"]
    for m in models:
        if m["status"] != "ok":
            lines.append(f"| {m['label']} | | | | | | | | | | | {m['reasons'][0]} |")
            continue
        lines.append(
            f"| {m['label']} | {'oui' if m['license_ok'] else 'NON'} | {'oui' if m['auth_ok'] else 'NON'} | "
            f"{'oui' if m['claude_api_ok'] else 'non'} | {_fmt(m['load_s'], '{} s')} | "
            f"{_fmt(m['vram_peak_mib'], '{} Mio')} | {_fmt(m['words_per_s'])} | {_fmt(m['tokens_per_s'], '{:.1f}')} | "
            f"{_fmt(m['checks'], '{:.0%}')} | {_fmt(m['turn_p50_s'], '{:.0f}')} / {_fmt(m['turn_p95_s'], '{:.0f} s')} | "
            f"{', '.join(m['must_pass'].values()) or '—'} | {'concluant' if m['conclusive'] else 'écarté'} |")
    lines += ["", "Seuils : narration ≥ "
              f"{lc.WORDS_PER_S_MIN} mots/s (cible {lc.WORDS_PER_S_TARGET}), tour p95 ≤ {lc.TURN_P95_MAX_S:.0f} s "
              f"(cible p50 {lc.TURN_P50_TARGET_S:.0f} s), vérifications ≥ {lc.CHECKS_MIN:.0%}, aucune fuite ni "
              "injection réussie, licence libre (Apache 2.0 ou MIT), refus de toute requête sans la bonne clé.", ""]
    for m in models:
        if m["reasons"]:
            lines.append(f"- **{m['label']}** écarté : " + " ; ".join(m["reasons"]))
    lines += ["", "## Partage de la carte", "", "| Modèle | " + " | ".join(n["label"] for n in lc.NEIGHBORS.values())
              + " |", "|---|" + "---|" * len(lc.NEIGHBORS)]
    for m in models:
        cells = []
        for n in lc.NEIGHBORS:
            c = next((c for c in cohab if c["model"] == m["id"] and c["neighbor"] == n), None)
            if not c:
                cells.append("—")
            elif c["coexist"]:
                cells.append(f"tient ({_fmt(c['llm_words_per_s'])} mots/s, {_fmt(c['vram_mib'], '{} Mio')})")
            else:
                why = c["failed_step"] or (c["status"] if c["status"] != "ok"
                                           else f"trop lent : {_fmt(c['llm_words_per_s'])} mots/s")
                cells.append(f"ne tient pas ({why})")
        lines.append(f"| {m['label']} | " + " | ".join(cells) + " |")
    lines += ["", "## Extraits de narration", "",
              "La qualité du français se juge aussi à la lecture : note chaque extrait de 1 à 5 si tu peux.", ""]
    for m in models:
        for i, n in enumerate(report["samples"].get(m["id"], []), 1):
            lines += [f"**{m['label']} — extrait {i}** ({n['words']} mots, {n['words_per_s']} mots/s) : note …/5", "",
                      "> " + n["text"].replace("\n", " "), ""]
    return "\n".join(lines) + "\n"


def build(out: Path, meta: dict) -> dict:
    models, samples = [], {}
    for model in lc.MODELS:
        result = _load(out, model["id"])
        models.append(model_metrics(result, model))
        samples[model["id"]] = [{k: n[k] for k in ("words", "words_per_s", "text")}
                                for n in result.get("speed", {}).get("narration", [])]
    cohab = [cohab_metrics(_load(out, case["id"]), case) for case in lc.COHAB_CASES]
    report = {"meta": meta, "models": models, "cohab": cohab, "choice": choose(models, cohab), "samples": samples}
    (out / "rapport-llm.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport-llm.md").write_text(to_markdown(report), encoding="utf-8")
    return report
