"""Banc musique : agrégation, choix du modèle, verdict du chant et rapport.

Fonctions pures (sans GPU ni numpy) : testées en CI par tests/test_music_bench.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import music_config as mc

UNLOAD_RESIDUAL_MAX_MIB = 300  # VRAM encore prise après le déchargement de la musique : au-delà, une fuite


def muted(track: dict) -> bool:
    level = track.get("level_dbfs")
    return not track.get("finite", False) or level is None or level < mc.MUTE_DBFS


def loop_ok(track: dict) -> bool:
    """Jointure sans coupure audible (MG-8) : pas de silence en bord, ni saut de niveau, ni changement de timbre."""
    if track.get("status") != "ok" or muted(track):
        return False
    jump, similarity = track.get("jump_db"), track.get("similarity")
    return (track["start_silence_s"] <= mc.EDGE_SILENCE_MAX_S and track["end_silence_s"] <= mc.EDGE_SILENCE_MAX_S
            and jump is not None and jump <= mc.LOOP_JUMP_DB_MAX
            and similarity is not None and similarity >= mc.LOOP_SIMILARITY_MIN)


def gen_metrics(result: dict) -> dict:
    case = result["case"]
    tracks = result.get("tracks") or []
    instr = [t for t in tracks if t["kind"] == "instrumental"]
    ok = [t for t in instr if t["status"] == "ok"]
    gen = [t["gen_s"] for t in ok]
    return {"id": result["id"], "engine": case["engine"], "status": result.get("status", "error"),
            "error": result.get("error"), "load_s": result.get("load_s"), "dtype": result.get("dtype"),
            "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"),
            "license_ok": mc.MODELS[case["engine"]]["license_ok"],
            "instrumental": len(instr), "instrumental_ok": len(ok), "muted": sum(1 for t in ok if muted(t)),
            "loops_ok": sum(1 for t in ok if loop_ok(t)),
            "gen_mean_s": sum(gen) / len(gen) if gen else None, "gen_max_s": max(gen) if gen else None,
            "rtf": (sum(gen) / sum(t["requested_s"] for t in ok)) if ok else None,
            "songs_ok": sum(1 for t in tracks if t["kind"] == "chant" and t["status"] == "ok"),
            "failed": {t["item"]: t["status"] for t in tracks if t["status"] != "ok"},
            "tracks": tracks}


def _vram(steps: dict, name: str) -> int | None:
    return (steps.get(name) or {}).get("vram_mib")


def _s(step: dict | None) -> float | None:
    return step.get("s") if step and step.get("status") == "ok" else None


def cohab_metrics(result: dict) -> dict:
    steps = result.get("steps") or {}
    swap_in = [_s(steps.get(k)) for k in ("swap_voice_unload", "swap_music_load")]
    swap_back = [_s(steps.get(k)) for k in ("swap_music_unload", "swap_voice_reload")]
    without, after = _vram(steps, "vram_without_voice"), _vram(steps, "vram_after_music")
    music_ok = all((steps.get(k) or {}).get("status") == "ok"
                   for k in ("swap_music_load", "swap_music_run", "swap_music_unload"))
    return {"id": result["id"], "status": result.get("status", "error"), "error": result.get("error"),
            "music_case": result.get("music_case"), "coexist": bool(result.get("coexist")),
            "vram_voice_mib": (_vram(steps, "voice_load") - _vram(steps, "vram_initial")
                               if None not in (_vram(steps, "voice_load"), _vram(steps, "vram_initial")) else None),
            "residual_mib": (after - without) if music_ok and None not in (after, without) else None,
            "swap_in_s": sum(swap_in) if None not in swap_in else None,
            "swap_back_s": sum(swap_back) if None not in swap_back else None,
            "voice_back": (steps.get("swap_voice_run") or {}).get("status") == "ok",
            "steps_failed": {k: v["status"] for k, v in steps.items() if v.get("status") != "ok"}}


def sung_metrics(result: dict | None) -> dict:
    """Taux d'erreur de mots par cas et par langue (somme des erreurs sur la somme des mots)."""
    out: dict[str, dict] = {}
    for s in (result or {}).get("samples") or []:
        rate = out.setdefault(s["case"], {}).setdefault(s["lang"], {"errors": 0, "words": 0})
        rate["errors"] += s["errors"]
        rate["words"] += s["words"]
    return {case: {lang: r["errors"] / r["words"] if r["words"] else None for lang, r in langs.items()}
            for case, langs in out.items()}


