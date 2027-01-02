# Démo de recette

CDC « Parcours jusqu'à la première séance et démo de recette » (v1.0), lots 0, 1 et 7. La démo « Le Phare des Brumes » est la
recette de référence de chaque nouvelle version en préprod (PRS-11) : environ 30 minutes, quatre personnages prêts, MJ
IA, une fonctionnalité livrée par passage.

| Quoi | Où |
|---|---|
| Univers, scénario, passages (fonctionnalité, CDC d'origine, activé ou non), personnages prêts | rpg-codex, `rpg_codex/demo/phare-des-brumes.json`, servi par `GET /api/v1/demo` ; voir `docs/demo.md` du codex |
| Création d'un personnage prêt depuis son profil | rpg-characters, `POST /api/v1/characters/pregen` |
| Liste de contrôle | ici, `recette/demo/liste-de-controle.json` |
| Mise en place en préprod | `preprod seed` (univers des deux parties de démo, mis à jour à chaque `seed`), `preprod verify` (couverture de la liste) |

## Liste de contrôle

Une étape par comportement attendu, lisible par un humain et vérifiable par l'agent de recette (PRS-13) :

```json
{"id": "porte-jet-cache", "passage": "porte", "service": "table",
 "expected": {"fr": "Ouvrir la porte déclenche un jet du joueur contre une difficulté cachée…", "en": "…"}}
```

- `passage` : identifiant d'un passage du paquet de démo du codex ; l'étape ne compte que si ce passage est activé.
- `service` : où se voit le résultat (`hub`, `codex`, `characters`, `table`, `gm-agents`, `rules`, `media`).
- `expected` : ce qui doit se passer, en français et en anglais. On vérifie le résultat, pas le texte exact de l'IA.

Le CDC d'origine d'une étape est celui de son passage (`passages[].cdc` du paquet de démo) : il n'est pas recopié ici.
`preprod verify` échoue si un passage activé de la démo n'a aucune étape, si une étape vise un passage inconnu, ou si le
codex déployé ne sert pas la démo.

## Joueurs simulés (lot 1, PRS-15 à PRS-18)

`scripts/recette-demo.py` joue la démo sur les vrais services avec des joueurs simulés et le faux fournisseur réactif
(aucune clé, coût nul), et vérifie chaque étape des passages activés. Deux parties, comme celles de `preprod seed` :

- **MJ IA** (`preprod-hote`) : scène préparée du quai, ambiance, narration, garde-fous de table, fin de séance,
  mémoire de campagne, entrées automatiques du carnet et carnet de groupe lu par le MJ IA, journal de campagne en PDF
  (versions joueurs et MJ) et journal souvenir en fin de campagne ;
- **MJ humain** (`preprod-mj`, ici un MJ simulé) : réplique de Corentin avec sa voix, indice, taverne verrouillée au
  pupitre d'ambiance, tables aléatoires, brouillard, jet caché,
  combat (initiative, attaque, zone, mesure des distances, portée et « Demander au MJ », état), butin, murs et lumière, carnet du joueur (note dictée, lettre remise par le MJ, carnet privé), fiche et carnet en PDF. Les commandes de règles sont celles d'un MJ humain : le faux
  fournisseur ne fait aucune mécanique.

La mise en place est automatique : préparation du scénario, portrait et voix de Corentin confirmés (réplique fétiche
enregistrée), naufrageurs du codex, carte et pions. Le script est tolérant : une étape échouée est notée avec ce qui a
été constaté et une capture de l'écran du joueur (390 px), puis la démo continue. Les dés des joueurs simulés viennent
d'une **graine** (`--graine`, 1 par défaut) : la même version et la même graine donnent le même déroulé, résumé par son
empreinte dans le rapport. Les dés que la table tire elle-même (jet caché, initiative) ne changent aucun verdict.

| Où | Commande | Résultats |
|---|---|---|
| Préprod (agent de recette) | `scripts/platform.sh -p rpgplat-preprod recette-demo [--graine N]` | `.local/recettes-demo/<exécution>/` : `rapport.md`, `resultat.json`, `captures/<étape>.png` |
| Préprod avec Claude API (sur demande, recette hebdomadaire en Sonnet) | `… \| scripts/platform.sh -p rpgplat-preprod recette-demo --claude <haiku\|sonnet> <plafond>`, clé sur l'entrée standard | idem, avec le coût réel ; dépense ajoutée à `.local/recettes-claude/historique.jsonl` |
| Capture d'une étape échouée | `scripts/platform.sh -p rpgplat-preprod recette-demo-capture <exécution> <étape>` | PNG sur la sortie standard |
| Pile locale (développement) | `scripts/recette-demo.py local --out <dossier>` (pile de [`recette/`](recette-preparation.md)) | même forme ; captures si Playwright est installé |

En préprod, gm-agents est recréé au faux fournisseur (`deploy/preprod/recette-demo.yaml`) le temps de la démo, puis
sans cette surcharge, même en cas d'échec. La capture tourne dans un conteneur construit sur la préprod
([`recette/demo/capture.Dockerfile`](../recette/demo/capture.Dockerfile) : image Playwright épinglée par empreinte, plus le
paquet Python `playwright` de la même version, absent de cette image), sur le seul réseau Traefik de la préprod ; le joueur s'y connecte avec son compte de test, comme dans un navigateur.

Le rapport met les étapes échouées **en tête**, avec leur capture, ou « capture : non disponible (<raison>) » avec
la dernière ligne d'erreur de docker ou du navigateur ; code 1 s'il y en a, 0 sinon, 2 si le lancement est
refusé. Il ne contient ni secret MJ de la démo ni lien d'invitation. `--casser <étape>` fait échouer une étape
volontairement, pour vérifier le rapport. Durée mesurée sur la pile locale : environ 3 minutes pour les 27 étapes (mesure faite avant l’étape `taverne-pupitre`, la 28e).

**Garde-fous de table** (passage `garde-fous`, YVE-188). Dans la partie au MJ IA, joueur1 pose une ligne sur le
thème déclaré par le scénario (« Enfermement et étouffement »). Elle vaut pour la campagne de la partie seulement,
jamais pour le profil du compte de test. L'hôte reçoit l'avertissement anonyme du salon. joueur1 corrige un récit,
puis l'hôte annule le dernier tour. La carte X n'a pas d'étape ici : c'est une commande WebSocket seulement (pas
de route REST, par anonymat), et ce script n'utilise que la bibliothèque standard. Elle est vérifiée par la recette
de la pile réelle ([recette-garde-fous.md](recette-garde-fous.md), navigateur compris) et par les tests navigateur
de rpg-table.
Le scénario de démo doit déclarer ce thème : après la fusion de rpg-codex #29, relancer `preprod seed` (il met à
jour les fiches déjà semées). Sinon l'étape `garde-fous-avertissement` échoue (« avertissements [] »). Chaque
exécution ajoute aussi un cas proposé au banc d'évaluation de gm-agents (la correction de joueur1) : à écarter avec
`rpg-gm-agents bench-cases discard <id>`.

