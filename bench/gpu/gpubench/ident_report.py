"""Banc d'identité v1.2 : agrégation, verdicts et rapport.

Fonctions pures (sans GPU ni numpy) : testées en CI par tests/test_ident_bench.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import ident_config as ic
from . import portrait_config as pc


def voice_metrics(result: dict) -> dict:
    samples = result.get("samples") or []
    ok = [s for s in samples if s["status"] == "ok"]
    audio = sum(s["audio_s"] for s in ok)
    rtf = sum(s["gen_s"] for s in ok) / audio if audio else None
    expected = len(ic.VOICES) * sum(2 if line["marker"] and result["case"]["engine"] == "fish" else 1
                                    for line in ic.LINES)
    return {"id": result["id"], "engine": result["case"]["engine"], "status": result.get("status", "error"),
            "error": result.get("error"), "load_s": result.get("load_s"), "rtf": rtf,
            "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"), "lines_ok": len(ok), "lines": expected,
            "failed": {f"{s['voice']}-{s['line']}{'-marqueur' if s.get('marker') else ''}": s["status"]
                       for s in samples if s["status"] != "ok"},
            "universe_s": rtf * ic.LINES_PER_UNIVERSE * ic.LINE_SECONDS if rtf is not None else None,
            "samples": samples}


def voice_usable(m: dict) -> bool:
    """Toutes les répliques produites, assez vite pour la génération de nuit ; l'émotion se juge à l'oreille."""
    return m["status"] == "ok" and m["lines"] > 0 and m["lines_ok"] == m["lines"] and m["rtf"] is not None \
        and m["rtf"] <= ic.MAX_RTF


def comfy_metrics(result: dict) -> dict:
    samples = result.get("samples") or []
    ok = [s for s in samples if s["status"] == "ok"]
    gen = [s["gen_s"] for s in ok]
    identical = [s for s in ok if s["reproduction_diff"] <= ic.IDENTICAL_MEAN_DIFF_MAX and s["recipe_seed"] == s["seed"]]
    return {"id": result["id"], "status": result.get("status", "error"), "error": result.get("error"),
            "load_s": result.get("load_s"), "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"),
            "images": len(ic.PORTRAITS) * len(ic.SEEDS), "images_ok": len(ok),
            "black": sum(1 for s in ok if s["black"]), "s_per_image": sum(gen) / len(gen) if gen else None,
            "identical": len(identical),
            "variant_diff": (sum(s["variant_diff"] for s in ok) / len(ok)) if ok else None,
            "failed": {f"{s['portrait']}-seed{s['seed']}": s["status"] for s in samples if s["status"] != "ok"},
            "samples": samples}


def comfy_verdict(m: dict | None) -> dict:
    """Utilisable : toutes les images, aucune noire, et chaque portrait refait à l'identique depuis sa recette (ID-13)."""
    if not m:
        return {"usable": False, "reproducible": False, "speed_vs_diffusers": None}
    reproducible = m["images_ok"] == m["images"] > 0 and m["identical"] == m["images_ok"]
    usable = m["status"] == "ok" and reproducible and m["black"] == 0
    speed = m["s_per_image"] / ic.DIFFUSERS_S_PER_IMAGE if m["s_per_image"] is not None else None
    return {"usable": usable, "reproducible": reproducible, "speed_vs_diffusers": speed}


def lp_metrics(result: dict) -> dict:
    video_s, gen_s = result.get("video_s"), result.get("gen_s")
    per = gen_s / video_s if result.get("status") == "ok" and video_s else None
    return {"id": result["id"], "status": result.get("status", "error"), "error": result.get("error"),
            "half": result["case"]["half"], "video_s": video_s, "gen_s": gen_s, "s_per_video_s": per,
            "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"), "source": result.get("source"),
            "file": result.get("file"),
            "usable": per is not None and per <= ic.LP_MAX_S_PER_VIDEO_S,
            "universe_s": per * ic.LINES_PER_UNIVERSE * ic.LINE_SECONDS if per is not None else None}