def sung_verdict(rates: dict | None) -> str | None:
    """« oui » si le français et l'anglais sont compris, « partiel » si à moitié, « non » sinon ; None sans mesure."""
    values = [(rates or {}).get(lang) for lang in ("fr", "en")]
    if None in values:
        return None
    worst = max(values)
    return "oui" if worst <= mc.SUNG_WER_OK else "partiel" if worst <= mc.SUNG_WER_PARTIAL else "non"


def _usable(m: dict) -> bool:
    return (m["license_ok"] and m["status"] == "ok" and m["instrumental_ok"] == m["instrumental"] > 0
            and m["muted"] == 0 and m["loops_ok"] > 0
            and m["gen_max_s"] is not None and m["gen_max_s"] <= mc.MAX_GEN_S)


def cohab_ok(c: dict) -> bool:
    """La voix revient après la musique, et la musique déchargée rend sa mémoire."""
    return c["voice_back"] and (c["residual_mib"] is None or c["residual_mib"] <= UNLOAD_RESIDUAL_MAX_MIB)


def choose(gen: list[dict], sung: dict | None = None, cohab: list[dict] | None = None) -> dict:
    """Licence vérifiée, tous les morceaux produits et audibles, au moins une boucle sans coupure, sous le seuil (la
    cible d'abord), sans fuite ni voix perdue si la cohabitation a été mesurée ; puis le plus de boucles sans coupure,
    puis le plus rapide, puis le moins de VRAM."""
    bad_cohab = {c["music_case"] for c in cohab or [] if not cohab_ok(c)}
    usable = [m for m in gen if _usable(m) and m["id"] not in bad_cohab]
    pool = [m for m in usable if m["gen_max_s"] <= mc.TARGET_GEN_S] or usable
    best = min(pool, key=lambda m: (-m["loops_ok"], m["gen_max_s"], m["vram_delta_mib"] or 0)) if pool else None
    sung = sung or {}
    singing = {m["id"]: sung_verdict(sung.get(m["id"])) for m in gen}
    return {"model": best["id"] if best else None, "engine": best["engine"] if best else None,
            "within_target": bool(best and best["gen_max_s"] <= mc.TARGET_GEN_S),
            "loops_ok": best["loops_ok"] if best else 0, "loops": best["instrumental"] if best else 0,
            "singing": singing.get(best["id"]) if best else None, "singing_by_case": singing}


def _fmt(value, unit: str = "", digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{unit}" if isinstance(value, float) else f"{value}{unit}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.0f} %"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    hours, rest = divmod(int(round(seconds)), 3600)
    return f"{hours} h {rest // 60:02d} min"


