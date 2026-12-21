"""Matrice du banc d'identité v1.2 (CDC Identité visuelle et sonore des PNJ, lot 0, ID-13 et ID-14).

Trois candidats, chacun dans son image Docker (dépendances incompatibles entre elles) :
- Fish Speech S1-mini à côté de Qwen3-TTS 1.7B Base (le clonage retenu en 2026-11), jugé sur les émotions des répliques
  fétiches (peur, colère, menace) ;
- ComfyUI comme moteur d'images, avec le modèle déjà retenu (SD 1.5 fp32) : vitesse, et refaire un portrait à
  l'identique depuis la recette (workflow et graine) enregistrée dans le PNG ;
- LivePortrait : mesure seulement (vitesse, mémoire) pour le portrait animé du lot 6.
"""

from __future__ import annotations

# --- Modèles et licences (vérifiées le 21/12/2026, révisions figées) ---------------------------------------------

FISH = {
    "label": "Fish Speech S1-mini (OpenAudio S1-mini, 0,5 milliard de paramètres)",
    "code": "https://github.com/fishaudio/fish-speech",
    "code_commit": "d3df50503b36314a964f66cac1af1e19e95bcfa3",
    "repo": "fishaudio/s1-mini",
    "revision": "f4b445029346701e082b60bb63fcc2d1bb17a0e2",
    # Dépôt « gated » (acceptation automatique) : il faut un jeton Hugging Face d'un compte qui a accepté les conditions.
    "gated": True,
    "license": "cc-by-nc-sa-4.0",
    "license_url": "https://huggingface.co/fishaudio/s1-mini",
    "license_ok": True,
    "license_note": "Code Apache 2.0 ; poids CC-BY-NC-SA 4.0 : usage non commercial seulement, attribution, partage "
                    "à l'identique des modèles dérivés. Acceptable pour l'usage privé entre amis (CDC §7) ; à revoir "
                    "si l'usage s'élargit ou devient commercial.",
}

QWEN = {
    "label": "Qwen3-TTS 1.7B (VoiceDesign pour la référence, Base pour le clonage)",
    "design": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "design_revision": "5ecdb67327fd37bb2e042aab12ff7391903235d3",
    "clone": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    "license": "apache-2.0",
    "license_url": "https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    "license_ok": True,
    "license_note": "Apache 2.0 (code et poids).",
}

COMFY = {
    "label": "ComfyUI v0.49.3 avec Stable Diffusion 1.5",
    "code": "https://github.com/comfyanonymous/ComfyUI",
    "code_commit": "a75193d3fb7218b5bc53d8be6f2542a6cbcc5def",
    "repo": "Comfy-Org/stable-diffusion-1.5",
    "revision": "9cfd069101959ca3828bf9c04a4419870832b74f",
    "checkpoint": "v1-5-pruned-emaonly.safetensors",
    "license": "creativeml-openrail-m",
    "license_url": "https://huggingface.co/Comfy-Org/stable-diffusion-1.5",
    "license_ok": True,
    "license_note": "ComfyUI GPL 3.0 (outil lancé à part, rien n'est lié au code de la plateforme) ; SD 1.5 "
                    "CreativeML OpenRAIL-M, le même modèle que le serveur GPU actuel.",
}

LIVEPORTRAIT = {
    "label": "LivePortrait",
    "code": "https://github.com/KwaiVGI/LivePortrait",
    "code_commit": "9b294b3d0536135442ea73cb01e6cb3ca7029dd3",
    "repo": "KlingTeam/LivePortrait",
    "revision": "82a4fa6735ca58432b6ce39301b4b9ee066dea47",
    "license": "mit",
    "license_url": "https://github.com/KwaiVGI/LivePortrait/blob/main/LICENSE",
    "license_ok": True,
    "license_note": "Code et poids MIT ; le détecteur de visage InsightFace (buffalo_l) qu'il télécharge est réservé à "
                    "la recherche non commerciale : acceptable pour l'usage privé, à revoir sinon.",
}

MODELS = {"fish": FISH, "qwen": QWEN, "comfy": COMFY, "liveportrait": LIVEPORTRAIT}

# --- Voix : Qwen3-TTS (chaîne retenue) contre Fish Speech, sur la même voix de référence ----------------------------

# Voix de référence conçue par VoiceDesign 1.7B fp32 (comme le serveur GPU), puis clonée par chaque moteur.
VOICES = [
    {"id": "nain-ronchon",
     "instruct": "Voix d'homme âgé, grave et rocailleuse, ton bourru et impatient, débit lent, léger grognement en fin "
                 "de phrase.",
     "ref_text": "Encore des voyageurs ? Écoutez-moi bien : ma forge n'est pas une auberge. Si vous voulez une lame, "
                 "payez d'avance, et ne touchez à rien tant que je ne vous l'ai pas dit."},
    {"id": "voleuse",
     "instruct": "Voix de jeune femme, vive et un peu rauque, débit rapide, ton moqueur et méfiant.",
     "ref_text": "Tu cherches quelqu'un qui connaît les toits de la ville ? Ça tombe bien, c'est moi. Mais je ne travaille "
                 "pas pour rien, et je ne pose jamais de questions."},
]

