"""Banc Whisper : agrégation, choix du modèle et de la stratégie mémoire, rapport.

Fonctions pures (sans GPU) : testées en CI par tests/test_whisper_bench.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import whisper_config as wc


def percentile(values: list[float], q: float) -> float | None:
    """Rang le plus proche : p95 de 40 mesures = la 38e plus lente."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * q // 100))
    return ordered[int(rank) - 1]


def _rate(samples: list[dict]) -> dict:
    words = sum(s["words"] for s in samples)
    nouns = sum(s["nouns"] for s in samples)
    latencies = [s["gen_s"] for s in samples]
    return {"wer": sum(s["errors"] for s in samples) / words if words else None,
            "nouns": sum(s["nouns_found"] for s in samples) / nouns if nouns else None,
            "p50_s": percentile(latencies, 50), "p95_s": percentile(latencies, 95),
            "max_s": max(latencies) if latencies else None, "n": len(samples)}


def stt_metrics(result: dict) -> dict:
    case = result["case"]
    metrics = {"id": result["id"], "model": case["model"], "device": case["device"],
               "compute_type": case["compute_type"], "status": result.get("status", "error"),
               "load_s": result.get("load_s"), "first_s": result.get("first_s"),
               "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"),
               "error": result.get("error"), "settings": {}, "best": None, "breakdown": {}}
    if metrics["load_s"] is not None and metrics["first_s"] is not None:
        metrics["cold_s"] = metrics["load_s"] + metrics["first_s"]
    samples = result.get("samples") or []
    for setting in wc.SETTINGS:
        chosen = [s for s in samples if s["setting"] == setting]
        if chosen:
            metrics["settings"][setting] = _rate(chosen)
    if metrics["status"] == "ok" and metrics["settings"]:
        best = min(metrics["settings"], key=lambda k: (metrics["settings"][k]["wer"], metrics["settings"][k]["p95_s"]))
        metrics["best"] = best
        best_samples = [s for s in samples if s["setting"] == best]
        groups = {"fr": lambda s: s["lang"] == "fr", "en": lambda s: s["lang"] == "en",
                  "propre": lambda s: s["source"] == "synthese" and s["variant"] == "propre",
                  "bruit": lambda s: s["variant"] == "bruit", "enregistrement": lambda s: s["source"] == "enregistrement"}
        metrics["breakdown"] = {name: _rate([s for s in best_samples if keep(s)]) for name, keep in groups.items()
                                if any(keep(s) for s in best_samples)}
    return metrics


def _s(step: dict | None) -> float | None:
    return step.get("s") if step and step.get("status") == "ok" else None


def cohab_metrics(result: dict) -> dict:
    case = result["case"]
    steps = result.get("steps") or {}
    swap_in = [_s(steps.get(k)) for k in ("swap_other_unload", "swap_whisper_load", "swap_first")]
    swap_back = [_s(steps.get(k)) for k in ("swap_whisper_unload", "swap_other_reload")]
    together = result.get("together_s") or []
    return {"id": result["id"], "model": case["model"], "other": case["other"],
            "status": result.get("status", "error"), "error": result.get("error"),
            "compute_type": result.get("compute_type"), "coexist": bool(result.get("coexist")),
            "overflow": bool(result.get("overflow")),
            "together_max_s": max(together) if together else None,
            "steps_failed": {k: v["status"] for k, v in steps.items() if v.get("status") != "ok"},
            "vram_other_mib": (steps.get("other_load") or {}).get("vram_mib"),
            "vram_both_mib": (steps.get("whisper_load") or {}).get("vram_mib"),
            "swap_in_s": sum(swap_in) if None not in swap_in else None,
            "swap_back_s": sum(swap_back) if None not in swap_back else None}


def fastest_compute_type(metrics: list[dict], model: str) -> str:
    """Précision GPU la plus rapide (p95 à chaud du meilleur réglage) d'un modèle ; int8 faute de mesure."""
    usable = [m for m in metrics if m["device"] == "cuda" and m["model"] == model and m["best"]]
    if not usable:
        return "int8"
    return min(usable, key=lambda m: m["settings"][m["best"]]["p95_s"])["compute_type"]


