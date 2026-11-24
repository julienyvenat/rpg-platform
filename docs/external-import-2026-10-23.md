# Import guidé des univers extérieurs — livraison bêta

Le Studio Codex propose **Importer un univers** : fichier PDF, texte UTF-8,
Markdown, HTML ou JSON, texte collé, page web/API JSON HTTPS publique, ou ressource
MCP distante. L’utilisateur choisit le nom, les règles et la langue du nouvel
univers. Il relit et modifie le nom, la catégorie et le texte des fiches, écarte
les fiches inutiles et confirme leur création. L’aperçu n’enregistre rien.

L’univers est neuf, appartient à l’utilisateur authentifié et contient des fiches
privées au MJ. Aucun univers existant n’est écrasé. La transaction couvre univers,
fiches, identifiants réservés et index ; un échec annule l’ensemble. Une reprise
identique avec le même identifiant d’opération restitue le résultat, sans doublon ;
un brouillon modifié sous le même identifiant reçoit409. Aucune politique,
révélation, délégation ni autorisation d’embedding n’est importée.

La langue d’affichage devient celle du contenu importé après confirmation.
Le bouton d’import attend la fin du chargement du Studio avant d’être utilisable.
La provenance, l’attribution et les conditions d’utilisation sont modifiables et
conservées sur les fiches. Les paramètres de requête sont retirés de l’URL de
provenance proposée ; aucun jeton externe n’est enregistré dans l’univers.

## Formats et limites explicites

L’extraction web/Markdown emploie les titres ; le PDF fournit une fiche par page,
avec division des longs textes. Les catégories restent modifiables dans l’aperçu :
lieu, PNJ, faction, objet, capacité, lore, scénario. Une liste JSON directe, ou les
clés `entries`, `entities`, `items`, `results`, sont reconnues ; la correspondance
peut être ajustée pour une API (`data.items`, champs du nom/texte/catégorie).
Les champs supplémentaires sont conservés comme texte, jamais comme autorité.

Cette version n’effectue pas d’analyse sémantique par IA ni de reconstruction
automatique des statistiques et graphes de scénario. Les archives Codex complètes
conservent leur parcours distinct **Archives**. Les PDF scannés nécessitent une
reconnaissance de texte préalable. Les sites exécutant du JavaScript ou exigeant
une connexion interactive ne sont pas interprétés ; aucune exploration complète
de site ni pagination API n’est automatique.

MCP : transport Streamable HTTP distant, `initialize`, notification d’initialisation,
`resources/list` et `resources/read` seulement. La première page de ressources est
sélectionnable ; une URI précise permet une lecture directe. Aucun `tools/call`,
commande stdio, script ou outil distant fourni par l’utilisateur n’est exécuté.
Les ressources binaires et serveurs ne publiant que des outils restent hors de ce
parcours initial. Une URI MCP demeure opaque, sans accès aux fichiers locaux.

Limites : source8Mio,200fiches,250000caractères cumulés,20000par fiche,200pages PDF.
Le parseur PDF est un processus jetable limité à512Mio/8sCPU/12s réelles. Le DNS
utilise un processus jetable avec délai5s. Les lectures entrantes ont un délai20s ;
les connexions HTTP sont bornées avec budget par acquisition, vérifié aussi sur
redirections/réponses vides. Deux préparations/imports simultanés maximum.
Les sources dépassant les limites sont refusées sans import partiel.

## Sécurité

Utilisateurs actifs `codex:write` seulement ; protections SSO/Origin/CSRF conservées.
Les droits sont relus avant acquisition, après DNS et acquisition, avant parsing,
après parsing et à la dernière frontière de transaction. La reprise exige encore
une autorité active. Le POST final valide intégralement le brouillon édité.

HTTPS/443 public uniquement ; toutes les adresses DNS sont contrôlées, puis une
adresse validée est réellement utilisée pour la connexion avec Host/SNI/TLS
conservés. Réseaux privés, metadata, multicast, adresses réservées et mécanismes
IPv6 de transition sont refusés. Aucun proxy ambiant, cookie ou JWT Hub n’est
transmis. Les redirections avec Bearer ou RPC sont refusées ; les autres sauts
sont revalidés. Un Bearer externe facultatif est utilisé seulement pour la lecture.
HTML/scripts/images/styles externes ne sont jamais exécutés ou chargés par le
parcours ; l’aperçu emploie des contrôles texte, sans HTML actif.

