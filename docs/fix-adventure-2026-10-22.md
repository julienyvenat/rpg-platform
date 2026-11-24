# Création d’aventure — correctif bêta du22octobre

Le champ saisi `codex:Test` ne correspond pas au contrat de référence. L’univers
existant est `universe/test` et sa référence complète est **`codex:universe/test`**.
Son édition est `dnd5e-srd-5.2.1`. Le message générique422 n’aidait pas à comprendre
ce prérequis.

Hub `b9456c0` est livré : aide sous les champs, éditionSRD préremplie et modifiable,
validation locale avantPOST, erreur de référence absente ou édition incompatible
expliquée sans exposer de texte brut serveur. Aucun changement du contratAPI,
des droits ou des schémas ; aucune campagne créée à la place de Julien.

Validation :7testsReact,3scénariosPlaywright390px (dont2historiques),8testsbackend
PASS, buildTypeScript/VitePASS. Revue indépendante :7testsReact et nouveau
scénario390px1/1PASS. [Rapport Hub](../rpg-hub/docs/review-16.md).

Seul le Hub de production a été recréé ;8conteneurshealthy, septautresdates de
démarrage inchangées, clépubliqueJWTpréservée. Le bundleHTTPSpublic correspond
exactement aux octets du conteneur et contient la nouvelle aide.
Une première sonde publique après recréation a répondu404 ; les contrôles suivants
répondent200 sans modification supplémentaire. La cause précise de cette
transition n’est pas établie et ce premier résultat n’est pas requalifié.
Revue publique indépendante finale :12/12PASS, dont huitGETconsécutifs stables200
surlogin/healthz avec TLSvérifié, configurationsproxyvariées et nouvelle aideprésente.

Preuves horsGit : `.local/releases/hub16-20261022-102246/`, avant/après,
empreintebundle, logs de build/démarrage et tests, revuepublique indépendante.
Les appsTEST en conflitTraefik restent arrêtées, aucun appelLLM ni sauvegarde
supplémentaire, aucunpush.

Pour réessayer : recharger leHub et saisir `codex:universe/test`. Pour le MJ
automatique, choisir « Assisté parIA » dans « Maître de jeu » ; « Humain » est un
mode valide qui ne déclenche pas le MJautomatique.
