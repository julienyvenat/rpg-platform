"""Matrice du banc Whisper (CDC Saisie vocale, lot 0) : modèles, corpus de phrases de jeu et vocabulaire d'univers."""

from __future__ import annotations

# SV-4 : une à deux secondes par phrase ; au-delà de 4 s la saisie vocale n'est plus utilisable.
TARGET_S = 2.0
MAX_S = 4.0

MODELS = ["small", "medium", "large-v3-turbo"]

GPU_CASES = [{"id": f"{model}-gpu-{ct}", "model": model, "device": "cuda", "compute_type": ct}
             for model in MODELS for ct in ("int8", "float32")]

# Dernier recours (carte occupée ou absente) : sous-ensemble du corpus pour rester sous 40 min par cas.
CPU_CASES = [{"id": f"{model}-cpu-int8", "model": model, "device": "cpu", "compute_type": "int8"} for model in MODELS]

# Modèles du serveur GPU local de rpg-media (docker/gpu-worker), chargés comme lui en fp32.
OTHERS = {
    "voice": {"model": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "label": "voix (Qwen3-TTS 1.7B Base fp32)"},
    "image": {"model": "stable-diffusion-v1-5/stable-diffusion-v1-5", "label": "images (SD 1.5 fp32)"},
}
# La précision Whisper de chaque cas de cohabitation est la plus rapide mesurée par les cas GPU (int8 par défaut).
COHAB_CASES = [{"id": f"cohab-{other}-{model}", "model": model, "device": "cuda", "other": other}
               for other in OTHERS for model in MODELS]

# Réglages de transcription mesurés sur chaque phrase (le cas CPU n'en garde que deux).
SETTINGS = {
    "base": {"beam_size": 5, "vocab": None},
    "prompt": {"beam_size": 5, "vocab": "initial_prompt"},
    "hotwords": {"beam_size": 5, "vocab": "hotwords"},
    "beam1": {"beam_size": 1, "vocab": None},
}
CPU_SETTINGS = ["base", "hotwords"]

# Variante bruitée : bruit blanc à 15 dB sous la voix (micro de téléphone autour d'une table).
NOISE_SNR_DB = 15.0
NOISE_SEED = 1080

# Voix de synthèse du corpus (Qwen3-TTS VoiceDesign 1.7B fp32, retenu par le banc des PNJ).
CORPUS_VOICES = {
    "fr": [
        {"id": "joueur", "instruct": "Voix d'homme d'une trentaine d'années, ton naturel de conversation, débit normal, "
                                     "comme un joueur qui annonce son action autour d'une table."},
        {"id": "joueuse", "instruct": "Voix de femme d'une vingtaine d'années, ton vif et naturel, débit un peu rapide, "
                                      "comme une joueuse qui parle à son groupe."},
    ],
    "en": [
        {"id": "player-m", "instruct": "Adult male voice, casual conversational tone, normal pace, "
                                      "like a player announcing an action at a game table."},
        {"id": "player-f", "instruct": "Young female voice, lively natural tone, slightly fast pace, "
                                      "like a player talking to her party."},
    ],
}
LANGUAGES = {"fr": "French", "en": "English"}