**Effets visuels du combat** (passage `effets-de-combat`, YVE-216). Dans la partie au MJ humain, après le combat,
l'étape `effets-de-combat-carte` vérifie que la séance a ses effets actifs et que la table a calculé l'effet de la
dernière résolution (en général l'état « empoisonné »), sans que personne ne le demande : le MJ le rejoue (`POST /effects/replay`,
404 s'il n'y en a pas). La fiole de gaz n'est qu'un gabarit de zone, sans résolution : elle n'a pas d'effet.
Elle vérifie aussi que la licence JB2A est servie. `fx.played` ne passe que par le WebSocket : l'animation à l'écran,
sur la vraie télé et les téléphones, se coche à la main. La recette de la pile réelle vérifie chaque écran, l'ennemi
caché, les jets cachés et les appareils lents ([recette-effets-visuels.md](recette-effets-visuels.md)).

**Pupitre d'ambiance** (étape `taverne-pupitre` du passage `taverne`, YVE-185). Dans la partie au MJ humain, le MJ
choisit « Taverne animée » au pupitre et la verrouille, puis change de mode : l'ambiance vue par un joueur reste la
taverne, verrouillée. Libérée, elle suit de nouveau le mode, qui est rendu tel qu'avant l'étape (ambiance automatique,
celle de ce mode). Fondus, voix, joueur à
distance et performances se vérifient sur la pile réelle ([recette-pupitre-ambiance.md](recette-pupitre-ambiance.md)) ;
à l'écran, la musique se coche à la main.

**Inventaire de groupe** (passage `inventaire-de-groupe`, YVE-210). Dans la partie au MJ humain, le MJ pose un butin
trouvé (« Coffre du gardien » : une lanterne à capuchon du SRD et 12 po) et ouvre le partage. joueur1 et joueur2
réclament la lanterne puis touchent « J'ai fini » ; si la table ne les voit pas présents, le MJ partage. L'étape
`inventaire-de-groupe-partage` vérifie un d20 par réclamant, le plus haut gagnant, une seule lanterne dans
l'inventaire du groupe et 12 po de plus dans la caisse commune. Commerce, objets inconnus et poids sont vérifiés par la
recette de la pile réelle ([recette-butin-commerce.md](recette-butin-commerce.md)).

**XP de fin de séance** (passage `xp`, YVE-182). Dans la partie au MJ humain, le MJ attribue au groupe le seuil
du niveau 2 de chaque personnage (lu sur la fiche, publié par le moteur de règles). L'étape `xp-montee` vérifie la part
de chacun et « Tu peux monter de niveau », puis joueur1 franchit l'assistant avec les choix proposés et passe au
niveau 2. XP de combat, absents, jalons, refus du moteur et annulation par le MJ sont vérifiés par la recette de la pile
réelle ([recette-xp-montee-de-niveau.md](recette-xp-montee-de-niveau.md)).

**Murs et lumière** (passage `vision`, YVE-199). Dans la partie au MJ humain, le MJ pose sur la carte de 20 × 10 cases
un mur en x = 10, percé d'une porte fermée et d'une porte secrète (DD 25), avec Gwen de l'autre côté, de jour et sans
brouillard. joueur1 (magicienne humaine) ne reçoit ni Gwen ni la porte secrète, ni aucune clé du MJ ; il ouvre la porte
d'un clic et voit Gwen. Ensuite, sous terre, une lanterne au fond de la salle : le naufrageur dans sa lumière est vu,
Gwen dans le noir ne l'est que par joueur2 (guerrière naine, vision dans le noir). Les murs sont posés à la table
(`PUT /walls`) : la démo n'a pas de carte du codex. Import de cartes, couloir sombre, porte verrouillée, contrôle des
fuites et parcours navigateur sont vérifiés par la recette de la pile réelle
([recette-murs-vision.md](recette-murs-vision.md)). Le passage est activé dans le paquet de démo par rpg-codex (YVE-199).

**Tables aléatoires** (passage `tables-aleatoires`, YVE-391). Dans la partie au MJ humain, à la taverne, le MJ tire
d'un clic « Rencontres sur la côte » (table de base de rpg-rules) : le moteur écarte les monstres trop forts pour le
groupe de niveau 1 et rend une rencontre dans son budget d'XP ; le tirage reste au MJ (ni la liste ni le tirage chez un
joueur), puis il le relance. Il tire ensuite « Rumeurs du Noroît », table de l'univers semée depuis le paquet de démo
(`random_tables`, `preprod seed`), et la montre sur la télé : les écrans la reçoivent en direct, et les joueurs la lisent au journal public de la séance
(hub) avec le nom de la table et le dé, rien d'autre ; aucun tirage non montré n'y figure pour eux. Enfin joueur1 refuse en privé le thème « Araignées et insectes » pour cette campagne : en 16 tirages,
la rumeur des araignées ne sort jamais, le MJ ne peut pas la choisir, et la médiane d'un tirage reste sous une seconde.