def _fmt(value, unit: str = "", digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{unit}" if isinstance(value, float) else f"{value}{unit}"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    hours, rest = divmod(int(round(seconds)), 3600)
    return f"{hours} h {rest // 60:02d} min"


def render_markdown(meta: dict, voices: list[dict], comfy: dict | None, lp: list[dict]) -> str:
    gpu = meta.get("gpu") or {}
    lines = [
        "# Banc d'identité v1.2 (GTX 1080) — résultats bruts", "",
        f"- Date : {meta.get('date', '—')}{' (simulation, aucun GPU)' if meta.get('simulate') else ''}",
        f"- Carte : {gpu.get('name', '—')}, {gpu.get('memory_total_mib', '—')} Mio, pilote {gpu.get('driver', '—')}",
        f"- Dernière étape : {meta.get('stage', '—')}, {_duration(meta.get('elapsed_s'))}", "",
        "## Licences (vérifiées le 21/12/2026)", "",
        "| Candidat | Code | Poids | Licence | Usage privé | Note |", "|---|---|---|---|---|---|",
    ]
    for model in ic.MODELS.values():
        code = f"`{model['code_commit'][:8]}`" if model.get("code_commit") else "—"
        weights = f"`{model['revision'][:8]}`" if model.get("revision") else "—"
        lines.append(f"| {model['label']} | {code} | {weights} | [{model['license']}]({model['license_url']}) | "
                     f"{'oui' if model['license_ok'] else 'non'} | {model['license_note']} |")
    lines += ["", "## Voix : Qwen3-TTS contre Fish Speech (ID-13)", "",
              "Même voix de référence (conçue par Qwen3-TTS VoiceDesign 1.7B fp32) clonée par chaque moteur, sur une "
              "réplique neutre et trois répliques d'émotion (peur, colère, menace). Fish Speech les dit aussi avec un "
              "marqueur d'émotion (`(scared)`, `(angry)`, `(scornful)`). RTF = temps de calcul / durée produite. "
              f"Univers type : {ic.LINES_PER_UNIVERSE} répliques de {ic.LINE_SECONDS:.0f} s.", "",
              "| Cas | Statut | Chargement | Répliques | RTF | VRAM delta | Répliques d'un univers | Utilisable | Échecs |",
              "|---|---|---|---|---|---|---|---|---|"]
    for m in voices:
        failed = ", ".join(f"{k} ({v})" for k, v in m["failed"].items()) or "—"
        lines.append(f"| {m['id']} | {m['status']} | {_fmt(m['load_s'], ' s')} | {m['lines_ok']}/{m['lines']} | "
                     f"{_fmt(m['rtf'], '', 2)} | {_fmt(m['vram_delta_mib'], ' Mio')} | {_duration(m['universe_s'])} | "
                     f"{'oui' if voice_usable(m) else 'non'} | {failed} |")
    lines += ["", "L'émotion ne se mesure pas automatiquement : remplir `ecoute-identite.md`.", "",
              "## Images : ComfyUI (ID-13)", ""]
    verdict = comfy_verdict(comfy)
    if comfy:
        lines += [f"SD 1.5 fp32, {ic.IMAGE['width']}×{ic.IMAGE['height']}, {ic.IMAGE['steps']} pas, "
                  f"{ic.IMAGE['sampler']}/{ic.IMAGE['scheduler']}. Chaque portrait est refait depuis la recette "
                  "(workflow et graine) que ComfyUI écrit dans le PNG, puis décliné en variante (même graine, "
                  f"« {ic.VARIANT_SUFFIX.strip(', ')} » ajouté au texte). Écart moyen par pixel sur 255. ComfyUI tourne "
                  "sans cache (`--cache-none`) pour recalculer chaque reproduction : le temps par image compte le "
                  "rechargement du modèle, il majore donc le temps réel.", "",
                  "| Cas | Statut | Images | Noires | s / image | Comparé à diffusers (17,4 s) | Refaites à l'identique "
                  "| Écart moyen des variantes | VRAM delta | Échecs |", "|---|---|---|---|---|---|---|---|---|---|",
                  f"| {comfy['id']} | {comfy['status']} | {comfy['images_ok']}/{comfy['images']} | {comfy['black']} | "
                  f"{_fmt(comfy['s_per_image'], ' s')} | "
                  f"{_fmt(verdict['speed_vs_diffusers'] and 100 * verdict['speed_vs_diffusers'], ' %', 0)} | "
                  f"{comfy['identical']}/{comfy['images_ok']} | {_fmt(comfy['variant_diff'])} | "
                  f"{_fmt(comfy['vram_delta_mib'], ' Mio')} | "
                  f"{', '.join(f'{k} ({v})' for k, v in comfy['failed'].items()) or '—'} |", "",
                  "| Portrait | Graine | Calcul | Refaite | Écart de la reproduction | Écart de la variante |",
                  "|---|---|---|---|---|---|"]
        for s in comfy["samples"]:
            if s["status"] == "ok":
                lines.append(f"| {s['portrait']} | {s['seed']} | {_fmt(s['gen_s'], ' s')} | "
                             f"{_fmt(s['reproduce_s'], ' s')} | {_fmt(s['reproduction_diff'], '', 2)} | "
                             f"{_fmt(s['variant_diff'])} |")
    else:
        lines.append("Non mesuré.")
    lines += ["", "## Portrait animé : LivePortrait (mesure seulement, lot 6)", "",
              "LivePortrait anime le visage d'après une vidéo de conduite (ici un exemple livré), pas d'après l'audio : "
              "la synchronisation avec la réplique demandera une étape de plus au lot 6. Le temps compte toute la commande "
              "(chargement des modèles, détection du visage) sur un court extrait : il majore le coût d'une longue "
              "réplique.", "",
              "| Cas | Statut | Portrait source | Vidéo produite | Calcul | s de calcul par s de vidéo | VRAM delta "
              "| Univers type | Utilisable la nuit |", "|---|---|---|---|---|---|---|---|---|"]
    for m in lp:
        lines.append(f"| {m['id']} | {m['status']} | {m['source'] or '—'} | {_fmt(m['video_s'], ' s')} | "
                     f"{_fmt(m['gen_s'], ' s')} | {_fmt(m['s_per_video_s'], '', 2)} | "
                     f"{_fmt(m['vram_delta_mib'], ' Mio')} | {_duration(m['universe_s'])} | "
                     f"{'oui' if m['usable'] else 'non'} |")
    failures = [m for m in voices + ([comfy] if comfy else []) + lp if m["status"] != "ok"]
    if failures:
        lines += ["", "## Échecs", ""]
        lines += [f"- **{m['id']}** ({m['status']}) : {m.get('error') or 'voir cases/' + m['id'] + '.json'}"
                  for m in failures]
    lines += ["", "## Verdicts automatiques (avant écoute)", "",
              f"- Voix utilisables (toutes les répliques, RTF ≤ {ic.MAX_RTF:.0f}) : "
              f"{', '.join(m['id'] for m in voices if voice_usable(m)) or 'aucune'}",
              f"- ComfyUI : {'utilisable' if verdict['usable'] else 'non retenu'}"
              f"{', portraits refaits à l’identique' if verdict['reproducible'] else ''}",
              f"- LivePortrait (≤ {ic.LP_MAX_S_PER_VIDEO_S:.0f} s de calcul par seconde de vidéo) : "
              f"{', '.join(m['id'] for m in lp if m['usable']) or 'aucun cas'}", ""]
    return "\n".join(lines)


def render_listening(voices: list[dict]) -> str:
    lines = ["# Écoute du banc d'identité v1.2", "",
             "Pour chaque réplique : l'émotion est-elle rendue (1 à 5) ? La voix ressemble-t-elle à la référence "
             "(`refs/<voix>.wav`, 1 à 5) ? Comparer Qwen3-TTS et Fish Speech sur la même ligne.", "",
             "| Voix | Réplique | Cas | Marqueur | Fichier | Émotion (1-5) | Ressemblance (1-5) | Remarques |",
             "|---|---|---|---|---|---|---|---|"]
    rows = sorted(((s["voice"], [line["id"] for line in ic.LINES].index(s["line"]), m["id"], s)
                   for m in voices for s in m["samples"] if s["status"] == "ok"), key=lambda r: r[:3])
    for voice, _, case_id, s in rows:
        lines.append(f"| {voice} | {s['emotion']} | {case_id} | {s.get('marker') or '—'} | `{s.get('file') or '—'}` "
                     "|  |  |  |")
    lines += ["", "Portraits ComfyUI (`images/comfy-sd15-fp32/`) : la reproduction est-elle identique à l'œil ? La "
              "variante garde-t-elle le même personnage ?", ""]
    return "\n".join(lines) + "\n"


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def portraits_metrics(result: dict) -> dict:
    """Temps par image : 1re graine d'un prompt (encodeur de texte compris), 2e graine (encodage réutilisé par le
    cache de ComfyUI quand il est actif), variantes (nouveau texte, image de référence encodée)."""
    samples = result.get("samples") or []
    ok = [s for s in samples if s["status"] == "ok"]
    first = [s["gen_s"] for s in ok if not s["variant"] and s["seed"] == pc.SEEDS[0]]
    second = [s["gen_s"] for s in ok if not s["variant"] and s["seed"] != pc.SEEDS[0]]
    variants = [s["gen_s"] for s in ok if s["variant"]]
    vram = result.get("vram") or {}
    with_encoder = _mean(first + variants)
    return {"id": result["id"], "status": result.get("status", "error"), "error": result.get("error"),
            "load_s": result.get("load_s"), "images": len(pc.plan()), "images_ok": len(ok),
            "black": sum(1 for s in ok if s["black"]), "first_s": _mean(first), "second_s": _mean(second),
            "variant_s": _mean(variants),
            # Sans cache (SD 1.5), les deux graines refont tout : l'écart n'est que du bruit.
            "encoder_s": _mean(first) - _mean(second) if first and second and result["id"] != pc.CASES[0]["id"]
            else None,
            "vram_peak_mib": vram.get("peak_mib"), "vram_delta_mib": vram.get("delta_mib"),
            "ram_peak_mib": result.get("ram_peak_mib"),
            "universe_s": with_encoder * ic.PORTRAITS_PER_UNIVERSE if with_encoder is not None else None,
            "failed": {s["name"]: s["status"] for s in samples if s["status"] != "ok"}}


def render_portraits(meta: dict, portraits: list[dict]) -> str:
    gpu = meta.get("gpu") or {}
    lines = ["# Portraits gratuits sur la GTX 1080 : SD 1.5 et FLUX.2 klein 4B (YVE-495)", "",
             f"- Date : {meta.get('date', '—')}{' (simulation, aucun GPU)' if meta.get('simulate') else ''}",
             f"- Carte : {gpu.get('name', '—')}, {gpu.get('memory_total_mib', '—')} Mio", "",
             f"Par PNJ ({', '.join(n['id'] for n in pc.NPCS)}) et par prompt (court du 26/12, riche) : graines "
             f"{' et '.join(map(str, pc.SEEDS))}, puis les variantes {', '.join(v['id'] for v in pc.VARIANTS)} faites "
             f"depuis le portrait de la graine {pc.SEEDS[0]}. SD 1.5 fp32 {pc.SD15['width']}×{pc.SD15['height']}, "
             f"{pc.SD15['steps']} pas, variantes en image à image (débruitage {pc.SD15['variant_denoise']}). "
             f"FLUX.2 klein : {pc.FLUX2_KLEIN['label']}, {pc.FLUX['width']}×{pc.FLUX['height']}, {pc.FLUX['steps']} "
             "pas, calcul en fp32 (Pascal).", "",
             "Temps par image, modèles déjà chargés. « 1re graine » compte l'encodeur de texte ; pour FLUX.2, la "
             "« 2e graine » réutilise l'encodage (cache de ComfyUI), la différence est le coût de l'encodeur, va-et-vient "
             "des modèles entre RAM et VRAM compris. "
             "SD 1.5 tourne sans cache, comme au banc du 26/12. VRAM : pic de la carte entière (bureau Windows "
             f"compris). Univers type : {ic.PORTRAITS_PER_UNIVERSE} images au temps « avec encodeur ».", "",
             "| Cas | Statut | Images | Noires | Chargement | 1re graine | 2e graine | Encodeur | Variante | "
             "VRAM pic (delta) | RAM du serveur | Univers type | Échecs |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in portraits:
        failed = ", ".join(f"{k} ({v})" for k, v in m["failed"].items()) or "—"
        lines.append(f"| {m['id']} | {m['status']} | {m['images_ok']}/{m['images']} | {m['black']} | "
                     f"{_fmt(m['load_s'], ' s')} | {_fmt(m['first_s'], ' s')} | {_fmt(m['second_s'], ' s')} | "
                     f"{_fmt(m['encoder_s'], ' s')} | {_fmt(m['variant_s'], ' s')} | "
                     f"{_fmt(m['vram_peak_mib'], ' Mio', 0)} ({_fmt(m['vram_delta_mib'], ' Mio', 0)}) | "
                     f"{_fmt(m['ram_peak_mib'], ' Mio', 0)} | {_duration(m['universe_s'])} | {failed} |")
    for m in portraits:
        if m["status"] != "ok":
            lines.append(f"\n- **{m['id']}** ({m['status']}) : {m.get('error') or 'voir cases/' + m['id'] + '.json'}")
    if not portraits:
        lines.append("\nNon mesuré.")
    lines += ["", "La qualité ne se mesure pas automatiquement : Julien juge sur la planche comparative.", ""]
    return "\n".join(lines)


def build(out: Path, meta: dict) -> dict:
    cases = out / "cases"

    def load(name: str) -> dict | None:
        path = cases / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    voices = [voice_metrics(r) for r in (load(c["id"]) for c in ic.VOICE_CASES) if r]
    comfy_result = load(ic.COMFY_CASE["id"])
    comfy = comfy_metrics(comfy_result) if comfy_result else None
    lp = [lp_metrics(r) for r in (load(c["id"]) for c in ic.LP_CASES) if r]
    portraits = [portraits_metrics(r) for r in (load(c["id"]) for c in pc.CASES) if r]
    report = {"meta": meta, "voices": voices, "comfy": comfy, "comfy_verdict": comfy_verdict(comfy), "liveportrait": lp,
              "portraits": portraits}
    (out / "rapport-identite.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport-identite.md").write_text(render_markdown(meta, voices, comfy, lp), encoding="utf-8")
    (out / "rapport-portraits.md").write_text(render_portraits(meta, portraits), encoding="utf-8")
    (out / "ecoute-identite.md").write_text(render_listening(voices), encoding="utf-8")
    return report