# ID-13 : peur, colère et menace, plus une réplique neutre comme témoin. Fish Speech reçoit en plus un marqueur
# d'émotion de sa liste (le français fait partie des langues qui les acceptent) ; il est aussi mesuré sans marqueur.
LINES = [
    {"id": "neutre", "emotion": "neutre", "marker": None,
     "text": "Bienvenue, étranger. Qu'est-ce qui t'amène si loin de la route ?"},
    {"id": "peur", "emotion": "peur", "marker": "(scared)",
     "text": "Non… non, pas la crypte ! Je vous en supplie, ne m'obligez pas à redescendre là-dedans !"},
    {"id": "colere", "emotion": "colère", "marker": "(angry)",
     "text": "Tu as volé ma meilleure lame et tu oses revenir ici ? Dehors, avant que je te jette moi-même !"},
    {"id": "menace", "emotion": "menace", "marker": "(scornful)",
     "text": "Fais encore un pas vers ce coffre, et ce sera le dernier. Je ne le répéterai pas."},
]

LANGUAGE = "French"
SEED = 1080
QWEN_CASE = {"id": "qwen-base-1.7b-fp32", "engine": "qwen", "dtype": "float32"}
# Pas de bf16 sur Pascal : Fish Speech tourne en fp32 ou en fp16 (son option --half).
# Délai d'une heure : si le modèle ne se charge pas, Fish Speech attend son fil sans fin au lieu d'échouer.
FISH_CASES = [
    {"id": "fish-s1mini-fp32", "engine": "fish", "dtype": "float32", "timeout": 3600},
    {"id": "fish-s1mini-fp16", "engine": "fish", "dtype": "float16", "timeout": 3600},
]
VOICE_CASES = [QWEN_CASE, *FISH_CASES]

# Une voix plus lente que cela n'est pas utilisable même la nuit (Qwen 1.7B Base : RTF 5,6 au banc de 2026-11).
MAX_RTF = 10.0

# --- Images : ComfyUI, même modèle et mêmes réglages que le serveur GPU (SD 1.5 fp32, 25 pas, dessin à 512 px) -----

PORTRAIT_STYLE = "fantasy character portrait, painterly, detailed face, dramatic lighting, upper body"
PORTRAITS = [
    {"id": "nain", "prompt": "grumpy old dwarf blacksmith, braided grey beard, soot on his face, leather apron"},
    {"id": "voleuse", "prompt": "young human thief, short dark hair, mocking smile, hooded leather jacket"},
]
NEGATIVE_PROMPT = "blurry, deformed, extra fingers, extra heads, text, watermark, lowres"
SEEDS = [11, 22]
IMAGE = {"width": 512, "height": 768, "steps": 25, "cfg": 7.0, "sampler": "euler", "scheduler": "normal"}
# Variante : même recette et même graine, un détail du texte change ; l'image doit rester proche de l'original.
VARIANT_SUFFIX = ", wearing a red hood"
COMFY_CASE = {"id": "comfy-sd15-fp32", "engine": "comfy"}
# Le banc de 2026-11 a mesuré 17,4 s par portrait 512×768 avec diffusers (SD 1.5 fp32).
DIFFUSERS_S_PER_IMAGE = 17.4
# Refaire à l'identique : écart moyen par pixel (0 à 255) toléré entre l'original et sa reproduction.
IDENTICAL_MEAN_DIFF_MAX = 1.0


def workflow(prompt: str, seed: int, prefix: str) -> dict:
    """Recette ComfyUI (format API) d'un portrait : c'est elle, avec la graine, qui est conservée avec l'image."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": COMFY["checkpoint"]}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": f"{prompt}, {PORTRAIT_STYLE}"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": NEGATIVE_PROMPT}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": IMAGE["width"], "height": IMAGE["height"], "batch_size": 1}},
        "5": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
                         "seed": seed, "steps": IMAGE["steps"], "cfg": IMAGE["cfg"], "sampler_name": IMAGE["sampler"],
                         "scheduler": IMAGE["scheduler"], "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }


# --- Portrait animé : LivePortrait, mesure seulement (lot 6, ID-14) -----------------------------------------------

# Portrait source : celui produit par ComfyUI s'il existe, sinon l'exemple livré avec LivePortrait. Vidéo de conduite :
# un exemple livré (LivePortrait anime un visage d'après une vidéo ou un modèle de mouvement, pas d'après l'audio).
LP_DRIVING = "assets/examples/driving/d0.mp4"
LP_SOURCE_FALLBACK = "assets/examples/source/s0.jpg"
LP_CASES = [
    {"id": "liveportrait-fp32", "engine": "liveportrait", "half": False},
    {"id": "liveportrait-fp16", "engine": "liveportrait", "half": True},
]
# Pré-généré la nuit (ID-14) : une réplique de 6 s ne doit pas coûter plus d'une minute de calcul.
LP_MAX_S_PER_VIDEO_S = 10.0

# --- Univers type (mêmes hypothèses que config.UNIVERSE) ------------------------------------------------------------

LINES_PER_UNIVERSE = 38 * 10 + 30 * 6  # 38 voix × 10 fétiches + 30 PNJ × 6 répliques de scénario
LINE_SECONDS = 6.0
PORTRAITS_PER_UNIVERSE = 38 * 4


def fish_text(line: dict, with_marker: bool) -> str:
    return f"{line['marker']} {line['text']}" if with_marker and line["marker"] else line["text"]