**Carnet du joueur** (passage `carnet`, YVE-402). Après la séance au MJ IA, Yann le passeur, rencontré au quai et
montrable aux joueurs, est noté seul dans le carnet de chaque joueur présent par la passe de mémoire de gm-agents ;
Corentin, que le codex garde au MJ dans cet univers, n'y entre pas par sa fiche, et aucun secret du MJ n'y figure. La
démo ouvre pour cela la projection joueur du codex à gm-agents (`GM_AGENTS_CODEX_PLAYER_VIEW=projection`, surcharges
`deploy/preprod/recette-demo.yaml` et `recette-claude.yaml`, pile locale) : sans elle, aucune entrée automatique. Dans la
partie au MJ humain, joueur1 dicte une note : son brouillon est enregistré à chaque morceau, puis la note, privée, se
retrouve en cherchant « INCENDIE ». Le MJ remet une lettre scellée à joueur1 par un message privé (`POST /chat` avec
`document_title`, comme la case « Remettre comme document ») : elle n'arrive que dans son carnet, « incendie » retrouve
la note et la lettre, et la lettre partagée au groupe se lit chez joueur2. La note privée est refusée au MJ (entrée,
carnet, écran du carnet) et à joueur2, et absente du carnet de groupe, seule route que lit le MJ IA (la démo n'a pas de jeton de service : le refus de `service/gm-agents` est couvert par les tests par rôle de rpg-characters). Enfin, dans la
partie au MJ IA, joueur1 écrit une note de groupe et une note privée, joueur2 évoque le carnet en jouant : le faux
fournisseur lit le carnet de groupe (`read_group_notebook`) et la narration cite la note partagée, jamais la privée. La
dictée au micro du téléphone elle-même (API vocale du navigateur) reste à essayer à la main.

**Hauteur et altitude** (passage `hauteur`, YVE-384, avec la démo de la mesure des distances, lot 5). Dans la partie au
MJ humain, sans murs, de jour : le MJ fait voler le naufrageur des récifs à 9 m ; les deux joueurs reçoivent son
altitude (pastille) et la règle de joueur1 jusqu'à lui compte la hauteur (`hauteur-vol`). Le naufrageur du Noroît, caché
par le MJ et monté à 6 m, n'arrive chez aucun joueur, et la règle vers sa case donne la distance d'une case vide. Une
sphère de 6 m posée au sol sous le naufrageur en vol ne le touche pas à 9 m, le touche à 3 m (`hauteur-zone`). Mis à
terre en plein vol, il tombe : la chute est résolue par le moteur (`hauteur-chute`). Enfin, une palissade de 1 m et un
mur de 6 m en x = 6 : au sol, joueur1 ne voit pas Gwen ; posée par le MJ sur un toit à 3 m, elle la voit par-dessus la
palissade, jamais le naufrageur derrière le mur (`hauteur-toit`). Le toit est une altitude posée par le MJ : la démo n'a
pas de carte du codex. Toit dessiné dans le Studio et pris tout seul, escalade, flèches d'un joueur, télé et contrôle
des fuites par rôle sont vérifiés par la recette de la pile réelle ([recette-hauteur-altitude.md](recette-hauteur-altitude.md)).
Le passage est ajouté au paquet de démo par rpg-codex (YVE-384).

**Exports PDF** (passage `exports-pdf`, YVE-424). Dans la partie au MJ humain, joueur1 exporte sa fiche
(rpg-characters) en moins de 5 s : nom, six caractéristiques (abréviation, modificateur, valeur), points de vie, sauvegardes,
compétences, attaques, équipement et sorts, dans la charte (titres Cinzel, accent `#d4af64`, valeurs du point unique de style tant que l'univers n'a pas
le sien, CDC P13.6) ; l'encre légère dit la même chose sans aucune zone peinte sombre (luminance > 0,5, le seuil des
tests des services), et la fiche demandée en anglais a ses titres anglais (`exports-pdf-fiche`). Il note « Clé du phare »
dans son carnet et l'exporte en encre légère (`exports-pdf-carnet`). joueur2 n'exporte ni sa fiche ni son carnet, le MJ
pas son carnet (`exports-pdf-droits`). Dans la partie au MJ IA, après la séance close, le MJ écrit un secret dans la
mémoire de la campagne (« l'armateur Noircombe ») : le journal version joueurs (rpg-hub) exporté par joueur1 cite Yann et
ne contient ni ce mot ni aucun secret du MJ, et son encre légère n'a aucun fond sombre ; la version MJ lui est refusée ; celle du MJ contient le secret et « MJ
seul » sur chaque page (`exports-pdf-journal`). Enfin l'hôte termine la campagne : les quatre souvenirs (joueurs et MJ,
français et anglais) s'écrivent, chaque joueur se voit proposer le sien, télécharge la version joueurs sans secret et
n'a pas la version MJ ; l'hôte télécharge la version MJ (`exports-pdf-souvenir`). Le script lit les PDF avec la
bibliothèque standard (texte par la table ToUnicode des polices, couleurs des zones peintes), comme ils sortent de fpdf2.
Les boutons « Exporter en PDF » (téléchargement direct, barre de progression du journal) et l'impression elle-même se
cochent à la main ; illustrations révélées du journal et performances sont couvertes par les tests de rpg-hub et
rpg-characters.

