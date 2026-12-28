"""Banc comparatif des portraits gratuits (YVE-495, décision de Julien du 28/12/2026).

Mêmes PNJ (nain, voleuse) et mêmes prompts pour les trois moteurs :
- SD 1.5 fp32 dans ComfyUI sur la GTX 1080 (référence, modèle actuel du serveur GPU) ;
- FLUX.2 klein 4B distillé, poids fp8, dans ComfyUI sur la GTX 1080 (`portraits-flux2-klein-fp8`) ;
- FLUX.2 klein 4B sur Cloudflare Workers AI, offre gratuite (`bench/portraits_cloudflare.py`).

Deux prompts par PNJ, l'ancien prompt court du banc du 26/12 et un prompt riche, pour séparer l'effet du prompt de
celui du modèle. Par PNJ et par prompt : deux graines, puis deux variantes faites en modifiant le portrait de la
première graine, envoyé en image de référence (édition FLUX.2 ; image à image pour SD 1.5, qui n'a pas d'édition).
"""

from __future__ import annotations

from . import ident_config as ic

# --- Modèles (révisions figées le 28/12/2026) -------------------------------------------------------------------------

FLUX2_KLEIN = {
    "label": "FLUX.2 klein 4B distillé (4 pas), poids fp8 de BFL, encodeur de texte Qwen3 4B fp8",
    "diffusion_repo": "black-forest-labs/FLUX.2-klein-4b-fp8",
    "diffusion_revision": "5b4408e59397a4a37ccb46afe426d8ed86379441",
    "diffusion_file": "flux-2-klein-4b-fp8.safetensors",
    "support_repo": "Comfy-Org/Flux-2-Klein-4B",
    "support_revision": "5b3abca5c0dc1ecd4eaf3340868d09063fc1c965",
    "vae_file": "split_files/vae/flux2-vae.safetensors",
    # Version fp8 du même Qwen3 4B (le bf16 de ce dépôt a la même empreinte que celui de Flux-2-Klein-4B) : ComfyUI
    # garde le format du fichier pour l'encodeur de FLUX.2, un drapeau de démarrage ne le convertit pas.
    "text_encoder_repo": "Comfy-Org/Z-Image-Turbo",
    "text_encoder_revision": "6fc90a3b1b653e935a0d175e260736de25b84df5",
    "text_encoder_file": "split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors",
    "license": "apache-2.0",
    "license_url": "https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8",
    "license_note": "FLUX.2 klein 4B et Qwen3 4B : Apache 2.0 (poids et code), usage commercial permis.",
}

# --- PNJ et prompts ----------------------------------------------------------------------------------------------------

# Cadrage demandé par LivePortrait (visage entier) et fond neutre pour le détourage rembg.
FRAMING = ("Head and shoulders framing, full face visible and centered, looking at the viewer, space above the head. "
           "Plain neutral dark grey background. Realistic dark fantasy illustration, detailed painterly style. "
           "No text, no frame.")

NPCS = [
    {"id": "nain",
     "short": ic.PORTRAITS[0]["prompt"],
     "rich": "Bust portrait of a grumpy old dwarf blacksmith, about seventy years old, broad weathered face with deep "
             "wrinkles, ruddy tanned skin smudged with soot, bushy grey eyebrows, small sharp grey eyes, large crooked "
             "nose, long grey beard in two thick braids bound with iron rings, scorched leather apron over a rough "
             "brown wool shirt, scowling impatient expression. Warm forge light from the side, soft fill light."},
    {"id": "voleuse",
     "short": ic.PORTRAITS[1]["prompt"],
     "rich": "Bust portrait of a young human woman thief, about twenty-two years old, slim face with high cheekbones, "
             "light olive skin with a few freckles, sharp green eyes, short messy dark brown hair, thin scar on the "
             "chin, dark leather jacket with the hood down and a grey scarf, mocking half-smile, wary look. Cool soft "
             "light from the side with a warm rim light."},
]
PROMPT_KINDS = ["short", "rich"]
SEEDS = ic.SEEDS
VARIANTS = [
    {"id": "capuche-rouge", "change": "now wearing a red hood over the head"},
    {"id": "blesse", "change": "now wounded: a bloody bandage across the forehead and a bruised cheek"},
]


def prompt(npc: dict, kind: str) -> str:
    """Prompt d'un portrait : l'ancien prompt court garde son style du 26/12, le riche ajoute le cadrage."""
    return f"{npc['short']}, {ic.PORTRAIT_STYLE}" if kind == "short" else f"{npc['rich']} {FRAMING}"