def cohab_compute_type(metrics: list[dict], model: str) -> str:
    """Précision que `choose` retiendrait pour ce modèle : la cohabitation se mesure avec elle."""
    picked = _pick([m for m in metrics if m["device"] == "cuda" and m["model"] == model])
    return picked["compute_type"] if picked else fastest_compute_type(metrics, model)


def _pick(candidates: list[dict]) -> dict | None:
    """Sous la cible (2 s) d'abord, sinon sous le seuil (4 s) ; puis le moins d'erreurs, puis le moins de VRAM."""
    def p95(m):
        return m["settings"][m["best"]]["p95_s"]

    usable = [m for m in candidates if m["best"]]
    pool = [m for m in usable if p95(m) <= wc.TARGET_S] or [m for m in usable if p95(m) <= wc.MAX_S]
    if not pool:
        return None
    return min(pool, key=lambda m: (m["settings"][m["best"]]["wer"], m["vram_delta_mib"] or 0, p95(m)))


def choose(stt: list[dict], cohab: list[dict]) -> dict:
    gpu = _pick([m for m in stt if m["device"] == "cuda"])
    cpu_cases = [m for m in stt if m["device"] == "cpu" and m["best"]]
    cpu = _pick(cpu_cases) or (min(cpu_cases, key=lambda m: m["settings"][m["best"]]["p95_s"]) if cpu_cases else None)
    choice = {"model": gpu["id"] if gpu else None, "setting": gpu["best"] if gpu else None,
              "cpu": cpu["id"] if cpu else None, "cpu_within_max": bool(cpu and cpu["settings"][cpu["best"]]["p95_s"]
                                                                       <= wc.MAX_S),
              "strategy": None, "others": {}}
    if not gpu:
        return choice
    for other in wc.OTHERS:
        m = next((c for c in cohab if c["model"] == gpu["model"] and c["other"] == other
                  and c["compute_type"] == gpu["compute_type"] and c["status"] == "ok"), None)
        if m:
            choice["others"][other] = {"coexist": m["coexist"], "swap_in_s": m["swap_in_s"],
                                       "swap_back_s": m["swap_back_s"], "case": m["id"]}
    if len(choice["others"]) < len(wc.OTHERS):
        choice["strategy"] = "inconnue"
    elif all(o["coexist"] for o in choice["others"].values()):
        choice["strategy"] = "resident"
    else:
        swaps = [o["swap_in_s"] for o in choice["others"].values() if not o["coexist"]]
        on_demand = all(s is not None and s <= wc.MAX_S for s in swaps)
        choice["strategy"] = "permutation" if on_demand else "seance"
    return choice


STRATEGIES = {
    "resident": "Whisper reste chargé à côté de la voix et des images : aucune permutation.",
    "permutation": "Whisper ne tient pas à côté d'un des modèles, mais se recharge à la demande sous le seuil de "
                   f"{wc.MAX_S:.0f} s : permutation à chaque dictée qui tombe pendant un tel job.",
    "seance": "Whisper ne tient pas à côté d'un des modèles et sa permutation dépasse le seuil : il reste chargé "
              "pendant la séance, le modèle qui ne tient pas est chargé seulement pour ses propres jobs (dictée sur le "
              "secours ou au clavier pendant ce temps), puis Whisper est rechargé.",
    "inconnue": "Mesures de cohabitation incomplètes : voir les échecs.",
    None: "Aucun modèle GPU sous le seuil : la stratégie mémoire est sans objet.",
}


def _fmt(value, unit: str = "", digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{unit}" if isinstance(value, float) else f"{value}{unit}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.1f} %"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    hours, rest = divmod(int(round(seconds)), 3600)
    return f"{hours} h {rest // 60:02d} min"