**Carte du monde et voyages** (passage `carte-du-monde`, YVE-430). Le paquet de démo apporte deux cartes, semées avec
l'univers par `preprod.seed_map` : la mappemonde (carte du monde ; Côte des Brumes, Terres de l'Est et mer intérieure
connues de tous, nord inconnu) et la carte de la baie (région ; quai, phare et Port-Granit connus, ruine du Cairn
inconnue, repaire des naufrageurs « MJ seul »), ainsi que la table « Routes du royaume ». Dans la partie au MJ humain,
le MJ montre la vue « monde » : joueurs et télé (vue `view=tv` de l'atlas) reçoivent les trois terres connues, pas le
nord, dont l'image est voilée par le serveur (un pixel du nord, lu dans le PNG avec la bibliothèque standard, a la couleur
du voile chez le joueur, un pixel de la côte est celui du MJ), et sur la baie les trois lieux connus seulement
(`carte-monde-depart`). La carte de la baie a la mappemonde pour parent (fil d'Ariane) ; sa première ouverture (atlas et
image réduite `size=1024`, calculée à froid au premier passage sur un codex qui vient de démarrer, gardée en mémoire
ensuite) prend moins d'une seconde (`carte-monde-region`). Le MJ pose le groupe
au quai et l'échelle de la baie (120 miles de large) ; joueur1 propose la route de Port-Granit (68 miles), que rpg-rules
estime à 3 jours de marche ; le MJ valide et le premier jour avance l'horloge de 24 h, épingle et pointillés suivant chez
joueur2 (`carte-monde-voyage`). Le deuxième jour, le MJ tire « Routes du royaume » et arrête le voyage à mi-journée
avec ce tirage : les joueurs voient l'arrêt, la position et la raison, jamais la rencontre ; repris, le voyage arrive et
l'horloge a avancé exactement de la durée estimée (`carte-monde-rencontre`). Le MJ note la ruine du Cairn entendue :
elle arrive nommée, floue (`approximate`) au centre de sa case de 1/10 ; notée visitée, à sa place exacte
(`carte-monde-ruine`). joueur1 pose l'épingle « Rumeur de dragon » sur la baie : elle est dans son carnet, privée
(`carte-monde-epingle`). Enfin, toutes les vues de l'atlas et du voyage reçues par les joueurs et la télé pendant le
passage, et les trames `state.updated` que la table garde pour les joueurs, sont relues : ni le repaire ni le nord n'y
sont, alors que le MJ voit le repaire (`carte-monde-secrets`). Les trames `travel.updated` (la vue joueur de `GET
/travel`) et `world_map.changed` (signal vide) ne sont pas gardées par la table ; elles sont couvertes par les tests de
rpg-table. Le rendu (nuages, zoom, épingle dorée, liste des lieux connus
d'un univers sans carte) se coche à la main ; la télé appairée par son cookie et le MJ IA qui tire la rencontre
(`roll_travel_encounter`) sont couverts par les tests de rpg-table et rpg-gm-agents.

**Écran salle** (passage `ecran-salle`, YVE-414). Dans la partie au MJ humain, une « télé » simulée n'a que son cookie de
télé, ni compte ni jeton : elle ouvre `/tv` et affiche un code de six caractères, que le MJ tape (`POST …/tv-pairings`) ;
elle s'ouvre alors sur la partie en moins d'une minute, le même code est refusé une seconde fois, et son point de
ralliement donne le QR vers le siège de la partie et les deux joueurs connectés (`ecran-salle-ralliement`). Le MJ
importe à la table deux images publiées à lui seul (« Lettre du phare », « Brume sur le quai ») ; la télé suit les modes
de la table, puis le MJ montre la lettre en plein écran, zoome, met en pause sur l'image d'ambiance et rend le suivi,
chaque geste lu par la télé en moins d'une seconde ; la lettre n'est servie qu'à la télé et pendant qu'elle est montrée,
jamais à joueur1, qui ne peut pas piloter l'écran (`ecran-salle-pilotage`). Un vidéoprojecteur appairé en plus reçoit la
même image et la même version de l'état (`ecran-salle-deux-ecrans`). Pendant une coupure de la télé, le MJ met l'écran en
pause ; une nouvelle connexion avec le seul cookie revient sur la partie sans nouveau code et lit la pause ; le
vidéoprojecteur détaché reçoit 401 et un nouveau code (`ecran-salle-coupure`). Enfin les notes du MJ, un pion posé à côté
d'un héros (vu par la télé tant qu'il est public, puis caché par le MJ) et la lettre non montrée, présents dans la vue du MJ, n'apparaissent ni dans l'état, ni dans les médias, ni dans
le groupe lus par la télé ; la télé ne pilote pas l'écran et le MJ la détache (`ecran-salle-secrets`). Ce passage n'ouvre
pas de WebSocket : la reprise automatique du WebSocket après une coupure, l'affichage dans le navigateur
de la télé (lisibilité à 3 m, FR + EN) et le panneau « Écran salle » du téléphone du MJ sont couverts par les tests
navigateur de rpg-table (`tests/test_tv_browser.py`, `tests/test_tv_screen_browser.py`) et se cochent à la main sur une
vraie télé.

**Observateur** (passage `observateur`, YVE-456, CDC Rôle observateur). Une partie à part : l'hôte (`preprod-hote`) ouvre
au salon une partie au MJ humain dans son univers, avec joueur1 et joueur2, sans la démarrer, car l'opposition n'est
possible qu'avant la séance. Ce passage est le dernier de la liste : en local, l'hôte et le MJ sont le même compte, et
démarrer cette partie met en pause la partie au MJ humain (ART-10). Deux comptes du hub qui ne sont pas de la partie
jouent les observateurs (`preprod-joueur3` et `preprod-mj` ; carol et dave en local), chacun par un « navigateur »
simulé : connexion au hub par mot de passe, puis session de la table par la connexion unique (`/auth/login` →
`/oauth/authorize` → `/auth/callback`), sans jeton, comme le lien `table_url` du hub. L'hôte les invite par code, ils
acceptent, les joueurs les voient au salon, joueur2 s'oppose à l'un sans être désigné nulle part ; avec l'admis et
quatre invitations en attente, la sixième est refusée (`observer_limit`) ; au démarrage, seul l'autre est admis
(`observateur-invitation`). L'admis reçoit par sa WebSocket le même instantané que la WebSocket d'une télé appairée et
le chat public en direct ; le refusé n'entre pas (`observateur-vue-tele`). Notes du MJ, pion caché, jet secret, DD
caché, messages privés, carnet privé et limites d'un joueur n'arrivent jamais à l'observateur, ni par la WebSocket
rejouée depuis le début, ni par les lectures de la télé (`observateur-secrets`). Jet, dessin, carte X, chat et pion sont
refusés par la WebSocket, les écritures REST et son jeton en Bearer aussi (`observateur-actions`). L'hôte ouvre puis
referme le résumé (`observateur-resume`) : une partie au MJ humain n'a pas de mémoire du MJ IA, le résumé ouvert est
donc vide ; son texte est celui de rpg-gm-agents, couvert par les tests du hub. Le chat des observateurs reste fermé aux
joueurs et au MJ jusqu'à la fin de la séance à la table, puis joueur1 le lit sans le compte de l'observateur
(`observateur-chat`). Enfin l'hôte retire l'observateur, et le refus de l'autre reste définitif (`observateur-retrait`).
La WebSocket de la démo est un petit client de la bibliothèque standard (`Prise`). L'écran de l'observateur dans le
navigateur (bandeau, FR + EN) et les boutons du salon sont couverts par les tests navigateur de rpg-table et du hub.

**Musique générée** (passage `musique-generee`, YVE-445, CDC Musique générée en local). Première étape de la démo, avant
toute partie : la génération n'a jamais lieu pendant une partie (MG-3). Le créateur (`preprod-mj`, admin en local)
demande dans le Studio une « complainte elfique mélancolique » pour la scène du phare, en 2 versions : elles arrivent
« à écouter » avec leur modèle et leur licence, il écoute chaque WAV (2 à 3 min), garde la deuxième ; l'autre est rejetée
et sort de la bibliothèque de l'univers (`musique-generee-ecoute`). Pendant la partie au MJ humain, il redemande une
version : elle reste en attente une minute, rien n'est généré (`musique-generee-partie`). Au pupitre, le MJ trouve le
morceau gardé (pas la version rejetée) et le joue ; joueur1 le reçoit, et la jointure de la boucle est mesurée sur le
fichier relayé : même niveau de part et d'autre, pas de saut d'échantillon (`musique-generee-pupitre`) ; un changement
de mode rend ensuite l'ambiance automatique pour les étapes suivantes. Pile locale : PC de calcul simulé
(`recette/support/pc_calcul.py`, vrai fournisseur `local-music` de rpg-media). **Préprod** : la génération dépend du vrai
PC de calcul ; s'il est absent (503 `service_unavailable`), si la file de l'univers est pleine (409 `conflict`, 10
demandes en attente) ou si les versions n'arrivent pas en 30 s (une vraie version prend environ 40 s, jamais pendant une
partie : c'est le cas habituel), ces étapes sont « à vérifier à la main », avec la raison ; toute autre réponse est un
échec. Chaque démo en préprod avec PC laisse ainsi deux demandes, générées à la fin des parties. Préparation qui demande le morceau, repli sur la bibliothèque libre et PC éteint :
[recette-musique-generee.md](recette-musique-generee.md).

