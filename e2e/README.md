# Partie complète sur la pile de test

Ce scénario reprend celui de Claude et cible exclusivement la pile isolée
`rpgplat-test`, domaines `*.jdr.test`, TLS loopback18443. Les mots de passe
jetables, la CA, les configurations et résultats restent dans le dossier
`rpg-platform-test` voisin (ou `RPG_E2E_ROOT`, dont le nom est vérifié).
Le worker d’indexation du codex de test est exécuté pour traiter les écritures normales.
Aucune commande ne déploie en production et aucun grant n'est réécrit pendant
la partie. `--all-campaigns` doit être provisionné selon le runbook.

Prérequis : pile test saine sur les HEAD locaux relus, comptes e2e déjà créés,
clients UI et machine enregistrés, secrets privés en place, modèle LLM de test
configuré et tarif/plafonds explicites. Python : httpx, websockets ; UI :
Playwright et Chromium. Utiliser le modèle test existant n'adopte pas ce modèle
en production. La configuration de test actuelle borne la session à0,30EUR.

Depuis rpg-platform :

```bash
python3 e2e/run.py
npm ci --prefix e2e
node e2e/ui.mjs
```

Le scénario crée un univers, une campagne, un personnage validé, une session
hub et une table ; le MJ place les vrais pions PJ/PNJ (nom PNJ seulementEN pour
vérifier le repliFR). Dix tours sont joués par le MJIA avec WebSocket, dés et
combat démarré par le moteur. Sont aussi vérifiés : nouvelle campagne sans
réallocation manuelle, archive/restauration, médias fixtures, récupération
privée des échecs média tardifs, journal et export, logs de chaque service,
lectures du codex, appels fiche complète/métadonnées d'autorité et latences.

Un JWT machine n'embarque que les campagnes existantes à son émission. Une
création ou liaison idempotente peut donc attendre le renouvellement normal
(maximum310secondes), avec le même operation_id. Aucun redémarrage ni ajout
explicite de campagne ne masque ce délai.

Les résultats distinguent les échecs techniques des blocages produit : image
ou voix réelle refusée par la politique « gratuit seulement » reste un blocage
visible, jamais un PASS. Les fixtures prouvent uniquement la chaîne technique.
Les résultats sont écrits hors dépôt ; `progress.json` conserve les contrôles
réalisés même si une erreur interrompt le scénario.

Codes de sortie :0 tous contrôles PASS ;1 échec technique ;2 contrôles techniques réussis mais exigences produit bloquées (médias réels). La revue globale ne doit jamais transformer2 en PASS.