Le choix de ne pas exécuter les outils MCP s’appuie aussi sur la
[spécification MCP : les annotations restent indicatives](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2025-06-18/schema.mdx).
L’isolation du PDF tient compte du
[coût mémoire documenté de l’extraction pypdf](https://github.com/py-pdf/pypdf/blob/main/docs/user/extract-text.md).

## Validation

- Suite complète finale, depuis le dépôt Codex : **248PASS,7SKIP en123,34s**.
  Les skips concernent les intégrations optionnelles ; leurs parcours utiles à
  cette livraison ont été exécutés séparément.
- Sélection finale sur SQLite et PostgreSQL isolé : **51PASS en28,77s**,
  comprenant les contrôles fonctionnels et les sondes de sécurité indépendantes.
- Sécurité indépendante : **31PASS en10,08s**, verdictPASS. SSRF, DNS rebinding,
  pin Host/SNI, absence de credentials ambiants, redirects, MCP, malformed inputs,
  révocations, délais, politiques privées et rollback complet.
- Deux parcours Chromium réels à390px : **2PASS en14,84s**. Vrai Hub SSO/Codex,
  import JSON et collage Markdown ; aperçu sans écriture, modification et exclusion
  de fiches, confirmation201, double clic et reprise sans doublon, contenu privé,
  affichage français, HTML échappé, absence de débordement. Verdict indépendantPASS.
- Vrai serveur SDK MCPv2 et HTTP loopback : liste/lecture de ressource JSON
  **1PASS en2,72s**. Seule la résolution réseau/TLS est remplacée par le routage
  loopback pour cette preuve de protocole ; les contrôles réseau ont leurs sondes.
- Connexion HTTPS publique épinglée vers example.org réussie depuis le poste puis
  le runtime de production :577octets HTML extraits en1section, sans écriture DB.
- PDF extrait dans l’image finale en réseau désactivé/read-only/utilisateur non
  privilégié ; pypdf6.21.2, sous-processus borné réellement opérationnel.
- Build frontend natif JS vérifié, compilation Python et `diff --check`PASS.

Les premiers rejeux ont révélé des défauts corrigés avant livraison : UUID sous
validation stricte, bouton d’import activé trop tôt, langue de lecture après import,
malformations JSON/MCP, multicast et délais des réponses vides. Un ancien test stdio
supposait le dépôt comme répertoire courant : relancé au bon endroit, il passe ;
la suite finale entière passe également. Les résultats bruts antérieurs restent
conservés pour distinguer les échecs initiaux du verdict final.

## Livraison du 2026-10-23

Code Codex`d29fe4a`, projet production`rpgplat`, configuration`.env.production`.
Seul Codex est recréé avec`--no-deps`. Aucun changement de grant, secret, modèle,
migration, sauvegarde ni push. Ancienne image conservée sous le tag
`rpgplat-codex:before-external-import-20261023` ; les données importées restent
lisibles par l’ancienne version (types et schéma inchangés).

Huit conteneurs sains et sept endpoints HTTPS200. Les huit fichiers runtime et
le JS public sont identiques aux sources commitées. Les quatre routes anonymes
répondent401, le Studio anonyme redirige303. Clé de signature, grants, comptes,
campagnes et adhésions inchangés. Schémas relus Hub0003/Codex7/Table6. Profil gratuit,
prix0, génération de médias/portraits désactivée conservés ; aucun appel fournisseur
ni import dans le compte production de Julien pour la recette.

Smoke :71PASS, exactement2FAIL historiques (`rpg-hub-init`, `rpg-codex-migrate`
absents), sans relancer les migrations pour recréer ces conteneurs. Exceptions
suivies par plateforme10 et conservées dans le verdict de livraison.

Preuves opérateur :`.local/releases/external-import-20261023/`, notamment snapshots
avant/après, comparaison, empreintes runtime, schémas, métadonnées Hub, profil
texte gratuit, logs tests/build/deploy/smoke et sondes d’image/HTTPS. La base
PostgreSQL de test était un conteneur dédié supprimé après les51tests. Les tests
ont aussi produit une base SSO locale vide, déplacée dans les preuves ignorées.

Guide détaillé : [rpg-codex/docs/external-import.md](../rpg-codex/docs/external-import.md).
Suivi : Codex15done. Audit final indépendant : **18/18 contrôles**, verdict
**PASS_WITH_DOCUMENTED_SMOKE_EXCEPTIONS** ; aucun nouveau défaut bloquant.
Le smoke brut reste FAIL avec ses deux exceptions historiques, sans requalification.