**Chat vocal** (passage `chat-vocal`, YVE-439, CDC Chat vocal). Le son passe de navigateur à navigateur : la démo vérifie
ce qui passe par la table. Partie au MJ humain : joueur1 et joueur2, le MJ (navigateurs du hub, connexion unique puis
« Rejoindre la session ») et une télé appairée entrent dans le chat vocal ; la table annonce quatre participants, la
télé sans compte ; chacun reçoit ses propres identifiants du relais (signés, sans le secret ; aucun en préprod tant que
le profil `turn` est éteint) ; une offre de joueur1 au MJ n'arrive qu'au MJ (`chat-vocal-salle`). Le MJ coupe le micro de
joueur2, que tous voient ; joueur1 ne peut couper personne (`chat-vocal-reglages`). joueur1 annonce une connexion trop
faible : les autres le voient suivre à l'écrit, son message écrit arrive au MJ, il se reconnecte (`chat-vocal-repli`).
Partie au MJ IA : un extrait dit au MJ est retranscrit en message privé écrit marqué « dit à la voix », jamais chez
joueur2, et la même opération rejouée ne retranscrit pas deux fois (`chat-vocal-mj-ia`). Pile locale : Whisper simulé
du PC de calcul simulé ; **préprod** : le vrai Whisper, et le son de la démo est un bip : 503 `transcription_unavailable`
ou 422 `transcription_empty` rendent l'étape « à vérifier à la main » en le disant à la table ; toute autre réponse est un
échec. `chat-vocal-ecoute` est toujours à la main : délai, « Parler au MJ » entendu du seul MJ, musique qui baisse. Son,
délai, échanges privés et rien d'enregistré, avec de vrais navigateurs : [recette-chat-vocal.md](recette-chat-vocal.md).

