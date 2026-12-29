"""Rapport du banc VibeVoice-ASR : tableau des cas et choix proposé (VibeVoice remplit `voice`, ou Whisper reste)."""

from __future__ import annotations

import json
from pathlib import Path

from . import vibe_config as vc


def _pct(value) -> str:
    return "—" if value is None else f"{100 * value:.1f} %"


def _num(value, fmt: str = "{:.0f}") -> str:
    return "—" if value is None else fmt.format(value)


def metrics(result: dict) -> dict:
    words = result.get("words") or {}
    speakers = result.get("speakers") or {}
    vram = result.get("vram") or {}
    return {"id": result["id"], "status": result.get("status"), "error": result.get("error"),
            "audio_s": result.get("audio_s"), "stopped": result.get("stopped"), "load_s": result.get("load_s"), "gen_s": result.get("gen_s"),
            "rtf": result.get("rtf"), "peak_mib": vram.get("peak_mib"), "baseline_mib": vram.get("baseline_mib"),
            "overflow": vram.get("overflow"), "wer": words.get("wer"), "nouns": words.get("nouns"),
            "nouns_found": words.get("nouns_found"), "speaker_chunk": speakers.get("per_chunk"),
            "speaker_global": speakers.get("global"), "voices_found": speakers.get("voices_found"),
            "voices_true": speakers.get("voices_true")}


def _failures(m: dict | None, whisper: dict | None) -> list[str]:
    if m is None:
        return ["cas absent"]
    if m["status"] != "ok":
        return [f"{m['status']} : {(m['error'] or '')[:200]}"]
    out = []
    if m["overflow"]:
        out.append("déborde de la carte (mémoire partagée)")
    if m["rtf"] is None or m["rtf"] > vc.MAX_RTF:
        out.append(f"trop lent : {_num(m['rtf'], '{:.2f}')} × la durée (seuil {vc.MAX_RTF})")
    if whisper and whisper.get("wer") is not None and (m["wer"] is None or m["wer"] > whisper["wer"] + vc.MAX_WER_GAP):
        out.append(f"texte moins bon que Whisper : {_pct(m['wer'])} contre {_pct(whisper['wer'])}")
    if m["speaker_chunk"] is None or m["speaker_chunk"] < vc.MIN_SPEAKER_ACC:
        out.append(f"voix mal séparées : {_pct(m['speaker_chunk'])} du temps bien attribué "
                   f"(seuil {_pct(vc.MIN_SPEAKER_ACC)})")
    return out


def choose(all_metrics: list[dict]) -> dict:
    by_id = {m["id"]: m for m in all_metrics}
    whisper = by_id.get("whisper-60s")
    whisper = whisper if whisper and whisper["status"] == "ok" else None
    chunk_fail = _failures(by_id.get("nf4-60s"), whisper)
    long_fail = _failures(by_id.get("nf4-long"), whisper)
    if not chunk_fail:
        stable = by_id["nf4-60s"]["speaker_global"] is not None and \
            by_id["nf4-60s"]["speaker_global"] >= vc.MIN_SPEAKER_ACC
        return {"retained": True, "mode": "morceaux d'une minute", "stable_numbering": stable,
                "reasons": [] if stable else ["les numéros de voix repartent à chaque minute : « voix 1 » ne désigne "
                                              "pas la même personne d'un morceau à l'autre"]}
    if not long_fail:
        return {"retained": True, "mode": "blocs longs", "stable_numbering": True,
                "reasons": [f"morceaux d'une minute : {r}" for r in chunk_fail]
                + ["bloc long mesuré sur un seul dialogue (~7 min) : la tenue sur une séance entière reste à vérifier"]}
    return {"retained": False, "mode": None, "stable_numbering": None,
            "reasons": [f"morceaux d'une minute : {r}" for r in chunk_fail] + [f"bloc long : {r}" for r in long_fail]}


def build(out: Path, meta: dict) -> dict:
    cases = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((out / "cases").glob("*.json"))}
    salon = cases.get("salon", {})
    all_metrics = [metrics(cases[c["id"]]) for c in vc.CASES if c["id"] in cases]
    report = {"meta": meta, "salon": {k: salon.get(k) for k in ("status", "dialogue_s", "synth_s", "reused", "error")},
              "preflight": cases.get("preflight", {}).get("checks") or cases.get("preflight", {}).get("error"),
              "cases": all_metrics, "choice": choose(all_metrics)}
    (out / "rapport-vibevoice.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "rapport-vibevoice.md").write_text(markdown(report, cases), encoding="utf-8")
    return report


def markdown(report: dict, cases: dict) -> str:
    meta, salon, choice = report["meta"], report["salon"], report["choice"]
    lines = [f"# Banc VibeVoice-ASR — {meta.get('date')}{' (simulation)' if meta.get('simulate') else ''}", "",
             f"Carte : {meta.get('gpu') or '—'} ; {vc.VIBEVOICE['label']} ({vc.VIBEVOICE['revision'][:12]}).", "",
             f"Salon : {len(vc.DIALOGUE)} répliques, {len(vc.VOICES)} voix autour d'un micro, "
             f"{_num(salon.get('dialogue_s'))} s par dialogue (répété pour faire une heure). "
             f"Contrôle bitsandbytes : {report['preflight']}.", "",
             "| Cas | État | Audio | Chargement | Calcul | × durée | VRAM pic | TEM | Noms | Voix (morceau) | "
             "Voix (séance) | Voix trouvées / vraies |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in report["cases"]:
        state = m["status"] + (" (déborde)" if m["overflow"] else "") + (" (arrêté tôt)" if m.get("stopped") else "")
        lines.append(f"| {m['id']} | {state} | {_num(m['audio_s'])} s | {_num(m['load_s'])} s | {_num(m['gen_s'])} s | "
                     f"{_num(m['rtf'], '{:.2f}')} | {_num(m['peak_mib'])} Mio | {_pct(m['wer'])} | "
                     f"{_num(m['nouns_found'])}/{_num(m['nouns'])} | {_pct(m['speaker_chunk'])} | "
                     f"{_pct(m['speaker_global'])} | {_num(m['voices_found'], '{:.1f}')} / "
                     f"{_num(m['voices_true'], '{:.1f}')} |")
    lines += ["", "## Choix proposé", ""]
    if choice["retained"]:
        lines.append(f"VibeVoice-ASR retenu ({choice['mode']}) : `docker/gpu-worker` remplit `voice`.")
    else:
        lines.append("Whisper reste : VibeVoice-ASR n'est pas retenu.")
    lines += [f"- {reason}" for reason in choice["reasons"]]
    lines += [f"- {m['id']} : {m['stopped']}" for m in report["cases"] if m.get("stopped")]
    for case_id in ("nf4-long", "nf4-60s"):
        sample = cases.get(case_id, {}).get("sample") or []
        if sample:
            lines += ["", f"## Extrait reconnu ({case_id})", ""]
            lines += [f"- {s['start']:.1f}–{s['end']:.1f} s, voix {s.get('speaker')} (morceau {s['chunk']}) : "
                      f"{s['text']}" for s in sample[:25]]
    return "\n".join(lines) + "\n"
