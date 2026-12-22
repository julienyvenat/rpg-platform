"""Matrice du banc musique (CDC Musique générée en local, lot 0) : modèles, licences, morceaux et seuils.

MG-11 : ACE-Step 1.5 d'abord, puis ACE Music v1 Flash seulement si la licence de ses poids le permet.
"""

from __future__ import annotations

# MG-8 : morceaux de 2 à 3 minutes ; la génération a lieu la nuit, par lot (MG-3), donc on juge le temps par morceau.
DURATION_S = 150.0
TARGET_GEN_S = 600.0  # 10 min par morceau : une soixantaine de morceaux par nuit
MAX_GEN_S = 1800.0  # 30 min : encore une quinzaine par nuit ; au-delà, le cas s'arrête après le premier morceau

# Préparation d'une boucle (MG-8) : fondu enchaîné de la fin vers le début, et seuils d'une jointure sans coupure.
LOOP_XFADE_S = 2.0
SEAM_WINDOW_S = 0.5  # niveau comparé de part et d'autre de la jointure
SEAM_SPECTRUM_S = 2.0  # timbre comparé de part et d'autre de la jointure
SILENCE_DBFS = -50.0
LOOP_JUMP_DB_MAX = 6.0
LOOP_SIMILARITY_MIN = 0.8
EDGE_SILENCE_MAX_S = 1.0
MUTE_DBFS = -45.0  # un morceau plus faible que cela est compté comme muet (NaN du fp16, par exemple)
EXCERPT_S = 10.0  # extrait d'écoute : 10 s de fin, la jointure, 10 s de début

# Chant (lot 5) : taux d'erreur de mots de Whisper sur les paroles, mesure grossière d'intelligibilité.
SUNG_WER_OK = 0.35
SUNG_WER_PARTIAL = 0.6
WHISPER_MODEL = "medium"

# --- Modèles et licences (vérifiées le 20/12/2026, révisions figées) ---------------------------------------------

ACE15 = {
    "label": "ACE-Step 1.5 (turbo)",
    "code": "https://github.com/ace-step/ACE-Step-1.5",
    "code_commit": "2e59c9d00d62c86ddb3d3b779203a20663f001f7",
    "repo": "ACE-Step/Ace-Step1.5",
    "revision": "19671f406d603126926c1b7e2adc169acbcade22",
    "lm_repo": "ACE-Step/acestep-5Hz-lm-0.6B",
    "lm_revision": "148d8ea0225bdab342ee1ae3a354275ccd60ca80",
    "license": "mit",
    "license_url": "https://huggingface.co/ACE-Step/Ace-Step1.5",
    "license_ok": True,
    "license_note": "MIT pour le code et les poids ; la fiche du modèle autorise l'usage commercial des morceaux générés.",
}

FLASH = {
    "label": "ACE Music v1 Flash",
    "code": "https://github.com/ACE-Music/ACE-Music-V1-Flash",
    "code_commit": "122a39098aa0854cdb6e2b439d959b79a4b018d7",
    "repo": "ACE-Music/ACE-Music-V1-Flash",
    "revision": "24af681c6be59f85cca8213a898de2e0b854ea04",
    "license": "other",
    "license_url": "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE",
    # Usage privé, sans revenu, dans une plateforme de jeu dont la musique n'est pas l'objet principal (§4.3 a) :
    # permis. Obligations : mention « ACE Music » liée à acemusic.ai (§3), aucun entraînement d'un autre modèle sur
    # les sorties (§5.3), pas d'imitation d'un chanteur réel (annexe A).
    "license_ok": True,
    "license_note": "ACE Music v1 Flash Community License : usage privé permis ; mention « ACE Music » obligatoire, "
                    "sorties interdites à l'entraînement d'un autre modèle, pas d'imitation d'un chanteur réel.",
}

MODELS = {"ace15": ACE15, "flash": FLASH}

# --- Cas mesurés ---------------------------------------------------------------------------------------------------