**Saisie vocale** (passage `saisie-vocale`, YVE-419, CDC Saisie vocale avec Whisper). La démo relaie une phrase par la
route de dictée de la table, comme le bouton micro. Partie au MJ IA : joueur1 note Corentin dans son carnet, puis dicte
sa phrase ; elle revient en moins de 2 s avec « Corentin » bien orthographié, transcrite sans rien envoyer à l'extérieur,
sans audio dans les événements (`saisie-vocale-nom-propre`). Corrigée (« Discrètement. »), elle part au MJ IA comme une
action tapée et son tour aboutit (`saisie-vocale-mj-ia`). Chaque joueur accepte ou refuse le secours payant pour la
séance, la table garde sa réponse ; un accord glissé dans la dictée par l'écran est refusé (`saisie-vocale-secours`,
joué sur la partie au MJ humain : un refus vaut pour toute la séance, l'avertissement doit encore apparaître à la partie
au MJ IA).
Pile locale : vrai fournisseur `local-whisper` de rpg-media et PC de calcul simulé (vrai serveur GPU, Whisper simulé qui
n'orthographie bien « Corentin » que si le joueur le connaît), pas de secours payant
(`MEDIA_TRANSCRIPTION_EXTERNAL=off`) ; un 503 y est un échec ; une phrase lente est redite une fois. **Préprod** : le vrai
Whisper sur le bip de la démo n'entend pas de voix, et sans PC la table répond 503 : `saisie-vocale-nom-propre` et
`saisie-vocale-mj-ia` sont alors « à vérifier à la main » ; toute autre réponse est un échec. `saisie-vocale-ecoute` est toujours à la main : une vraie
phrase avec « Corentin » sur un téléphone, et l'avertissement avant tout envoi à l'extérieur pendant une image en cours.
Écran, carte saturée et aucun fichier audio, avec un vrai navigateur : [recette-saisie-vocale.md](recette-saisie-vocale.md).

**Dessin et pointeur** (passage `dessin`, YVE-407, CDC Dessin et pointeur partagé ; contrat : `docs/drawing.md` de
rpg-table). Joué juste après `sentier-brouillard` : le brouillard est levé autour des pions et la carte n'a pas encore de
murs. Les écrans sont des navigateurs (connexion unique, « Rejoindre la session ») et une télé appairée, par WebSocket ;
la session de la table suit la dernière partie ouverte, chaque navigateur y entre à nouveau en changeant de partie.
Partie au MJ humain : chacun a sa couleur, la télé aucune ; cinq pointages de joueur1 arrivent chez joueur2, le MJ et la
télé, dans sa couleur, en moins de 150 ms (médiane) ; son tracé en cours et sa flèche arrivent en direct ; passées 8 s,
la flèche ne s'épingle plus (`dessin-pointeur`). Partie au MJ IA : l'hôte pose le pion de joueur1 (le plan nomme son
auteur par ce pion), joueur1 trace un contournement, joueur2 l'épingle, il reste au-delà de 8 s ; joueur2 annonce « le
plan » au MJ IA, qui lit les dessins épinglés, pointe où mène la flèche et cite le plan de joueur1 (`dessin-plan-mj-ia` ;
le faux fournisseur de gm-agents le fait quand un joueur parle du plan, Claude par son outil `gm_drawings`). Sous le
brouillard, joueur1 reçoit le même refus `hidden_area` sur la case de Gwen et sur une case vide, rien n'arrive chez
joueur2 ni sur la télé, l'identifiant refusé reste libre ; le MJ pointe partout (`dessin-brouillard`). Le cercle privé
épinglé du MJ n'arrive ni chez un joueur ni sur la télé (direct, `GET /drawings`, vue télé, instantané à la reconnexion)
jusqu'à « Montrer au groupe » (`dessin-prive-mj`). « Tout effacer » vide chaque écran ; dessin coupé, joueur1 ne pointe
ni ne trace (`drawing_disabled`), le MJ si ; rouvert, il pointe à nouveau (`dessin-effacer-couper`). `dessin-au-doigt`
est toujours à la main : téléphone de 390 px, appui long, flèche au doigt sans déplacer de jeton, couleurs, FR + EN
(couverts aussi par les tests navigateur de rpg-table).

**Accès rapide et transitions sans attente** (passage `acces-rapide`, YVE-368, CDC Accès rapide aux tables et
transitions sans attente ; contrats : `docs/browser.md` et `docs/modes.md` de rpg-table, `/upcoming` du codex). Joué en
dernier, sur la partie au MJ humain : il lance la porte puis l'embuscade, ce qu'aucun autre passage n'attend. joueur1
est un navigateur (connexion unique, « Rejoindre la session », WebSocket reprise à 0 comme le vrai navigateur à chaque
ouverture). Une table est utilisable quand elle s'affiche (instantané et `session.ready`) **et** sert une première
commande (`pong` d'un `ping`, 10 s au plus après l'affichage) : la table rejoue tout l'historique avant de servir les
commandes, ce qui la bloque en fin de séance (YVE-500).
Depuis la partie au MJ IA, « Reprendre » sur l'accueil du hub ouvre la table de la taverne en moins de 3 s (médiane de
3), sans mot de passe ; le paquet de la table est gardé en cache pour le préchargement du hub ; la mesure part à la page
santé par la trame `timing` (`acces-rapide-reprendre`). « Mes parties » liste les deux parties ; six changements par le
lien de la liste, dans la table déjà ouverte comme le navigateur, médiane sous 2 s (`acces-rapide-partie`) : ni connexion
unique, ni présence pour une partie déjà rejointe dans ce navigateur (YVE-559 : les refaire ajoutait deux allers-retours
par le hub, 2,06 à 3,17 s en préprod). Le MJ
passe la table aux deux autres vues et revient ; elles arrivent à l'écran ouvert de joueur1 en moins de 1 s (médiane
des 3), mesure `view_switch` envoyée (`acces-rapide-vue`). La porte lancée, l'agent de préparation prépare l'embuscade jusqu'à sa narration et sa
carte de combat prêtes, à distance 1 dans « À venir » ; le MJ valide une réplique de Gwen et corrige la narration (le
texte préparé suivi d'une marque « Corrigé à la table, recette … », remplacée à chaque exécution : la correction reste
dans l'univers, ART-18) ; `upcoming.changed` n'arrive qu'à son écran, et le panneau comme `/upcoming` du codex
répondent 200 au MJ, 403 à joueur1 (`acces-rapide-a-venir`). Juste avant la porte, tout ce que joueur1 peut recevoir
est relevé : un écran neuf repris à 0 jusqu'à son `pong`, `/state` et `/scenes/stage`. L'embuscade lancée, narration et
décor arrivent à l'écran de joueur1, ouvert depuis la porte, en moins de 1 s, avec la correction, « apparue » au panneau
(`acces-rapide-porte`). Aucun identifiant ni texte préparé pour l'embuscade, ni la correction, n'est chez joueur1 avant
la porte (événements, écran ouvert pendant la préparation et « À venir », écran neuf, état ; textes cherchés tels quels
et échappés par JSON), ni les répliques de Gwen non jouées après ; témoins : `upcoming.changed` du MJ et la narration
corrigée reçue après la porte (`acces-rapide-secrets`). `acces-rapide-telephone` est toujours à la main : téléphone milieu de gamme,
icône sur l'écran d'accueil, onglet et brouillon retrouvés, médianes de la page santé, FR + EN. Le refus d'une deuxième
partie active d'un MJ humain (ART-10) reste l'étape `taverne-une-partie`.

**Systèmes de règles multiples** (passage `systemes-de-regles`, YVE-473, CDC Systèmes de règles multiples, lot 5 ;
contrats : `docs/systemes-de-regles.md` et `docs/starfinder-2e.md` de rpg-rules, `docs/combat.md` de rpg-table). Une
campagne Starfinder 2e dans un univers de science-fiction, « Station Kepler » (`universe/station-kepler`, univers de test
créé par la démo s'il manque, avec son scénario « Panne sur Kepler » et un pirate du vide ; `preprod verify` l'admet),
menée par `meneur-sf` (l'hôte en préprod, dave en local) avec joueur3 et la mécanicienne Nadia Orsel, **pendant** la
partie 5e du MJ simulé, laissée en cours par les passages précédents (lancée par le passage s'ils sont désactivés,
séance vérifiée `running` à chaque étape) : un MJ humain ne mène qu'une partie active (ART-10) ; en préprod, les parties
au MJ humain de l'hôte (parcours, observateur) sont mises en pause au démarrage, comme le propose le salon. Nadia est un
prêt-à-jouer à règles (classe, ascendance, historique dans le scénario ; un scénario semé avant reçoit ce profil) : sa
fiche est calculée par rpg-characters depuis la facette `character_creation` du module, avec les noms anglais
(Operative, Human, Bounty Hunter), Perception, sauvegardes, PV et CA, et un bloc de combat (initiative = Perception,
vitesse) sous licence ORC (`systemes-de-regles-fiche`, YVE-505).
Au hub, Station Kepler se joue avec Starfinder 2e, la Côte des Brumes avec la 5e ; la campagne est créée en Starfinder 2e,
une partie en 5e est refusée dans cet univers (422 `invalid_reference`, pas un service injoignable) ; la campagne n'a
aucun champ pour changer de système (une modification qui porte `edition_id` est refusée) et le système relu reste
Starfinder ; le module de rpg-rules donne sa licence ORC, son attribution et la langue `en` seule
(`systemes-de-regles-choix`). Les deux tables lisent chacune le module de sa campagne : trois actions et une réaction,
quatre degrés, mode `normal` seul, Vigueur, Réflexes, Volonté d'un côté ; action, action bonus, réaction, avantage et
deux issues de l'autre (`systemes-de-regles-interface`). Acrobaties +15 contre DD 15, joué par chaque MJ avec le dé du
joueur : en Starfinder, un dé de 10 à 19 donne un succès critique (DD + 10) et un 1 naturel un échec (un degré de moins) ;
demandé avec avantage (`roll_mode` du lanceur), le jet est renvoyé au MJ, alors que la même demande est prise avec
avantage par la 5e (témoin d'une demande bien formée) ; en 5e, les deux jets sont une réussite, sans degré
(`systemes-de-regles-jet`). Les états
viennent du module : `condition/off-guard` en Starfinder, sans `condition/poisoned`, et l'inverse en 5e ; « off-guard »
est posé sur le pirate par le moteur de règles (`apply_condition` du noyau `d20_degrees`, YVE-506 ; un renvoi au MJ
fait échouer l'étape) et vu de joueur3 (`systemes-de-regles-etats`).
Le combat se joue de bout en bout (`systemes-de-regles-combat`, YVE-506) : le pirate du vide emprunte le bloc de
statistiques d'une créature d'Alien Core (`rules:monster/line-class-soldier-robot`, posé avant la partie sur un pirate
semé plus tôt) ; le MJ lance le combat entre Nadia (initiative de sa fiche) et le pirate (initiative de son bloc), passe
au tour de Nadia ; joueur3 marque quatre actions et une réaction, et la table n'en garde que trois puis la réaction ; le
MJ joue deux attaques de Nadia (+7) avec le dé du joueur, contre la CA du bloc baissée de 2 par « off-guard » : un 20
naturel donne un succès critique, un 1 naturel un échec critique ; le combat est ensuite clos.
L'arbitre du MJ IA suit le module de la campagne : le MJ relie la table aux agents (`POST /agent-session`) et demande à
l'arbitre de résoudre une fouille de Nadia (`POST /consult/arbiter`, le même arbitre que celui d'une partie au MJ IA) ;
les jets sont en mode `normal` seul, la règle `rules:module/resolution` est citée sous licence ORC et l'issue est l'un
des quatre degrés du module (`systemes-de-regles-mj-ia`). Avec le faux fournisseur, l'arbitre lit le module puis lance
`1d20+5` contre 15 ; avec Claude, c'est le modèle qui choisit le jet.
Jet caché (SR-1) : le MJ lance en secret `1d20+15` contre DD 15 avec son vrai dé (`POST /hidden-rolls`, `entered`) ; l'issue
vient du moteur de la campagne (`outcome_source: rules`) : un 10 donne `critical_success`, un 1 `failure`. Le joueur ne
reçoit ni DD, ni issue, ni degré avant la révélation (`systemes-de-regles-jet-cache`).

**Partage d'univers** (passage `partage-univers`, YVE-480, CDC Partage d'univers, monde partagé et co-création, lot 5 ;
contrats : `docs/sharing.md`, `docs/shared-world.md` et `docs/cocreation.md` de rpg-codex, `docs/universe-co-creators.md`
de rpg-hub). « L'Archipel des Vents » (`universe/archipel-des-vents`, univers de test créé par la démo s'il manque ;
`preprod verify` l'admet) a un secret de l'univers (la crypte), un scénario que son créateur garde (« La Couronne
volée », avec son acte, sa scène, son indice et sa rencontre) et un scénario qu'il partage à part (« La Foire aux
vents »). Quatre comptes de joueur, qui ne mènent aucune autre partie (ART-10) : `createur`, `ami`, `co-createur`,
`contributeur` (joueur1, joueur2, joueur3 et le MJ en préprod ; alice, bob, carol, dave en local). Chaque exécution
repart d'un partage privé, sans invité. Un lien vers l'univers encore privé est refusé (`sharing_private`) ; partagé
avec des personnes choisies, l'univers et « La Foire aux vents » arrivent à l'ami par deux liens du hub ; il en fait une
partie au MJ humain où le créateur est joueur, et le créateur en mène une autre (« La Couronne volée »), les deux
reliées au même monde. L'ami voit l'univers crédité au créateur ; dans sa campagne, la crypte et son secret, « La Foire
aux vents », la relation du roi au port, aucune fiche ni relation de « La Couronne volée » (`404`) ; le créateur, joueur
chez lui, n'y voit que Port-Vent, révélé par l'ami ; le partage retiré, la campagne garde sa version et une nouvelle
partie est refusée (`partage-univers-sans-scenario`). Le roi renversé chez le créateur devient officiel ; le même roi
tué chez l'ami est un conflit, vu du créateur avec sa campagne d'origine et tranché par lui ; l'ami reçoit la nouvelle
et sa rumeur sans savoir d'où elle vient, puis la marque vue ; le créateur joueur ne lit pas le monde de l'ami
(`partage-univers-monde-partage`). Une co-créatrice et un contributeur invités par le hub : la faction du contributeur
(une par exécution) reste une proposition (`202`) que lui-même ne peut pas valider, la co-créatrice l'accepte ;
l'historique nomme l'auteur et le proposant ; enregistrer sur une version dépassée est refusé (`409`) ; le retour en
arrière rétablit le roi ; les crédits nomment les trois (`partage-univers-co-creation`).
Vérifiés sur la vraie pile locale seulement, par `recette/test_partage_univers.py` : le MJ IA de la campagne de l'ami
(aucune requête au modèle ne contient le scénario gardé ; à la séance suivante, la rumeur arrive au narrateur, jamais le
résumé pour les MJ), la WebSocket de la table trame par trame, la recherche et le MCP du codex, l'édition simultanée
(modification reçue par l'autre éditeur en moins d'une seconde, présence).

**Cartes 3D** (passage `cartes-3d`, YVE-532, CDC Décors et cartes de combat en 3D, lot 5 ; contrats :
`docs/paquet-carte-3d.md`, `docs/maps-3d.md` de rpg-codex et de rpg-table). Chaque exécution crée un univers de test
`demo-<12 hex>` (motif admis par `preprod verify`) par `createur`, avec deux scènes à rencontre sans carte : la crypte et
la chapelle. Quatre étapes dans l'ordre : `cartes-3d-secours` (les deux lieux sont des cartes à construire, la préparation
écrit une carte 2D de secours avant la scène), `cartes-3d-crypte` (le paquet de la crypte, construit par le kit sous Blender
et rangé dans `recette/fixtures/`, remplace la carte de secours : 13 murs dont 2 portes, une secrète, 2 lumières, aucun
contrôle en défaut ; la chapelle reste en 2D), `cartes-3d-clairiere` (la vallée est la carte de région ; la clairière
découpée a une emprise cohérente avec sa grille ; une emprise doublée est signalée sans bloquer), `cartes-3d-table` (partie
au MJ humain de `createur` avec `ami` : la nuit affiche l'ambiance nuit, jour et crépuscule suivent l'horloge ; la porte
secrète n'arrive au joueur qu'à sa découverte ; ni scène 3D, ni rendu de contrôle, ni piège ou trésor du MJ, ni le lien de la
clairière avec la région). Les étapes 3 et 4 dépendent des précédentes (la carte doit exister avant le lancement de la partie,
DC-17). Vérifiés sur la vraie pile locale seulement, par `recette/test_cartes_3d.py` : l'adresse d'envoi à usage unique, la
carte reçue en cours de partie qui n'arrive qu'à la séance suivante, le navigateur du joueur, le balayage de tous les
messages (`docs/recette-cartes-3d.md`). La démo dure toujours 35 minutes : `vision` passe de 2 à 1 minute.