# Phrases de jeu de 3 à 8 s, sans nombres (chiffres ou lettres selon le modèle) ; `nouns` : noms propres inventés.
PHRASES = [
    {"id": "fr-01", "lang": "fr", "text": "Je lance une boule de feu sur le gobelin à côté de Kaelthar.", "nouns": ["Kaelthar"]},
    {"id": "fr-02", "lang": "fr", "text": "On part vers Brumécueil avant la nuit, Ysolde garde l'arrière.",
     "nouns": ["Brumécueil", "Ysolde"]},
    {"id": "fr-03", "lang": "fr", "text": "Je demande au tavernier s'il connaît la guilde des Vharnes.", "nouns": ["Vharnes"]},
    {"id": "fr-04", "lang": "fr", "text": "Thalgrim, tu peux crocheter la serrure du coffre ?", "nouns": ["Thalgrim"]},
    {"id": "fr-05", "lang": "fr", "text": "Je fais un jet de perception pour fouiller la crypte d'Ostrevald.",
     "nouns": ["Ostrevald"]},
    {"id": "fr-06", "lang": "fr", "text": "J'attaque avec mon épée longue et j'ajoute mon bonus de force.", "nouns": []},
    {"id": "fr-07", "lang": "fr", "text": "Est-ce que la prêtresse Mirwen accepte de nous soigner gratuitement ?",
     "nouns": ["Mirwen"]},
    {"id": "fr-08", "lang": "fr", "text": "On négocie avec les marchands de Kel Doran, mais on ne paie pas plus que le prix du marché.",
     "nouns": ["Kel Doran"]},
    {"id": "fr-09", "lang": "fr", "text": "Je lance un sort de sommeil sur les kobolds près du pont.", "nouns": []},
    {"id": "fr-10", "lang": "fr", "text": "Zéphyrine se cache derrière la colonne et prépare son arc.", "nouns": ["Zéphyrine"]},
    {"id": "fr-11", "lang": "fr", "text": "Je bois une potion de soins et je recule derrière la porte.", "nouns": []},
    {"id": "fr-12", "lang": "fr", "text": "Le seigneur Varkhos ment, j'en suis sûr, je fais un jet de perspicacité.",
     "nouns": ["Varkhos"]},
    {"id": "en-01", "lang": "en", "text": "I cast fireball at the goblins next to Kaelthar.", "nouns": ["Kaelthar"]},
    {"id": "en-02", "lang": "en", "text": "We ride to Brumecueil before nightfall, Ysolde guards the rear.",
     "nouns": ["Brumecueil", "Ysolde"]},
    {"id": "en-03", "lang": "en", "text": "Thalgrim, can you pick the lock on that chest?", "nouns": ["Thalgrim"]},
    {"id": "en-04", "lang": "en", "text": "I roll perception to search the crypt of Ostrevald.", "nouns": ["Ostrevald"]},
    {"id": "en-05", "lang": "en", "text": "I attack with my longsword and add my strength bonus.", "nouns": []},
    {"id": "en-06", "lang": "en", "text": "Does the priestess Mirwen agree to heal us for free?", "nouns": ["Mirwen"]},
    {"id": "en-07", "lang": "en", "text": "Zephyrine hides behind the pillar and readies her bow.", "nouns": ["Zephyrine"]},
    {"id": "en-08", "lang": "en", "text": "Lord Varkhos is lying, I roll insight.", "nouns": ["Varkhos"]},
]

# Vocabulaire de l'univers (SV-8) : les noms des phrases, mêlés à d'autres noms du même univers comme dans un vrai codex.
VOCABULARY = {
    "fr": ["Kaelthar", "Brumécueil", "Ysolde", "Vharnes", "Thalgrim", "Ostrevald", "Mirwen", "Kel Doran", "Zéphyrine",
           "Varkhos", "Aldrec", "Morneval", "Sylvanor", "Grisebrande", "Elthariel", "Durnhelm"],
    "en": ["Kaelthar", "Brumecueil", "Ysolde", "Vharnes", "Thalgrim", "Ostrevald", "Mirwen", "Kel Doran", "Zephyrine",
           "Varkhos", "Aldrec", "Morneval", "Sylvanor", "Greybrand", "Elthariel", "Durnhelm"],
}
VOCAB_PROMPT = {"fr": "Partie de jeu de rôle. Noms propres : ", "en": "Role-playing game session. Proper names: "}

# Enregistrements réels facultatifs : bench/gpu/enregistrements/<id de phrase>.<wav|m4a|mp3|ogg|flac>.
RECORDING_EXTENSIONS = (".wav", ".m4a", ".mp3", ".ogg", ".flac")


def vocab_kwargs(lang: str, vocab: str | None) -> dict:
    """Arguments faster-whisper qui portent le vocabulaire de l'univers."""
    names = VOCABULARY[lang]
    if vocab == "initial_prompt":
        return {"initial_prompt": VOCAB_PROMPT[lang] + ", ".join(names) + "."}
    if vocab == "hotwords":
        return {"hotwords": " ".join(names)}
    return {}
