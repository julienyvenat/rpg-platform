"""Banc VibeVoice-ASR (CDC Saisie vocale v1.1, SV-6 et SV-12) : transcription de séance après coup, voix séparées.

Un enregistrement « salon » à voix connues (quatre voix de synthèse autour d'un seul micro, vérité terrain par
réplique) est transcrit par VibeVoice-ASR 7B en 4 bits (NF4), et par Whisper large-v3-turbo int8 (retenu au banc du
26/12) pour comparer le texte.
"""

from __future__ import annotations

# Modèle et révision figés : la version officielle au format transformers (MIT).
VIBEVOICE = {"repo": "microsoft/VibeVoice-ASR-HF", "revision": "f22241c2062b3b25272bf117397e03d73381037a",
             "label": "VibeVoice-ASR 7B, NF4 (bitsandbytes), calcul fp16"}
# Les encodeurs audio et le projecteur restent en fp16 : seuls le modèle de langue et sa tête passent en 4 bits.
NF4_SKIP = ["model.acoustic_tokenizer_encoder", "model.semantic_tokenizer_encoder", "model.multi_modal_projector"]
VIBE_RATE = 24000
WHISPER_RATE = 16000
WHISPER_MODEL = "large-v3-turbo"

# Le serveur reçoit la séance micro par micro, une minute par morceau (rpg-media docs/session-transcription.md).
CHUNK_S = 60.0
# Une séance d'une heure : le dialogue du salon répété jusqu'à la dépasser.
HOUR_S = 3600.0
CASES = [
    {"id": "whisper-60s", "engine": "whisper", "audio": "heure", "chunk_s": CHUNK_S,
     "label": "Whisper large-v3-turbo int8, morceaux d'une minute (en service)"},
    {"id": "nf4-long", "engine": "vibevoice", "audio": "dialogue", "chunk_s": None,
     "label": "VibeVoice NF4, dialogue entier d'un bloc"},
    {"id": "nf4-60s", "engine": "vibevoice", "audio": "heure", "chunk_s": CHUNK_S,
     "label": "VibeVoice NF4, morceaux d'une minute, une heure"},
]
# Sortie bornée : une minute de parole tient en ~600 jetons JSON ; le dialogue entier en ~6000.
MAX_NEW_TOKENS = {"long": 16384, "chunk": 2048}
# Au-delà de cinq fois la durée de l'audio, un appel est coupé (la nuit n'y suffirait de toute façon pas).
MAX_RTF_PER_CALL = 5.0
# Après cinq morceaux, un cas parti pour plus de deux fois le seuil s'arrête (délai du banc : 12 h en tout).
STOP_RTF = 2 * 2.0
# Blocs des encodeurs audio : 10 s à 24 kHz, multiple du pas de 3200 échantillons.
ENCODER_CHUNK = 240000

# Critères (choix proposé) : la nuit suffit pour une séance de 4 h sur le micro du salon (8 h de calcul) ;
# texte pas plus mauvais que Whisper de plus de 5 points ; 85 % du temps de parole attribué à la bonne voix.
MAX_RTF = 2.0
MAX_WER_GAP = 0.05
MIN_SPEAKER_ACC = 0.85
# Sous Windows (WDDM), une carte pleine déborde en mémoire partagée au lieu d'échouer (banc musique du 22/12).
OVERFLOW_MARGIN_MIB = 256
CAP_MARGIN_MIB = 512

SALON_SEED = 1080
# Pauses entre deux répliques ; une même personne qui enchaîne marque une pause plus courte.
GAP_S = (0.25, 1.0)
SAME_SPEAKER_GAP_S = 0.4
# Effet de salle : bruit blanc sous la voix et réverbération courte, gain selon la distance au micro de la télé.
NOISE_SNR_DB = 20.0
REVERB_S = 0.3
REVERB_WET = 0.25

# Voix de synthèse (Qwen3-TTS VoiceDesign 1.7B fp32, comme le corpus du banc Whisper), toutes autour d'un micro.
VOICES = {
    "mj": {"instruct": "Voix d'homme d'une quarantaine d'années, grave et posée, débit calme, comme un meneur de jeu "
                       "qui décrit une scène à ses joueurs.", "gain_db": 0.0},
    "lea": {"instruct": "Voix de femme d'une vingtaine d'années, aiguë, vive et enjouée, débit rapide.", "gain_db": -3.0},
    "hugo": {"instruct": "Voix de jeune homme d'environ dix-huit ans, claire et enthousiaste, débit un peu haché.",
             "gain_db": -6.0},
    "claire": {"instruct": "Voix de femme d'une cinquantaine d'années, douce et un peu voilée, débit lent et réfléchi.",
               "gain_db": -2.0},
}