**Direction artistique par univers** (passage `direction-artistique`, YVE-257, CDC Direction artistique par univers, lot 7 ;
recette : `docs/recette-direction-artistique.md`). Chaque exécution crée un univers de test `demo-<12 hex>` par `createur`, avec
un PNJ, sans générer aucune image (aucun coût). Deux étapes : `direction-artistique-fiche` (la fiche de style se règle : l'accent
cyan demandé, trop proche d'une couleur de sens, est corrigé et le thème de l'interface le porte avec la police Tektur ; une
précision de style sur le PNJ ; `ami`, sans rôle dans l'univers, reçoit 404 pour la fiche et la précision) et
`direction-artistique-changement` (fiche en révision 2 : l'écran des images la suit, « Tout regénérer » ne relance rien sans
image au style précédent, un identifiant hors liste est refusé). Vérifiés sur la vraie pile locale seulement, par
`recette/test_direction_artistique.py` : les consignes des deux univers, la planche de l'architecte, les relances choisies, les
portraits des joueurs, les interfaces des deux parties dans le navigateur et le balayage des fuites. La démo dure toujours
35 minutes : `arrivee` passe de 4 à 3 minutes (paquet du codex).

## Nouvel hôte de bout en bout (lot 7)

L'étape `arrivee-nouvel-hote` joue le parcours de l'hôte du hub (`docs/onboarding.md` du hub, lots 3 et 6) avant la
démo : `preprod-hote` ouvre l'assistant « Préparer ta première partie », choisit son univers existant et le scénario du
Phare, un MJ humain, crée la partie ; quatre joueurs suivent le lien d'invitation et prennent un personnage prêt
(`preprod-joueur1` à `3`, et `preprod-mj` en quatrième : la préprod n'a que trois comptes de joueur). L'étape vérifie la
barre (3 personnages sur 4, « Lancer la partie » refusé), puis le lancement une fois tout prêt, chronométré : échec
au-delà de 15 minutes (CDC, § 7). Une partie de la recette laissée ouverte par une exécution interrompue est d'abord
lancée « quand même », pour clore l'assistant, puis le parcours est rejoué en entier ; toute autre partie de l'assistant
de `preprod-hote` fait échouer l'étape sans être touchée. À la fin, même en échec, la démo
termine les parties qu'elle a lancées, au MJ humain comme au MJ IA (séance close par le hub) : laissées ouvertes ou en
pause, elles ralentiraient chaque démarrage suivant. Elle archive aussi les personnages que ses sièges ont créés (un
prêt-à-jouer crée une fiche par place prise) : le joueur quitte la campagne, son MJ l'y réinvite et il archive sa fiche,
seul moyen de lever le refus `character_assigned` par les routes publiques (`scripts/recette_nettoyage.py`, partagé avec
`recette-claude.py` et `recette-fournisseurs.py`). Une partie ou une fiche qu'elle n'a pas créée est mise en pause si elle
gêne, jamais touchée ; un refus de rangement est signalé sur la sortie d'erreur sans changer le verdict.
Limites connues : la deuxième partie de `check_one_active_game` reste `open` (le hub ne clôt que `running → closed`),
seule sa fiche est archivée ; la partie de la démo en deux clics relève du hub, son personnage n'est pas rangé par la
recette (il serait de toute façon refusé : `character_engaged`).
La préprod ne crée aucun compte
(`preprod verify`) : de l'inscription à l'assistant, c'est le test navigateur du hub
(`tests/test_parcours_hote_browser.py`). Sur la pile locale : `admin` et `alice`, `bob`, `carol`, `dave` ; 9 s mesurées.

## Jouer la démo à la main (PRS-16)

`scripts/platform.sh -p rpgplat-preprod recette-demo-manuel` affiche la liste à cocher des passages activés, avec une
colonne de commentaire. Après `preprod seed`, se connecter au hub de la préprod avec `preprod-hote` (partie au MJ IA) ou
`preprod-mj` (MJ humain) et un à trois comptes `preprod-joueur*`, choisir un personnage prêt, jouer les scènes dans
l'ordre, cocher et commenter. Avant de jouer la partie au MJ humain à la main, confirmer dans le Studio le portrait et la
voix de Corentin, si l'exécution automatique ne l'a pas déjà fait. L'assistant « Préparer ta première partie » de
`preprod-hote` est celui de l'exécution automatique, qui le remet à zéro : essayer l'assistant à la main avec
`preprod-mj`, et le finir (ou lancer quand même) avant la prochaine exécution automatique si on l'essaie avec
`preprod-hote`. La liste remplie rejoint le rapport de mise en production.

Un débutant seul joue aussi la démo en deux clics, sans clé : « Essayer une démo » sur l'accueil du hub, puis un
personnage prêt (étapes `arrivee-deux-clics` et `arrivee-faux-fournisseur`). La partie est hébergée par le compte
système `@demo` du hub, sans la mise en place automatique ci-dessus. L'exécution automatique joue ces deux étapes avec `preprod-joueur2` : elle
vérifie que la partie est une démo où il n'est que joueur, que le faux fournisseur y joue un tour, et que la partie au MJ IA
de l'hôte n'est pas une démo (le refus du faux fournisseur hors démo, en production, est vérifié par les tests de
gm-agents : la recette sert gm-agents en `dev`).

Avec `--claude`, la même démo est jouée par Claude API : mêmes plafonds que la recette Claude (2 $ par lancement en
Haiku, 10 $ en Sonnet, 20 $ par jour, historique de dépense commun), gm-agents recréé avec la clé le temps de la démo
(`deploy/preprod/recette-claude.yaml`), puis sans. Le rapport donne alors le coût réel (`rpg-gm-agents costs`). La
recette Claude seule (`scripts/recette-claude.py`, partie au MJ IA et mesure des tours) lit aussi la démo du codex.

## Ajouter un passage (PRS-14)

Une tâche n'est terminée que lorsque la démo est à jour : passage dans le paquet du codex (ou `enabled` passé à `true`),
puis ses étapes ici et leur vérification automatique (`CHECKS` de `scripts/recette-demo.py`, exigé par
`tests/test_recette_demo.py`), dans la même livraison. Sinon, le CDC l'indique « sans objet » avec une raison. Détails et durées :
`docs/demo.md` du codex.