def render_markdown(meta: dict, corpus: dict, stt: list[dict], cohab: list[dict], choice: dict) -> str:
    gpu = meta.get("gpu") or {}
    clips = corpus.get("clips") or []
    durations = [c["audio_s"] for c in clips]
    real = [c for c in clips if c["source"] == "enregistrement"]
    lines = [
        "# Banc Whisper GTX 1080 — résultats bruts", "",
        f"- Date : {meta.get('date', '—')}{' (simulation, aucun GPU)' if meta.get('simulate') else ''}",
        f"- Carte : {gpu.get('name', '—')}, {gpu.get('memory_total_mib', '—')} Mio, pilote {gpu.get('driver', '—')}",
        f"- faster-whisper {meta.get('faster_whisper', '—')}, CTranslate2 {meta.get('ctranslate2', '—')}, "
        f"torch {meta.get('torch', '—')}",
        f"- Durée totale du banc : {_duration(meta.get('elapsed_s'))}", "",
        "## Corpus", "",
        f"- {len(clips) - len(real)} phrases de synthèse (Qwen3-TTS VoiceDesign, deux voix par langue) et "
        f"{len(real)} enregistrements réels ; durées de {_fmt(min(durations) if durations else None, ' s', 1)} à "
        f"{_fmt(max(durations) if durations else None, ' s', 1)}.",
        *([f"- Enregistrements écartés : {'; '.join(corpus['skipped_recordings'])}."]
          if corpus.get("skipped_recordings") else []),
        f"- Variante « bruit » : bruit blanc à {wc.NOISE_SNR_DB:.0f} dB sous la voix (synthèse seulement, GPU seulement).",
        "- Réglages : `base` (faisceau 5, sans vocabulaire), `prompt` (`initial_prompt` avec les noms de l'univers), "
        "`hotwords` (mêmes noms en `hotwords`), `beam1` (glouton, sans vocabulaire).",
        "- TEM = taux d'erreur de mots ; noms = part des noms propres inventés retrouvés avec leur orthographe.", "",
        f"## Transcription sur GPU (cible {wc.TARGET_S:.0f} s, seuil {wc.MAX_S:.0f} s par phrase)", "",
        "À froid = chargement + première phrase ; à chaud = toutes les phrases du meilleur réglage.", "",
        "| Cas | Statut | À froid | Chaud p50 | p95 | max | VRAM delta | TEM base | prompt | hotwords | beam1 "
        "| Noms base | prompt | hotwords | Meilleur |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    def row(m: dict) -> str:
        best = m["settings"].get(m["best"]) or {}
        tem = [_pct((m["settings"].get(k) or {}).get("wer")) for k in wc.SETTINGS]
        nouns = [_pct((m["settings"].get(k) or {}).get("nouns")) for k in ("base", "prompt", "hotwords")]
        return (f"| {m['id']} | {m['status']} | {_fmt(m.get('cold_s'), ' s', 1)} | {_fmt(best.get('p50_s'), ' s')} | "
                f"{_fmt(best.get('p95_s'), ' s')} | {_fmt(best.get('max_s'), ' s')} | "
                f"{_fmt(m['vram_delta_mib'], ' Mio')} | " + " | ".join(tem) + " | " + " | ".join(nouns)
                + f" | {m['best'] or '—'} |")

    lines += [row(m) for m in stt if m["device"] == "cuda"]
    lines += ["", "### Détail du meilleur réglage", "", "| Cas | Groupe | TEM | Noms | p95 | Phrases |",
              "|---|---|---|---|---|---|"]
    for m in stt:
        for name, rate in m["breakdown"].items():
            lines.append(f"| {m['id']} | {name} | {_pct(rate['wer'])} | {_pct(rate['nouns'])} | "
                         f"{_fmt(rate['p95_s'], ' s')} | {rate['n']} |")
    lines += ["", "## Transcription sur CPU (dernier recours, phrases propres)", "",
              "| Cas | Statut | À froid | Chaud p50 | p95 | max | TEM base | TEM hotwords | Noms hotwords |",
              "|---|---|---|---|---|---|---|---|---|"]
    for m in stt:
        if m["device"] == "cpu":
            best = m["settings"].get(m["best"]) or {}
            lines.append(f"| {m['id']} | {m['status']} | {_fmt(m.get('cold_s'), ' s', 1)} | "
                         f"{_fmt(best.get('p50_s'), ' s')} | {_fmt(best.get('p95_s'), ' s')} | "
                         f"{_fmt(best.get('max_s'), ' s')} | {_pct((m['settings'].get('base') or {}).get('wer'))} | "
                         f"{_pct((m['settings'].get('hotwords') or {}).get('wer'))} | "
                         f"{_pct((m['settings'].get('hotwords') or {}).get('nouns'))} |")
    lines += ["", "## Cohabitation avec le serveur GPU local", "",
              "Le modèle voisin est chargé et a déjà calculé une fois ; Whisper est chargé à côté, transcrit les phrases "
              "françaises, puis le voisin calcule de nouveau. Permutation : décharger le voisin, charger Whisper, "
              "transcrire une phrase (« vers Whisper ») ; décharger Whisper, recharger le voisin (« retour »). "
              "« Déborde » : la carte est pleine, Windows passe en mémoire partagée sans erreur ; ce n'est pas tenir.",
              "",
              "| Cas | Précision | Tient ensemble | Whisper (max) | VRAM voisin | VRAM les deux | Vers Whisper | Retour "
              "| Étapes en échec |", "|---|---|---|---|---|---|---|---|---|"]
    for m in cohab:
        failed = ", ".join(f"{k} ({v})" for k, v in m["steps_failed"].items()) or "—"
        lines.append(f"| {m['id']} | {m['compute_type'] or '—'} | {'oui' if m['coexist'] else 'non, déborde' if m['overflow'] else 'non'} | "
                     f"{_fmt(m['together_max_s'], ' s')} | {_fmt(m['vram_other_mib'], ' Mio')} | "
                     f"{_fmt(m['vram_both_mib'], ' Mio')} | {_fmt(m['swap_in_s'], ' s', 1)} | "
                     f"{_fmt(m['swap_back_s'], ' s', 1)} | {failed} |")
    failures = [m for m in stt + cohab if m["status"] != "ok"]
    if failures:
        lines += ["", "## Échecs", ""]
        lines += [f"- **{m['id']}** ({m['status']}) : {m.get('error') or 'voir cases/' + m['id'] + '.json'}"
                  for m in failures]
    lines += ["", "## Choix proposé (automatique)", "",
              f"- Modèle GPU : `{choice['model'] or 'aucun sous le seuil'}`, réglage `{choice['setting'] or '—'}`",
              f"- Stratégie mémoire : **{choice['strategy'] or '—'}**. {STRATEGIES[choice['strategy']]}"]
    for other, o in choice["others"].items():
        lines.append(f"  - {wc.OTHERS[other]['label']} : {'tient ensemble' if o['coexist'] else 'ne tient pas'} ; "
                     f"permutation vers Whisper {_fmt(o['swap_in_s'], ' s', 1)}, retour {_fmt(o['swap_back_s'], ' s', 1)}")
    lines += [f"- Secours CPU : `{choice['cpu'] or 'aucun cas réussi'}` "
              f"({'sous' if choice['cpu_within_max'] else 'au-dessus du'} seuil de {wc.MAX_S:.0f} s)", "",
              "Règle : p95 à chaud sous la cible, sinon sous le seuil ; puis le moins d'erreurs, puis le moins de VRAM.", ""]
    return "\n".join(lines)


def build(out: Path, meta: dict) -> dict:
    cases = out / "cases"
    corpus_path = cases / "corpus.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8")) if corpus_path.exists() else {}
    order = [c["id"] for c in wc.GPU_CASES + wc.CPU_CASES + wc.COHAB_CASES]
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(cases.glob("*.json")) if p.stem in order]
    results.sort(key=lambda r: order.index(r["id"]))
    stt = [stt_metrics(r) for r in results if r["kind"] == "stt"]
    cohab = [cohab_metrics(r) for r in results if r["kind"] == "cohab"]
    choice = choose(stt, cohab)
    report = {"meta": meta, "corpus": {k: v for k, v in corpus.items() if k != "traceback"}, "stt": stt,
              "cohab": cohab, "choice": choice}
    (out / "rapport-whisper.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport-whisper.md").write_text(render_markdown(meta, corpus, stt, cohab, choice), encoding="utf-8")
    return report
