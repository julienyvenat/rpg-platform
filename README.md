# rpg-platform

[![tests](https://github.com/julienyvenat/rpg-platform/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-platform/actions/workflows/tests.yml) [![verifications](https://github.com/julienyvenat/rpg-platform/actions/workflows/verifications.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-platform/actions/workflows/verifications.yml)

Dossier racine de la plateforme de JDR issue du découpage d'AIGM. Chaque service est un dépôt git indépendant, rangé ici :

| Dossier | Rôle |
|---|---|
| `rpg-rules/` | Référentiel des règles (SRD 5.2.1 FR/EN) : web UI, API, MCP |
| `rpg-media/` | Génération et stockage d'images et de voix |
| `rpg-characters/` | Fiches de personnage validées contre les règles |
| `rpg-codex/` | Univers, lieux, PNJ, factions, scénarios |
| `rpg-gm-agents/` | MJ IA : arbitre, narrateur, directeur de scène |
| `rpg-hub/` | Comptes, campagnes, sessions, front principal |
| `rpg-table/` | Jeu en temps réel : WebSocket, battlemap, dés, tours |

Ce dépôt ne versionne que ce qui assemble les services : compose global, `.env.example`, procédures de déploiement et de sauvegarde.

**Déployer** : [docs/deploiement/](docs/deploiement/README.md), source unique (local → préprod → checklist → production). Toute tâche qui change un service, un secret ou une migration la met à jour ; `python3 scripts/check-deploiement-doc.py` le vérifie et la mise en production refuse de partir sinon.

## Créer un service

```sh
scripts/new-service.sh rpg-media          # squelette + factory IA + dépôt git + venv + tests
scripts/new-service.sh rpg-media --no-venv
scripts/new-service.sh --sync-rules       # recrée liens et modèle de tâche dans tous les rpg-* (ou ceux nommés)
```

`factory/` est la source unique de la software factory. Dans chaque service, `CLAUDE.md` et `AGENTS.md` sont des liens symboliques relatifs vers `factory/SHARED_RULES.md`, et `.claudeignore` / `.aideignore` vers `factory/ai-ignore` : modifier `factory/` change les règles de tous les projets immédiatement. Seul `.ai/task_template.md` est copié (il porte le nom du projet) ; `--sync-rules` le régénère et recrée les liens. Chaque dépôt ignore sa config IA (`.ai/`, `CLAUDE.md`, `AGENTS.md`).

Roadmap et tâches : vault Obsidian, `knowledge/memory/objectives/AIGM/00 - Roadmap refactor AIGM.md`.

Contrat commun : [Conventions inter-services v1](docs/conventions-inter-services.md)
(tâche 01, proposition soumise à revue indépendante).

Identité : [Contrat JWT, autorisations et SSO](docs/identity-v1.md),
avec émetteur de développement `scripts/dev-identity.py` et vérificateur
de référence à copier dans les services. Tests : `python -m pytest tests/`.

Recette de la préparation du scénario (« Le Phare des Brumes », sept services réels en local) :
`scripts/recette-preparation.sh`, voir [docs/recette-preparation.md](docs/recette-preparation.md).
Le même script joue aussi la recette « Claude comme MJ IA » sur la partie de démo (trois Claude simulés, relève) ; la
recette manuelle avec un vrai Claude suit [docs/recette-claude-mj.md](docs/recette-claude-mj.md).
Il joue enfin la recette de la mémoire de campagne : deux séances du Phare des Brumes avec le MJ IA, voir
[docs/recette-memoire.md](docs/recette-memoire.md).
Il joue aussi la recette de la page santé : panne simulée de gm-agents en partie, alerte Pushover, diagnostic depuis la
page admin et rétention 14/60 jours, voir [docs/recette-sante.md](docs/recette-sante.md).
Et la recette des garde-fous de table : limites, avertissement anonyme, carte X, PNJ mort refusé, corriger et annuler
un tour de combat, voir [docs/recette-garde-fous.md](docs/recette-garde-fous.md).
Et la recette des messages d'erreur guidés : fournisseur muet, image en échec, joueur et hôte déconnectés, signalement
dans la page santé, voir [docs/recette-messages-guides.md](docs/recette-messages-guides.md).
Et la recette des effets visuels de combat : combat complet au MJ IA, ennemi caché, jets cachés, codex arrêté, télé,
téléphone et appareil lent, voir [docs/recette-effets-visuels.md](docs/recette-effets-visuels.md).
Et la recette des murs, portes, vision et éclairage : donjon importé, couloir sombre, portes secrète et verrouillée,
ennemi en silhouette, contrôle des fuites et carte de référence, voir [docs/recette-murs-vision.md](docs/recette-murs-vision.md).
Et la recette du butin et du commerce : combat puis butin préparé, partage avec un dé en cas de conflit, poids,
identification d'un objet inconnu, achat marchandé et vente chez un marchand, voir
[docs/recette-butin-commerce.md](docs/recette-butin-commerce.md).
Et la recette du pupitre d'ambiance : vraie bibliothèque libre jouée par la télé et le téléphone d'une joueuse à
distance, fondus, musique qui baisse sous la voix, combat, curseurs, taverne verrouillée au pupitre du MJ, voir
[docs/recette-pupitre-ambiance.md](docs/recette-pupitre-ambiance.md).
Et la recette de l'XP et de la montée de niveau : XP d'un combat partagée absents compris, absents exclus par l'hôte,
montée au niveau 4 avec refus, reprise et annulation, campagne en jalons, voir
[docs/recette-xp-montee-de-niveau.md](docs/recette-xp-montee-de-niveau.md).
Et la recette de la hauteur et de l'altitude : toit et palissade dessinés dans le Studio, archer qui voit par-dessus,
créature volante et sphère, chute calculée par le moteur, altitude d'un ennemi caché jamais envoyée, voir
[docs/recette-hauteur-altitude.md](docs/recette-hauteur-altitude.md).
Et la recette du chat vocal : quatre vrais navigateurs (MJ, deux joueurs à distance, télé du salon), délai sous 300 ms,
réglages, échanges privés entendus du seul destinataire, musique qui baisse, repli à l'écrit, MJ IA et rien
d'enregistré, voir [docs/recette-chat-vocal.md](docs/recette-chat-vocal.md).
Et la recette de la saisie vocale : un vrai navigateur dicte au MJ IA, phrase revenue en moins de 2 s avec le nom
propre que le joueur connaît, vérifiée puis envoyée comme un texte tapé, transcription avant les images, carte saturée
avec avertissement avant le secours extérieur, aucun audio gardé, voir
[docs/recette-saisie-vocale.md](docs/recette-saisie-vocale.md).
