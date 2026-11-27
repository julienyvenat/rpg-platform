"""Matrice du banc GTX 1080 et hypothèses de l'univers type (CDC identité PNJ, lot 0)."""

from __future__ import annotations

LANGUAGE = "French"

# Ordre important : VoiceDesign produit la voix de référence clonée ensuite par les modèles Base.
# Pascal (sm_61) n'a pas de bf16 matériel et un fp16 très lent : on mesure fp32 et fp16.
TTS_CASES = [
    {"id": "voicedesign-1.7b-fp32", "model": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "mode": "design", "dtype": "float32"},
    {"id": "voicedesign-1.7b-fp16", "model": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "mode": "design", "dtype": "float16"},
    {"id": "base-0.6b-fp32", "model": "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "mode": "clone", "dtype": "float32"},
    {"id": "base-0.6b-fp16", "model": "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "mode": "clone", "dtype": "float16"},
    {"id": "base-1.7b-fp32", "model": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "mode": "clone", "dtype": "float32"},
    {"id": "base-1.7b-fp16", "model": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "mode": "clone", "dtype": "float16"},
]

# Poids téléchargés en variante fp16 (moitié moins de disque), calcul en fp32 ou fp16.
IMAGE_CASES = [
    {"id": "sd15-fp32", "model": "stable-diffusion-v1-5/stable-diffusion-v1-5", "family": "sd15", "dtype": "float32",
     "width": 512, "height": 768, "steps": 25, "offload": False},
    {"id": "sd15-fp16", "model": "stable-diffusion-v1-5/stable-diffusion-v1-5", "family": "sd15", "dtype": "float16",
     "width": 512, "height": 768, "steps": 25, "offload": False},
    {"id": "sdxl-fp16-offload", "model": "stabilityai/stable-diffusion-xl-base-1.0", "family": "sdxl", "dtype": "float16",
     "width": 832, "height": 1216, "steps": 25, "offload": True},
    {"id": "sdxl-fp32-offload", "model": "stabilityai/stable-diffusion-xl-base-1.0", "family": "sdxl", "dtype": "float32",
     "width": 832, "height": 1216, "steps": 25, "offload": True},
]

# Voix des PNJ de test : description (instruct) et réplique de référence de 10 à 15 s.
VOICES = [
    {
        "id": "nain-ronchon",
        "instruct": "Voix d'homme âgé, grave et rocailleuse, ton bourru et impatient, débit lent, léger grognement en fin de phrase.",
        "ref_text": "Encore des voyageurs ? Écoutez-moi bien : ma forge n'est pas une auberge. Si vous voulez une lame, payez d'avance, "
                    "et ne touchez à rien tant que je ne vous l'ai pas dit.",
    },
    {
        "id": "elfe-mystique",
        "instruct": "Voix de femme jeune, douce et posée, timbre clair, débit calme et légèrement chantant, ton mystérieux.",
        "ref_text": "Les étoiles se sont tues cette nuit, et la forêt retient son souffle. Quelque chose approche du vieux gué, "
                    "voyageurs. Restez sur le sentier et ne répondez pas aux voix.",
    },
]

# Répliques clonées : fétiches courtes et réplique de scénario plus longue.
LINES = [
    "Bienvenue, étranger. Qu'est-ce qui t'amène si loin de la route ?",
    "Pas un pas de plus, ou tu goûteras de mon marteau !",
    "Cent pièces d'or ? Tu me prends pour un benêt. Soixante, et c'est déjà généreux.",
    "Hier soir, la vieille grange des Morel a brûlé jusqu'aux fondations. Personne n'a vu le feu prendre, "
    "mais on raconte qu'une silhouette encapuchonnée rôdait près du puits juste avant.",
]

PORTRAIT_STYLE = "fantasy character portrait, painterly, detailed face, dramatic lighting, upper body"
PORTRAITS = [
    "grumpy old dwarf blacksmith, braided grey beard, soot on his face, leather apron",
    "young elven seer, silver hair, pale green eyes, hooded cloak with leaves",
]
NEGATIVE_PROMPT = "blurry, deformed, extra fingers, text, watermark, lowres"
SEEDS = [11, 22]

# Univers type pour l'estimation du temps GPU (modifiable dans le rapport).
UNIVERSE = {
    "npcs": 30,                 # PNJ nommés
    "speaking_monster_types": 8,  # types de monstres qui parlent (identité de type)
    "voice_candidates": 4,      # candidates VoiceDesign par voix (CDC : 3 à 5)
    "ref_seconds": 15.0,        # durée d'un extrait de référence
    "portrait_candidates": 4,   # portraits proposés par PNJ ou type
    "signature_lines": 10,      # répliques fétiches par voix
    "scenario_lines": 6,        # répliques de scénario par PNJ
    "line_seconds": 6.0,        # durée moyenne d'une réplique
}
