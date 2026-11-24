# Formulaires RPG accessibles — travail du22octobre

Demande : choisir les ressources par leur nom, sans saisir les références
techniques. Périmètre : formulaires existants Hub, Characters, Codex et Table ;
conserver API, droits, CSRF, versions et contrôle des références au moment duPOST.
Les listes doivent provenir de l’identité humaine actuelle, jamais d’une liste
mondiale du service. Une sélection ne constitue pas une autorisation.

Travail en cours :

- Hub : catalogue univers autorisés → choix par nom → édition dérivée ;
  catalogue PJ possédés et compatibles → association campagne et présence.
- Characters : campagne par nom avec univers dérivé, personnage privé possible ;
  choix de campagne sur fiche ; corriger actualisation/jets de l’assistant sans
  création prématurée ; simplifier les durées de repos et interruptions.
- Codex : identifiants générés depuis les noms, édition sélectionnée,
  référencesrules choisies par libellé, campagnes par nom quand autorisées.
- Table : noms réels des personnages/créatures dans les choix ; choix de PNJ
  duCodex et dés courants, sans références à recopier.
- Portrait : catalogue propriétaire dédié sur le contratMedia existant ;
  pas de nouvelle génération, pas d’upload ni de choix de modèle dans ce lot.

Les formulaires de progression, capacités et équipement qui disposent déjà de
choix libellés sont conservés et vérifiés. Les fonctions d’attribution/transfert
qui n’ont pas encore de formulaire ne sont pas ajoutées dans ce lot.

Validation requise : tests des permissions et données périmées, catalogues vides,
pagination et erreurs, parcours navigateur390px, revues indépendantes, puis
livraison bêta des seuls services concernés. Ne pas redémarrer la pileTESTDocker
avant correction de ses collisionsTraefik (plateforme08). Les tests temporaires
peuvent utiliser les serveursloopback isolés.

## Revue et recette

Revues indépendantes : catalogues Hub20sondes ; portraits Media22sondes ;
Characters6sondes galerie et3sondes campagnes ; Table8sondes avec vraiHub.
Elles vérifient la projection minimale, l’identité actuelle, la révocation
pendant une lecture et l’absence de PNJ secrets chez les joueurs.

Codex : revue du navigateur mobile390px avec véritable SSO Hub local et
mutations Codex ; les règles du test sont simulées. Création par nom,
autoslug, édition/campagne nommées, rechercheWolf, conservation des références
à la modification. Characters : parcours origine/nom/campagne conservés et
refus de conversion silencieuse vers un personnage privé, y compris le vrai
FormData du navigateur. Les actualisations et jets ne créent aucun personnage.
Les durées de repos sont converties en secondes avant validation REST existante.

Deux défauts Table (ligne nulle, total négatif) et deux pertes de saisie
Characters ont été trouvés par les reviewers, corrigés et rejoués avec succès.
Les anciennes recettes navigateur saisissant des identifiants sont adaptées
aux nouvelles options avancées, sans supprimer leurs assertions métier.

## Livraison bêta

Les cinq services sont livrés sur `rpgplat` avec `.env.production` :
Hub `85dbf3f`, Characters `143c28a`, Codex `6949333`, Media `f31bf2e`,
Table `9a9950d`. Les images proviennent des HEAD exportés par git archive.
Aucune migration ni rotation : ajout isolé de `hub:read` au client Codex,
nécessaire pour afficher les noms de ses campagnes ; tous les autres grants,
allocations et secrets sont préservés. Le nouveau jeton machine Codex a été
obtenu puis vérifié contre le vrai JWKS, sans publier sa valeur.

Les cinq conteneurs concernés ont été recréés avec `--no-deps` ; GM, Rules et
Postgres conservent leur date de démarrage. Sept services HTTPS200, smoke
production complet PASS. Les modules exécutés correspondent aux sources et
les quatre bundles publics correspondent aux fichiers livrés. Les quatre
nouveaux catalogues protégés refusent un visiteur anonyme avec401.

Clé JWT, nombres de comptes/campagnes/adhésions et allocations conservés.
Profil gratuit et texte seul conservé ; portraits génératifs désactivés.
Aucune sauvegarde demandée pour cette bêta, aucun push ni appel LLM ; anciennes
images conservées sous les tags `before-forms-20261022`. Les applications
DockerTEST restent arrêtées pour éviter les collisions Traefik connues.

Preuves locales : `.local/releases/forms-20261022/` : manifestes avant/après,
contrôle des empreintes, grants, jeton réel vérifié, mode texte et smoke.
Première sonde Characters404 : chemin de vérification incorrect corrigé vers
`/characters-static/characters.js`, aucun défaut applicatif correspondant.

## Résultats des tests

- Hub :144PASS/3SKIP, catalogue final5PASS, unités frontend10PASS,
  navigateur mobile3PASS, build TypeScript/Vite PASS.
- Media :344PASS, dont catalogue portraits22probes indépendantes.
- Codex :209PASS/6SKIP au premier passage ; ancien test de saisie d’ID caché
  adapté puis trois parcours navigateur PASS et unSKIP. Le nouveau parcours
  utilise Hub/SSO/Codex réels isolés, Rules simulé. Les tests qui exigent un
  service Rules réel restent distincts et ne sont pas déclarés réussis.
- Table :18PASS (sessions réelles, deux joueurs, révocation et navigateur),
  catalogue8PASS, build frontend PASS ; dernier navigateur isolé1PASS.
  Un passage intermédiaire a dépassé l’attente audio5s sous charge, puis le
  même test inchangé a passé ; la cause exacte de ce dépassement n’est pas
  démontrée.
- Characters :45PASS ciblés et10PASS galerie/assistant finaux ; revues
  campagnes/galerie et13tests de conversion de repos PASS. Suite générale
  commencée pendant les corrections :460PASS/1SKIP et deux anciens tests
  navigateur cherchant les champs remplacés ; ces deux tests adaptés ont
  ensuite été rejoués isolément :2PASS en18,66s. Aucun échec final non résolu.

Limite de la vérification publique : parcours anonymes et empreintes ; aucun
accès au compte personnel de Julien. Les mutations authentifiées sont prouvées
sur les piles loopback isolées, sans compte ajouté à la production.

Revue de livraison indépendante finale : **PASS,16/16contrôles**,
`review.json` dans le manifeste local.20fichiers runtime vérifiés.
Tâche plateforme09 clôturée, objectifs et roadmap du vault synchronisés.
Observation de méthodologie consignée pour la prochaine revue des skills :
0008, sérialisation réelle des formulaires ; aucun skill installé ou modifié.