def edit_prompt(change: str) -> str:
    """Consigne d'édition FLUX.2 : la personne de l'image de référence, un seul détail change."""
    return (f"The same person as in the reference image, same face, same age, same clothes and same framing, {change}. "
            "Keep the plain neutral background and the painterly style.")


def variant_prompt(npc: dict, kind: str, change: str) -> str:
    """SD 1.5 n'a pas d'édition : image à image depuis le portrait, avec le prompt complété du changement."""
    return f"{prompt(npc, kind)}, {change}"


# --- Recettes ComfyUI (format API) -------------------------------------------------------------------------------------

SD15 = {"width": ic.IMAGE["width"], "height": ic.IMAGE["height"], "steps": ic.IMAGE["steps"], "cfg": ic.IMAGE["cfg"],
        "variant_denoise": 0.6}
FLUX = {"width": 768, "height": 1024, "steps": 4}
# Cloudflare : images de référence de moins de 512 px de côté.
CLOUDFLARE = {"model": "@cf/black-forest-labs/flux-2-klein-4b", "width": FLUX["width"], "height": FLUX["height"],
              "reference_max_side": 511}

CASES = [
    {"id": "portraits-sd15-fp32", "engine": "portraits", "model": "sd15", "timeout": 2 * 3600},
    {"id": "portraits-flux2-klein-fp8", "engine": "portraits", "model": "flux2", "timeout": 3 * 3600},
]


def sd15_workflow(text: str, seed: int, prefix: str, reference: str | None = None) -> dict:
    """Portrait SD 1.5 (mêmes réglages que le serveur GPU), ou image à image depuis `reference` (dossier d'entrée)."""
    recipe = ic.workflow("", seed, prefix)
    recipe["2"]["inputs"]["text"] = text
    if reference:
        recipe["8"] = {"class_type": "LoadImage", "inputs": {"image": reference}}
        recipe["9"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["8", 0], "vae": ["1", 2]}}
        recipe["5"]["inputs"].update(latent_image=["9", 0], denoise=SD15["variant_denoise"])
        del recipe["4"]
    return recipe


def flux_workflow(text: str, seed: int, prefix: str, reference: str | None = None) -> dict:
    """FLUX.2 klein 4B distillé, d'après les modèles officiels ComfyUI « Text to Image » et « Image Edit (Distilled) »."""
    w, h = FLUX["width"], FLUX["height"]
    recipe = {
        # Poids tels que publiés (fp8, couches sensibles gardées en bf16/fp32), comme le modèle officiel.
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": FLUX2_KLEIN["diffusion_file"],
                                                     "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b_fp8_mixed.safetensors", "type": "flux2",
                                                     "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": text}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "7": {"class_type": "Flux2Scheduler", "inputs": {"steps": FLUX["steps"], "width": w, "height": h}},
        "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                                                     "cfg": 1.0}},
        "11": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["9", 0], "guider": ["10", 0], "sampler": ["8", 0], "sigmas": ["7", 0],
                          "latent_image": ["6", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": prefix}},
    }
    if reference:
        # Le portrait encodé est joint aux deux conditionnements, comme dans le modèle officiel d'édition.
        recipe["14"] = {"class_type": "LoadImage", "inputs": {"image": reference}}
        recipe["15"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["14", 0], "vae": ["3", 0]}}
        recipe["16"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["4", 0], "latent": ["15", 0]}}
        recipe["17"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["5", 0], "latent": ["15", 0]}}
        recipe["10"]["inputs"].update(positive=["16", 0], negative=["17", 0])
    return recipe


WORKFLOWS = {"sd15": sd15_workflow, "flux2": flux_workflow}


def plan() -> list[dict]:
    """Toutes les images d'un moteur, dans l'ordre : les portraits d'abord, puis les variantes du portrait n° 1."""
    items = []
    for npc in NPCS:
        for kind in PROMPT_KINDS:
            base = f"{npc['id']}-{kind}"
            for seed in SEEDS:
                items.append({"name": f"{base}-seed{seed}", "npc": npc["id"], "kind": kind, "seed": seed,
                              "variant": None, "reference": None})
            for variant in VARIANTS:
                items.append({"name": f"{base}-{variant['id']}", "npc": npc["id"], "kind": kind, "seed": SEEDS[0],
                              "variant": variant["id"], "reference": f"{base}-seed{SEEDS[0]}"})
    return items


def text_for(item: dict, model: str) -> str:
    npc = next(n for n in NPCS if n["id"] == item["npc"])
    if not item["variant"]:
        return prompt(npc, item["kind"])
    change = next(v["change"] for v in VARIANTS if v["id"] == item["variant"])
    return variant_prompt(npc, item["kind"], change) if model == "sd15" else edit_prompt(change)
