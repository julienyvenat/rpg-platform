# Vue de diffusion MJ et écran de projection

Demande : partager une image à tous les joueurs pendant la narration, diffuser
musique et éventuellement voix, montrer des fiches PNJ selon le choix du MJ.
Pupitre commun aux sessions MJ humain et IA. Première version : fichiers
importés et catalogue existant ; sons enregistrés, pas de micro direct ni de
nouvelle génération payante. Préférences demandées sans réponse ; hypothèse annoncée : fichiers importés et voix enregistrées.

Écran dédié `/sessions/{id}/screen`, lien dans la table, plein écran et image
sans commandes MJ ni carte de combat. Le même flux public est visible dans la
table de chaque joueur. Consentement audio explicite par appareil, volumes
musique/voix locaux, lecture/pause/arrêt et reprise tardive synchronisés.

État durable dans Activity et receipts AgentControl, sans nouveau schéma.
Les états de présentation sont privés au MJ dans les replays ordinaires ;
le lecteur passe exclusivement par une projection publique réautorisée,
y compris quand un cookie MJ est employé. Les URL des médias restent des
routes protégées de Table, jamais des URL upstream ni des jetons.

Images/audio retirés dès perte d’accès, erreur réseau ou autorité trop ancienne.
Les fichiers sont téléchargés seulement sur changement d’asset. Les voix ont un
play_id distinct, donc un changement d’image ne rejoue pas la voix.
Les cartes PNJ incluent seulement nom et champs explicitement cochés, sans
statblock ni données secrètes, et sont retirées si la fiche Codex change.

Imports privés 8MiB maximum, images décodées/réencodées (16Mpixels), MP3/WAV
validés (30min), quota100imports et256MiB/campagne, admission2 simultanés.
L’univers est une assertion du service Table qui le dérive du Hub, jamais
un paramètre transmis par le navigateur. Media exige service/table et un
propriétaire humain MJ courant dans la campagne. Le nouveau grant media:generate
est restreint à ces routes présentation : génération/visibilité génériques
REST et écritures MCP refusées à ce service. Aucun faux Job créé pour l’import.

La première activation du son relit l’état serveur et ignore les voix antérieures
à ce consentement. Un nouvel arrivant rejoint la position musicale courante,
mais ne rejoue pas les voix passées. Les lecteurs DOM sont arrêtés même après
leur retrait de l’interface. Une révocation ou une erreur annule les activations
audio en attente et impose une nouvelle activation volontaire.

Les cartes publiques ne contiennent ni référence interne ni révision Codex :
ces informations servent uniquement à la validation serveur. Le pupitre attend
la présence effective dans la table avant de charger les commandes.

## Utilisation

Depuis une session ouverte et rejointe dans Table, le MJ utilise **Diffusion aux
joueurs**. Importer un fichier le conserve privé ; **Diffuser l’image**,
**Lancer la musique**, **Diffuser la voix** ou **Présenter le PNJ** le montre aux
joueurs. Le PNJ possède un aperçu des seuls champs cochés avant publication.
**Ouvrir l’écran de projection** puis **Plein écran** offre la vue de diffusion.
Chaque appareil choisit **Activer les sons sur cet appareil** ; la diffusion
vocale exige aussi l’option voix activée dans le lobby.

Ce pupitre fonctionne dans les sessions avec MJ humain ou IA : son contrôle
reste confié au MJ humain de la campagne. Il ne sélectionne pas automatiquement
d’images ou de musiques pour l’IA. La génération IA demeure textuelle, avec le
modèle gratuit configuré côté serveur. Le microphone en direct et la génération
de nouvelles images/voix ne font pas partie de cette livraison.

## Validation

- Table : sélection finale de36tests PASS (90,94s), incluant fonctionnement,
  sécurité, contrat des sources, intégration réelle Hub/Table/Media et navigateur.
- Après retrait final des identifiants internes PNJ :15tests PASS (23,59s).
- Navigateur Chromium indépendant :1PASS (70,97s), MJ1440px, joueur390px,
  projection et arrivée tardive. Image commune, PNJ sans secrets, aucun audio
  téléchargé avant consentement, voix ancienne ignorée/nouvelle jouée une fois,
  changement d’image sans rejeu, musique pause/reprise, arrêt et révocation validés.
  Ce test emploie les vrais Hub/Table/Codex et simule Media ; l’import privé,
  révélation et retrait sont également éprouvés par le test HTTP réel séparé.
- Media : suite initiale357PASS/1FAIL ; le seul échec était l’ancien test qui
  autorisait Table à modifier la visibilité générique. Contrat adapté à la route
  dédiée ; replay16PASS (16,07s), incluant14sondes indépendantes d’import.
- Relectures indépendantes fonctionnelles et sécurité : PASS après corrections,
  dont consentement frais, arrêt du lecteur détaché, montage précoce du pupitre,
  vérification des droits après les derniers appels asynchrones et métadonnées PNJ.
- Frontend construit, Python compilé et diff vérifié. Aucun appel fournisseur.

## Livraison bêta du 2026-10-23

Sources : Media`9c1b713`, Table`c691c6a` (implémentation`8e5a626`).
Seuls Media et Table recréés sur le projet production`rpgplat` avec
`.env.production`, sans migration, sauvegarde ni push, conformément à la demande.
Déploiement Media d’abord, puis grant Table borné aux imports/révélations de
présentation, puis Table. Secret du service, allocations et autres grants préservés.

Les huit conteneurs sont sains, les sept endpoints HTTPS répondent200. Les16
fichiers runtime et les deux bundles publics correspondent aux sources finales.
L’écran anonyme redirige vers la connexion avec retour préservé ; projection
et import anonymes répondent401. Clé de signature conservée, comptes/campagnes/
adhésions inchangés. Schémas Hub0003, Codex7 et Table6 vérifiés en lecture seule.
Modèles tous`:free`, tarifs0, garde gratuit seul active, génération de médias
et portraits désactivée.

Le smoke conserve exactement deux échecs historiques : conteneurs ponctuels
`rpg-hub-init` et `rpg-codex-migrate` absents. Tous les contrôles actifs passent ;
ces exceptions restent suivies par plateforme10, sans recréer ni relancer une
migration pour satisfaire un contrôle historique.

Preuves opérateur locales :`.local/releases/presentation-20261023/` : snapshots
avant/après, empreintes runtime, métadonnées de grants, schémas, profil gratuit,
logs de build/déploiement/smoke et revue finale indépendante. Aucun secret dans
ces rapports. Les tests authentifiés complets ont tourné sur une pile isolée,
sans créer de média ni de personnage dans le compte de production de Julien.

Les anciennes images sont conservées avec le tag`before-presentation-20261023`.
Attention au retour arrière : un ancien Media ne connaît pas le nouveau type
persisté`music`. Après import de musique, conserver le nouveau Media ou préparer
une version compatible ; restaurer aveuglément les deux anciennes images ne
constitue pas une procédure de retour arrière valide.

Suivi : Table16 et Media12 ; rapport de clôture et vault synchronisés après revue
de livraison indépendante. Observation de méthode0009 consignée pour la prochaine
revue des skills, sans modifier les skills installés.

Revue finale de livraison indépendante : **PASS_WITH_DOCUMENTED_SMOKE_EXCEPTIONS**,
18/18 contrôles ; smoke brut71PASS/2FAIL historiques conservé sans requalification.