def render_markdown(meta: dict, licences: dict, gen: list[dict], cohab: list[dict], sung: dict, choice: dict) -> str:
    gpu = meta.get("gpu") or {}
    lines = [
        "# Banc musique GTX 1080 — résultats bruts", "",
        f"- Date : {meta.get('date', '—')}{' (simulation, aucun GPU)' if meta.get('simulate') else ''}",
        f"- Carte : {gpu.get('name', '—')}, {gpu.get('memory_total_mib', '—')} Mio, pilote {gpu.get('driver', '—')}",
        f"- torch {meta.get('torch', '—')}, transformers {meta.get('transformers', '—')}",
        f"- Durée de la dernière étape : {_duration(meta.get('elapsed_s'))}", "",
        "## Licences", "",
        "| Modèle | Révision | Licence vérifiée | Fiche Hugging Face au lancement | Utilisable | Note |",
        "|---|---|---|---|---|---|",
    ]
    cards = (licences or {}).get("cards") or {}
    for name, model in mc.MODELS.items():
        card = cards.get(name, "non relue")
        flag = "" if card in (model["license"], "non relue") else " ⚠ différente"
        lines.append(f"| {model['label']} ([lien]({model['license_url']})) | `{model['revision'][:8]}` | "
                     f"{model['license']} | {card}{flag} | {'oui' if model['license_ok'] else 'non'} | "
                     f"{model['license_note']} |")
    lines += ["", f"## Génération ({mc.DURATION_S:.0f} s par morceau instrumental, cible {mc.TARGET_GEN_S / 60:.0f} min, "
              f"seuil {mc.MAX_GEN_S / 60:.0f} min)", "",
              "RTF = temps de calcul / durée produite. Flash : chaque morceau recharge le modèle (commande "
              "`acemusic.generate`), chargement compris.", "",
              "| Cas | Statut | Précision | Chargement | Morceaux | Muets | Boucles sans coupure | Moyenne | Max | RTF "
              "| VRAM delta | Chansons | Échecs |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in gen:
        failed = ", ".join(f"{k} ({v})" for k, v in m["failed"].items()) or "—"
        lines.append(f"| {m['id']} | {m['status']} | {m['dtype'] or '—'} | {_fmt(m['load_s'], ' s')} | "
                     f"{m['instrumental_ok']}/{m['instrumental']} | {m['muted']} | {m['loops_ok']}/{m['instrumental']} | "
                     f"{_fmt(m['gen_mean_s'], ' s', 0)} | {_fmt(m['gen_max_s'], ' s', 0)} | {_fmt(m['rtf'], '', 2)} | "
                     f"{_fmt(m['vram_delta_mib'], ' Mio')} | {m['songs_ok']}/{len(mc.SONGS)} | {failed} |")
    lines += ["", "### Jointure des boucles", "",
              f"Une jointure passe si les silences de bord font au plus {mc.EDGE_SILENCE_MAX_S:.0f} s, le saut de niveau "
              f"au plus {mc.LOOP_JUMP_DB_MAX:.0f} dB et la ressemblance de timbre au moins {mc.LOOP_SIMILARITY_MIN}. "
              f"L'extrait `audio/<cas>/<morceau>-jointure.ogg` fait entendre la fin, le fondu de "
              f"{mc.LOOP_XFADE_S:.0f} s et le début.", "",
              "| Cas | Morceau | Durée | Calcul | Niveau | Silence début | Silence fin | Saut | Timbre | Jointure |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for m in gen:
        for t in m["tracks"]:
            if t["kind"] == "instrumental" and t["status"] == "ok":
                lines.append(f"| {m['id']} | {t['item']} | {_fmt(t.get('duration_s'), ' s', 0)} | "
                             f"{_fmt(t['gen_s'], ' s', 0)} | {_fmt(t.get('level_dbfs'), ' dBFS')} | "
                             f"{_fmt(t.get('start_silence_s'), ' s')} | {_fmt(t.get('end_silence_s'), ' s')} | "
                             f"{_fmt(t.get('jump_db'), ' dB')} | {_fmt(t.get('similarity'), '', 2)} | "
                             f"{'oui' if loop_ok(t) else 'non'} |")
    lines += ["", "## Chant (paroles FR et EN, lot 5)", "",
              f"Taux d'erreur de mots de Whisper `{mc.WHISPER_MODEL}` sur les paroles chantées : « oui » sous "
              f"{_pct(mc.SUNG_WER_OK)} dans les deux langues, « partiel » sous {_pct(mc.SUNG_WER_PARTIAL)}. "
              "Mesure grossière : l'écoute tranche.", "", "| Cas | FR | EN | Verdict |", "|---|---|---|---|"]
    for m in gen:
        rates = sung.get(m["id"]) or {}
        lines.append(f"| {m['id']} | {_pct(rates.get('fr'))} | {_pct(rates.get('en'))} | "
                     f"{choice['singing_by_case'].get(m['id']) or '—'} |")
    lines += ["", f"## Cohabitation avec la {mc.VOICE['label']}", "",
              "La voix est chargée et a calculé une fois ; la musique est chargée à côté (« ensemble »), puis la voix est "
              "déchargée, la musique chargée et déchargée, et la voix rechargée (« permutation »). Le reste après "
              "déchargement est la VRAM encore prise par la musique une fois déchargée.", "",
              "| Cas | Musique | Tient ensemble | VRAM voix | Vers la musique | Retour à la voix | Reste après "
              "déchargement | Voix rechargée | Utilisable | Étapes en échec |", "|---|---|---|---|---|---|---|---|---|---|"]
    for c in cohab:
        failed = ", ".join(f"{k} ({v})" for k, v in c["steps_failed"].items()) or "—"
        lines.append(f"| {c['id']} | {c['music_case'] or '—'} | {'oui' if c['coexist'] else 'non'} | "
                     f"{_fmt(c['vram_voice_mib'], ' Mio')} | {_fmt(c['swap_in_s'], ' s')} | "
                     f"{_fmt(c['swap_back_s'], ' s')} | {_fmt(c['residual_mib'], ' Mio')} | "
                     f"{'oui' if c['voice_back'] else 'non'} | "
                     f"{'oui' if cohab_ok(c) else f'non (fuite au-delà de {UNLOAD_RESIDUAL_MAX_MIB} Mio ou voix perdue)'} | "
                     f"{failed} |")
    failures = [m for m in gen + cohab if m["status"] != "ok"]
    if failures:
        lines += ["", "## Échecs", ""]
        lines += [f"- **{m['id']}** ({m['status']}) : {m.get('error') or 'voir cases/' + m['id'] + '.json'}"
                  for m in failures]
    lines += ["", "## Choix proposé (automatique, avant écoute)", ""]
    if choice["model"]:
        lines += [f"- Modèle : `{choice['model']}` ({mc.MODELS[choice['engine']]['label']}), "
                  f"{'sous la cible' if choice['within_target'] else 'sous le seuil seulement'}",
                  f"- Boucles sans coupure mesurées : {choice['loops_ok']}/{choice['loops']}",
                  f"- Chant FR et EN : {choice['singing'] or 'non mesuré'}"]
    else:
        lines.append("- **Aucun modèle utilisable** : la bibliothèque libre reste la seule source de musique.")
    lines += ["", "Règle : licence vérifiée, tous les morceaux produits et audibles, au moins une boucle sans coupure, "
              "morceau le plus lent sous le seuil (la cible d'abord), ni fuite ni voix perdue à la cohabitation ; puis le plus de jointures sans coupure, puis le plus rapide, puis le moins de VRAM. "
              "La qualité musicale se juge à l'oreille : remplir `ecoute-musique.md`.", ""]
    return "\n".join(lines)


def render_listening(gen: list[dict]) -> str:
    lines = ["# Écoute du banc musique", "",
             "Pour chaque morceau : une note de 1 à 5 pour la musique (colle-t-elle à l'ambiance ?), et pour la boucle "
             "(fichier `-jointure` : entend-on le raccord ?). Pour les chansons : comprend-on les paroles ?", "",
             "| Cas | Morceau | Fichier | Musique (1-5) | Boucle (1-5) | Remarques |", "|---|---|---|---|---|---|"]
    for m in gen:
        for t in m["tracks"]:
            if t["status"] == "ok":
                loop = "" if t["kind"] == "instrumental" else "sans objet"
                lines.append(f"| {m['id']} | {t['item']} | `{t.get('file') or '—'}` |  | {loop} |  |")
    return "\n".join(lines) + "\n"


def build(out: Path, meta: dict) -> dict:
    cases = out / "cases"

    def load(name: str) -> dict | None:
        path = cases / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    gen = [gen_metrics(r) for r in (load(c["id"]) for c in mc.GEN_CASES) if r]
    cohab = [cohab_metrics(r) for r in [load(mc.COHAB_CASE["id"])] if r]
    sung = sung_metrics(load("intelligibilite"))
    licences = load("licences") or {}
    choice = choose(gen, sung, cohab)
    report = {"meta": meta, "licences": licences, "gen": gen, "cohab": cohab, "sung": sung, "choice": choice}
    (out / "rapport-musique.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport-musique.md").write_text(render_markdown(meta, licences, gen, cohab, sung, choice), encoding="utf-8")
    (out / "ecoute-musique.md").write_text(render_listening(gen), encoding="utf-8")
    return report