VOCABULARY = ["Kaelthar", "Brumécueil", "Ysolde", "Vharnes", "Thalgrim", "Ostrevald", "Mirwen", "Kel Doran",
              "Zéphyrine", "Varkhos", "Aldrec", "Morneval", "Sylvanor", "Grisebrande", "Elthariel", "Durnhelm"]
# Même invite que le serveur pour Whisper ; VibeVoice la reçoit comme « informations en plus ».
VOCAB_PROMPT = "Partie de jeu de rôle. Noms propres : "

# Une soirée autour de la télé, sans nombres (chiffres ou lettres selon le modèle) ni paroles superposées.
DIALOGUE = [
    ("mj", "Bon, on reprend là où on s'était arrêtés. Vous arrivez enfin aux portes de Brumécueil, la nuit tombe."),
    ("lea", "Ysolde descend de cheval et regarde les gardes. Ils ont l'air nerveux ?"),
    ("mj", "Très nerveux. Ils tiennent leurs lances serrées et l'un d'eux vous demande ce que vous venez faire ici."),
    ("hugo", "Je réponds que Thalgrim vient vendre des armes au marché, et je fais mon plus beau sourire."),
    ("claire", "Attends, attends. On avait dit qu'on restait discrets, non ?"),
    ("hugo", "Mais c'est discret, un forgeron qui vend des épées, c'est normal."),
    ("mj", "Le garde vous dévisage, puis il crache par terre et vous laisse passer sans un mot."),
    ("lea", "Je ne le sens pas du tout. Ysolde garde la main sur la poignée de son épée."),
    ("claire", "Mirwen murmure une prière en passant sous la herse. Est-ce que je sens quelque chose de magique ?"),
    ("mj", "Fais-moi un jet d'arcanes, s'il te plaît."),
    ("claire", "C'est plutôt bien, j'ai ajouté mon bonus de sagesse."),
    ("mj", "Tu sens une présence froide, très ancienne, qui vient du côté de la crypte d'Ostrevald."),
    ("hugo", "Ostrevald, c'est pas là qu'on a perdu Aldrec la dernière fois ?"),
    ("lea", "Si, et je n'ai aucune envie d'y retourner."),
    ("mj", "Pour l'instant, la rue principale est presque vide. Une taverne est encore éclairée au bout de la place."),
    ("claire", "On va à la taverne. Il nous faut des nouvelles avant de faire quoi que ce soit."),
    ("hugo", "Et une bière. Thalgrim a soif."),
    ("mj", "La taverne s'appelle Le Sanglier de Morneval. À l'intérieur, une dizaine de clients se taisent en vous voyant entrer."),
    ("lea", "Ysolde s'avance vers le comptoir et commande quatre chopes."),
    ("mj", "Le tavernier est un vieil homme maigre, avec une cicatrice sur la joue. Il vous sert sans poser de questions."),
    ("claire", "Je lui demande s'il a entendu parler de la guilde des Vharnes."),
    ("mj", "Il pâlit d'un coup. Il regarde autour de lui et vous fait signe de baisser la voix."),
    ("mj", "Ici, on ne prononce pas ce nom. Les Vharnes ont des oreilles partout, même dans les murs."),
    ("hugo", "Je pose une pièce d'or sur le comptoir. Ça devrait l'aider à parler."),
    ("mj", "Il prend la pièce très vite et se penche vers vous. Il dit que le seigneur Varkhos les protège."),
    ("lea", "Varkhos ? Le seigneur qui nous a engagés ? Je le savais, il nous mentait depuis le début."),
    ("claire", "Doucement, Léa, on n'en est pas sûrs. Je fais un jet de perspicacité sur le tavernier."),
    ("mj", "Il a peur, ça se voit, mais il ne ment pas. Il croit vraiment ce qu'il raconte."),
    ("hugo", "Bon, alors on fait quoi ? On va voir Varkhos et on lui demande des comptes ?"),
    ("lea", "Non, s'il protège les Vharnes, il nous fera arrêter avant qu'on ouvre la bouche."),
    ("claire", "Il nous faut des preuves. Une lettre, un sceau, quelque chose qu'on puisse montrer au conseil."),
    ("mj", "À ce moment-là, la porte de la taverne s'ouvre et une jeune femme encapuchonnée entre."),
    ("mj", "Elle s'assoit dans un coin sombre et vous fixe sans rien commander."),
    ("lea", "Je la regarde aussi. Est-ce que je la reconnais ?"),
    ("mj", "Fais un jet d'intelligence."),
    ("lea", "Ah, c'est raté, vraiment raté."),
    ("mj", "Tu ne la reconnais pas, mais tu remarques une broche en forme de corbeau sur sa cape."),
    ("claire", "Un corbeau, c'est le symbole de Grisebrande, la cité des voleurs. Mirwen en a entendu parler au temple."),
    ("hugo", "Je vais lui parler. Thalgrim prend sa chope et va s'asseoir à sa table."),
    ("lea", "Hugo, tu fais toujours ça, tu fonces sans réfléchir."),
    ("hugo", "Et ça marche à chaque fois, non ?"),
    ("claire", "Ça a marché une fois, et on a failli mourir."),
    ("mj", "L'inconnue ne bouge pas. Elle dit simplement : vous cherchez les Vharnes, je peux vous y conduire."),
    ("hugo", "Je lui demande son nom et pourquoi elle nous aiderait."),
    ("mj", "Elle dit qu'elle s'appelle Zéphyrine, et que les Vharnes ont tué son frère il y a un an."),
    ("lea", "Je ne lui fais pas confiance. Ysolde reste debout, prête à dégainer."),
    ("claire", "Mirwen lance un sort de détection des pensées. Juste pour vérifier ses intentions."),
    ("mj", "D'accord. Elle a droit à un jet de sauvegarde de sagesse. Elle le rate."),
    ("mj", "Tu entends ses pensées : elle a peur, elle est en colère, et elle pense sincèrement à son frère."),
    ("claire", "Elle dit la vérité. On peut la suivre, mais restons prudents."),
    ("hugo", "Parfait. On part quand ?"),
    ("mj", "Zéphyrine dit que le repaire est sous le vieux pont de Kel Doran, et qu'il faut y aller cette nuit."),
    ("lea", "Cette nuit ? On n'a même pas dormi. Mes sorts ne sont pas revenus."),
    ("claire", "On peut prendre une heure pour se reposer dans une chambre à l'étage."),
    ("mj", "Le tavernier vous loue une chambre. Pendant votre repos, rien ne se passe."),
    ("hugo", "Thalgrim aiguise sa hache en ronchonnant, comme d'habitude."),
    ("mj", "Une heure plus tard, vous suivez Zéphyrine dans les ruelles. Le brouillard monte du fleuve."),
    ("lea", "Ysolde marche à l'arrière et surveille qu'on n'est pas suivis."),
    ("mj", "Fais-moi un jet de perception, Léa."),
    ("lea", "Oh, celui-là est très bon."),
    ("mj", "Tu aperçois deux silhouettes sur les toits, qui vous suivent depuis la taverne."),
    ("lea", "Je préviens les autres à voix basse. On est suivis, deux sur les toits, à droite."),
    ("hugo", "On les attaque ? Je peux lancer ma hache sur le premier."),
    ("claire", "Non, on fait semblant de rien et on les attire sous le pont. Là-bas, ils devront descendre."),
    ("mj", "Bonne idée. Vous arrivez au pont de Kel Doran. L'eau est noire et le brouillard très épais."),
    ("mj", "Zéphyrine s'arrête devant une grille rouillée, à moitié cachée par les roseaux."),
    ("hugo", "Thalgrim, tu peux crocheter la serrure ? Ah non, c'est moi Thalgrim. Je crochète la serrure."),
    ("lea", "Tu n'as pas d'outils de voleur, Hugo."),
    ("hugo", "Bon, alors je l'arrache. Thalgrim est très fort."),
    ("mj", "Jet de force. Tu tires sur la grille de toutes tes forces, et elle cède dans un grincement terrible."),
    ("claire", "Bravo pour la discrétion."),
    ("mj", "Derrière vous, les deux silhouettes sautent des toits. Ce sont des assassins, et ils ont sorti leurs dagues."),
    ("mj", "Tout le monde lance l'initiative, s'il vous plaît."),
]


def line_id(index: int) -> str:
    return f"l{index + 1:03d}"


def lines() -> list[dict]:
    return [{"id": line_id(i), "speaker": speaker, "text": text} for i, (speaker, text) in enumerate(DIALOGUE)]


def vocab_prompt() -> str:
    return VOCAB_PROMPT + ", ".join(VOCABULARY) + "."