# Sur Pascal, ACE-Step 1.5 calcule en fp16 (pas de bf16) avec l'attention « eager » ; le DiT turbo (2,4 milliards de
# paramètres) pèse 9,6 Go en fp32 : il ne tient pas sur la carte, d'où l'absence de cas fp32. Le banc du 22/12 a donné
# des latents NaN en fp16 sur les chansons : le dernier cas force le bf16 (émulé sur Pascal, plus lent, sans
# dépassement de capacité).
ACE_CASES = [
    {"id": "ace15-turbo", "engine": "ace15", "offload": False, "lm": None},
    {"id": "ace15-turbo-offload", "engine": "ace15", "offload": True, "lm": None},
    {"id": "ace15-turbo-lm06", "engine": "ace15", "offload": True, "lm": "acestep-5Hz-lm-0.6B"},
    {"id": "ace15-turbo-offload-bf16", "engine": "ace15", "offload": True, "lm": None, "dtype": "bfloat16"},
]
# Flash sur Pascal : ni vLLM (capacité 7.5 et plus) ni noyaux Triton ; modèle de langue en Transformers, mode « staged »
# (le modèle de langue s'arrête avant le DiT), sans compilation, décodeur en fp32.
FLASH_CASES = [{"id": "flash-staged", "engine": "flash"}]
GEN_CASES = ACE_CASES + FLASH_CASES

# Cohabitation avec le serveur GPU local (rpg-media, docker/gpu-worker) : la voix est le modèle le plus souvent chargé.
VOICE = {"model": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "revision": "5ecdb67327fd37bb2e042aab12ff7391903235d3",
         "label": "voix (Qwen3-TTS 1.7B VoiceDesign fp32)"}
COHAB_CASE = {"id": "cohab-voix", "engine": "ace15"}
COHAB_DURATION_S = 30.0

# --- Morceaux --------------------------------------------------------------------------------------------------------

# MG-7 : la partie « son » de la fiche de direction artistique n'existe pas encore ; le style vient ici du genre de
# l'univers et de l'ambiance de la scène, comme le ferait la préparation du scénario.
PROMPTS = [
    {"id": "taverne", "seed": 1080, "bpm": 112,
     "caption": "medieval fantasy tavern music, lute, hurdy-gurdy, fiddle, frame drum, cheerful folk dance, "
                "instrumental, steady tempo, loopable background music"},
    {"id": "foret-elfique", "seed": 1081, "bpm": 70,
     "caption": "melancholic elven forest ambience, celtic harp, airy flute, soft strings pad, slow and calm, "
                "instrumental, loopable background music"},
    {"id": "combat", "seed": 1082, "bpm": 140,
     "caption": "epic orchestral fantasy battle music, taiko drums, brass ostinato, staccato strings, intense, "
                "instrumental, loopable background music"},
]

SONG_DURATION_S = 60.0
SONGS = [
    {"id": "chanson-fr", "lang": "fr", "seed": 2080,
     "caption": "medieval tavern drinking song, male folk singer, clear French vocals, lute and fiddle, lively",
     "lyrics": "[Verse 1]\nAu Sanglier d'or on boit jusqu'au matin\nLe vieux Thalgrim chante en frappant du poing\n"
               "[Chorus]\nLevez vos chopes, compagnons de route\nDemain la crypte, ce soir pas de doute\n"
               "[Verse 2]\nYsolde rit et danse près du feu\nLes dés roulent et la bière coule un peu"},
    {"id": "song-en", "lang": "en", "seed": 2081,
     "caption": "medieval tavern drinking song, female folk singer, clear English vocals, lute and fiddle, lively",
     "lyrics": "[Verse 1]\nAt the Golden Boar we drink until the dawn\nOld Thalgrim sings until the night is gone\n"
               "[Chorus]\nRaise your mugs, companions of the road\nTomorrow the crypt, tonight we lift the load\n"
               "[Verse 2]\nYsolde laughs and dances by the fire\nThe dice are rolling and the songs grow higher"},
]


def sung_text(lyrics: str) -> str:
    """Paroles réellement chantées : sans les balises de section ([Verse 1], [Chorus]…)."""
    return " ".join(line.strip() for line in lyrics.splitlines() if line.strip() and not line.strip().startswith("["))
