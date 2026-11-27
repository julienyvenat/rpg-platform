"""Agrégation des cas, choix des modèles, estimation pour un univers type et rapports.

Fonctions pures (sans GPU) : testées en CI par tests/test_gpu_bench.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config

# Au-delà, un portrait SDXL est jugé trop lent pour proposer 4 candidats par PNJ.
SDXL_MAX_S_PER_IMAGE = 90.0


def case_metrics(result: dict) -> dict:
    metrics = {"id": result["id"], "kind": result["kind"], "status": result.get("status", "error"),
               "load_s": result.get("load_s"), "vram_delta_mib": (result.get("vram") or {}).get("delta_mib"),
               "vram_peak_mib": (result.get("vram") or {}).get("peak_mib"),
               "torch_peak_mib": result.get("torch_peak_mib"),
               "error": result.get("error") or result.get("reason")}
    samples = result.get("samples") or []
    if result["kind"] == "tts":
        metrics["mode"] = result["case"]["mode"]
        gen = sum(s["gen_s"] for s in samples)
        audio = sum(s["audio_s"] for s in samples)
        metrics["rtf"] = gen / audio if audio else None
        metrics["samples"] = len(samples)
    else:
        metrics["family"] = result["case"]["family"]
        metrics["s_per_image"] = sum(s["gen_s"] for s in samples) / len(samples) if samples else None
        metrics["black_images"] = sum(1 for s in samples if s.get("black"))
        metrics["samples"] = len(samples)
        if metrics["status"] == "ok" and samples and metrics["black_images"] == len(samples):
            metrics["status"] = "black"
    return metrics


def _usable(metrics: list[dict], **filters) -> list[dict]:
    out = []
    for m in metrics:
        if m["status"] != "ok" or not all(m.get(k) == v for k, v in filters.items()):
            continue
        if m["kind"] == "tts" and m.get("rtf") is None:
            continue
        if m["kind"] == "image" and (m.get("s_per_image") is None or m.get("black_images")):
            continue
        out.append(m)
    return out


def _fastest(candidates: list[dict], key: str) -> dict | None:
    return min(candidates, key=lambda m: m[key]) if candidates else None


def choose(metrics: list[dict]) -> dict:
    design = _fastest(_usable(metrics, kind="tts", mode="design"), "rtf")
    clones = _usable(metrics, kind="tts", mode="clone")
    clone_live = _fastest(clones, "rtf")  # répliques improvisées (S-3) : la plus rapide
    big = [m for m in clones if "1.7b" in m["id"]]
    clone_batch = _fastest(big, "rtf") or clone_live  # pré-génération : 1.7B si elle tient sur la carte
    sdxl = _fastest(_usable(metrics, kind="image", family="sdxl"), "s_per_image")
    sd15 = _fastest(_usable(metrics, kind="image", family="sd15"), "s_per_image")
    image = sdxl if sdxl and sdxl["s_per_image"] <= SDXL_MAX_S_PER_IMAGE else (sd15 or sdxl)
    return {key: (m["id"] if m else None) for key, m in
            {"voice_design": design, "clone_batch": clone_batch, "clone_live": clone_live, "image": image}.items()}


def estimate_universe(metrics: list[dict], choices: dict, universe: dict | None = None) -> dict:
    u = dict(config.UNIVERSE if universe is None else universe)
    by_id = {m["id"]: m for m in metrics}
    voices = u["npcs"] + u["speaking_monster_types"]
    design_audio = voices * u["voice_candidates"] * u["ref_seconds"]
    clone_audio = (voices * u["signature_lines"] + u["npcs"] * u["scenario_lines"]) * u["line_seconds"]
    portraits = (u["npcs"] + u["speaking_monster_types"]) * u["portrait_candidates"]

    def part(choice_key: str, quantity: float, metric: str) -> float | None:
        m = by_id.get(choices.get(choice_key) or "")
        return quantity * m[metric] if m and m.get(metric) is not None else None

    parts = {
        "voice_design_s": part("voice_design", design_audio, "rtf"),
        "clone_lines_s": part("clone_batch", clone_audio, "rtf"),
        "portraits_s": part("image", portraits, "s_per_image"),
    }
    known = [v for v in parts.values() if v is not None]
    return {"universe": u, "voices": voices, "lines": int(clone_audio / u["line_seconds"]), "portraits": portraits,
            **parts, "total_s": sum(known) if len(known) == len(parts) else None,
            "complete": len(known) == len(parts)}


def _fmt(value, unit: str = "", digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{unit}" if isinstance(value, float) else f"{value}{unit}"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    hours, rest = divmod(int(round(seconds)), 3600)
    return f"{hours} h {rest // 60:02d} min"


def render_markdown(meta: dict, metrics: list[dict], choices: dict, estimate: dict) -> str:
    gpu = meta.get("gpu") or {}
    lines = [
        "# Banc GTX 1080 — résultats bruts",
        "",
        f"- Date : {meta.get('date', '—')}",
        f"- Carte : {gpu.get('name', '—')}, {gpu.get('memory_total_mib', '—')} Mio, pilote {gpu.get('driver', '—')}",
        f"- torch {meta.get('torch', '—')}, CUDA {meta.get('cuda', '—')}, capacité {meta.get('capability', '—')}",
        f"- Durée totale du banc : {_duration(meta.get('elapsed_s'))}",
        "",
        "La VRAM « pic » est celle de toute la carte (bureau Windows compris) ; « delta » retire l'usage mesuré avant le cas.",
        "",
        "## Voix (Qwen3-TTS, français)",
        "",
        "RTF = temps de calcul / durée audio produite (moins de 1 : plus rapide que le temps réel).",
        "",
        "| Cas | Statut | Chargement | RTF | VRAM pic | VRAM delta | Échantillons |",
        "|---|---|---|---|---|---|---|",
    ]
    for m in metrics:
        if m["kind"] == "tts":
            lines.append(f"| {m['id']} | {m['status']} | {_fmt(m['load_s'], ' s', 1)} | {_fmt(m.get('rtf'))} | "
                         f"{_fmt(m['vram_peak_mib'], ' Mio')} | {_fmt(m['vram_delta_mib'], ' Mio')} | {m['samples']} |")
    lines += ["", "## Images (portraits)", "",
              "| Cas | Statut | Chargement | s / image | VRAM pic | VRAM delta | Images noires |",
              "|---|---|---|---|---|---|---|"]
    for m in metrics:
        if m["kind"] == "image":
            lines.append(f"| {m['id']} | {m['status']} | {_fmt(m['load_s'], ' s', 1)} | "
                         f"{_fmt(m.get('s_per_image'), ' s', 1)} | {_fmt(m['vram_peak_mib'], ' Mio')} | "
                         f"{_fmt(m['vram_delta_mib'], ' Mio')} | {m.get('black_images', 0)} |")
    failures = [m for m in metrics if m["status"] not in ("ok",)]
    if failures:
        lines += ["", "## Échecs", ""]
        lines += [f"- **{m['id']}** ({m['status']}) : {m.get('error') or 'voir cases/' + m['id'] + '.json'}"
                  for m in failures]
    u = estimate["universe"]
    lines += [
        "", "## Choix proposé (avant écoute)", "",
        f"- Conception de voix : `{choices['voice_design'] or 'aucun cas réussi'}`",
        f"- Clonage, pré-génération : `{choices['clone_batch'] or 'aucun cas réussi'}`",
        f"- Clonage, répliques improvisées : `{choices['clone_live'] or 'aucun cas réussi'}`",
        f"- Portraits : `{choices['image'] or 'aucun cas réussi'}` (SDXL retenu s'il reste sous "
        f"{SDXL_MAX_S_PER_IMAGE:.0f} s par image)",
        "", "Le choix définitif dépend de l'écoute (`ecoute.md`) : qualité du français et ressemblance du clonage.",
        "", "## Univers type", "",
        f"Hypothèses : {u['npcs']} PNJ, {u['speaking_monster_types']} types de monstres parlants, "
        f"{u['voice_candidates']} voix candidates de {u['ref_seconds']:.0f} s, {u['portrait_candidates']} portraits "
        f"candidats, {u['signature_lines']} répliques fétiches par voix, {u['scenario_lines']} répliques de scénario "
        f"par PNJ, {u['line_seconds']:.0f} s par réplique.",
        "",
        "| Étape | Volume | Temps GPU |", "|---|---|---|",
        f"| Voix candidates | {estimate['voices'] * u['voice_candidates']} | {_duration(estimate['voice_design_s'])} |",
        f"| Répliques clonées | {estimate['lines']} | {_duration(estimate['clone_lines_s'])} |",
        f"| Portraits candidats | {estimate['portraits']} | {_duration(estimate['portraits_s'])} |",
        f"| **Total** | | **{_duration(estimate['total_s'])}** |",
        "",
    ]
    return "\n".join(lines)


def render_listening_sheet(metrics: list[dict], results: list[dict]) -> str:
    lines = ["# Grille d'écoute et de regard", "",
             "Note chaque échantillon de 1 (inutilisable) à 5 (parfait) et ajoute un commentaire si besoin.",
             "Voix : naturel du français, accent, prononciation, émotion. Clonage : la voix ressemble-t-elle à la "
             "référence (`refs/`) ? Portraits : fidélité à la description, défauts (mains, visage).", "",
             "| Fichier | Note (1-5) | Commentaire |", "|---|---|---|"]
    ok = {m["id"] for m in metrics if m["status"] == "ok"}
    for result in results:
        if result["id"] in ok:
            lines += [f"| {s['file']} |  |  |" for s in result.get("samples") or []]
    return "\n".join(lines) + "\n"


def build(out: Path, meta: dict) -> dict:
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((out / "cases").glob("*.json"))]
    order = [c["id"] for c in config.TTS_CASES + config.IMAGE_CASES]
    results.sort(key=lambda r: order.index(r["id"]) if r["id"] in order else len(order))
    metrics = [case_metrics(r) for r in results]
    choices = choose(metrics)
    estimate = estimate_universe(metrics, choices)
    report = {"meta": meta, "metrics": metrics, "choices": choices, "estimate": estimate}
    (out / "rapport.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport.md").write_text(render_markdown(meta, metrics, choices, estimate), encoding="utf-8")
    (out / "ecoute.md").write_text(render_listening_sheet(metrics, results), encoding="utf-8")
    return report
