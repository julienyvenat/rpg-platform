# Étude : portraits des PNJ par Nano Banana (Gemini image), 28/12/2026

Tâche YVE-495, suite de YVE-461 (CDC « JDR 4.0 - CDC Identité visuelle et sonore des PNJ » v1.2). Décision de Julien
du 28/12 après le banc `banc-identite-gtx1080-2026-12-26.md` : les portraits SD 1.5 locaux sont de basse qualité, peu
réalistes, et la variante s'éloigne trop du personnage. Cette étude prépare le passage à un générateur payant. **Aucun
appel réel n'a été fait** : toute dépense attend l'accord de Julien.

## Ce que propose Google (tarifs officiels du 28/12/2026)

Source : pages `aistudio.google.com/docs/pricing` et `aistudio.google.com/docs/image-generation`, lues le 28/12. Prix
par image produite, en dollars. L'entrée est facturée à part : environ 0,2 centime par image de référence (variante),
négligeable pour le texte ; elle est comprise dans la réservation.
Aucun modèle image n'a d'offre gratuite par l'API.

| Modèle | Identifiant | 1K | 2K | 4K | Lot (Batch, 1K) | Images de référence |
|---|---|---|---|---|---|---|
| Nano Banana 3 | `gemini-nano-banana-3` | 0,0336 | 0,0504 | 0,113 | 0,0168 | jusqu'à 14 |
| Nano Banana 2.1 | `gemini-nano-banana-2.1` | 0,0336 | 0,0504 | 0,113 | 0,0168 | jusqu'à 14 |
| Nano Banana 2 Lite | `gemini-3.1-flash-lite-image` | 0,0336 | — | — | 0,0168 | non optimisé pour |
| Nano Banana 2 | `gemini-3.1-flash-image` | 0,067 | 0,101 | 0,151 | — | jusqu'à 14 |
| Nano Banana Pro | `gemini-3-pro-image` | 0,134 | 0,134 | 0,24 | — | jusqu'à 14 |

Nano Banana 2 Lite coûte autant que Nano Banana 3 mais Google le dit peu adapté aux images de référence : il est
écarté, la variante en dépend.

- **Cadrage buste** : le format 3:4 (portrait) est proposé par tous ; le cadrage se demande dans le texte (« head and
  shoulders portrait, full face visible, centered »). LivePortrait a besoin du visage entier : le banc le vérifiera.
- **Cohérence d'un même PNJ** : c'est le point fort annoncé de la famille. La variante (blessé, déguisé, capuche
  rouge…) se fait en **modifiant le portrait confirmé**, envoyé en image de référence, au lieu de relancer la même
  graine comme ComfyUI. C'est ce qui manquait au banc SD 1.5.
- **Filigrane** : toutes les images portent un filigrane SynthID invisible. Sans effet sur la table ni sur rembg.
- **Données** : le texte du portrait (description du PNJ, tirée de l'univers) part chez Google. Les conditions de l'offre
  payante de l'API Gemini excluent l'usage de ces données pour entraîner les modèles. Aucune information de partie ni de joueur n'est envoyée.
- **Mode lot (Batch)** : moitié prix, résultat en moins de 24 h. Il convient à la préparation de nuit, pas aux
  propositions immédiates du Studio ; à garder pour plus tard.

Les identifiants seront vérifiés au catalogue (`models.get`) avant le premier appel : un identifiant inconnu est
refusé, sans repli sur un autre modèle.

## Coût d'un univers type

Hypothèses du banc (`bench/gpu/gpubench/config.py`) : 30 PNJ nommés et 8 types de monstres parlants, soit
38 identités, 4 portraits proposés chacune (152 images). On ajoute 2 variantes par identité (76 images), puis 25 % de
marge pour les relances du créateur : **285 images environ**.

| Choix | Prix par image | Univers type (285 images) |
|---|---|---|
| Nano Banana 3, 1K | 0,0336 $ | **9,58 $** |
| Nano Banana 3, 2K | 0,0504 $ | 14,36 $ |
| Nano Banana Pro, 1K | 0,134 $ | 38,19 $ |
| Nano Banana 3, 1K en lot | 0,0168 $ | 4,79 $ |

Le portrait sert en vignette, en fiche et en jeton : 1K (environ 1 mégapixel en 3:4) suffit. **Proposition : Nano
Banana 3 en 1K**, Pro seulement si le banc montre un net écart de qualité.

## Banc avant tout développement

Avant de modifier rpg-media, un petit banc juge la qualité sur les deux PNJ du banc du 26/12 (nain ronchon, voleuse),
avec les mêmes descriptions :

- par PNJ : 4 portraits proposés + 2 variantes faites depuis le portrait n° 1 en référence, soit 12 images par modèle
  pour les deux PNJ ;
- modèles : Nano Banana 3 et Nano Banana Pro, en 1K, format 3:4 ;
- coût : 12 × 0,0336 + 12 × 0,134 = **2,01 $**, plafond du banc **3 €** (le script s'arrête avant de le dépasser) ;
- sortie : planche comparative avec les portraits SD 1.5 du 26/12, détourage rembg local, contrôle du visage entier
  par le détecteur de LivePortrait. Le jugement de qualité revient à Julien.

## Changement de la politique image de rpg-media (après le banc)

Aujourd'hui (`docs/image-providers.md`), seuls les modèles OpenRouter prouvés gratuits produisent des images réelles ;
`GeminiImageProvider` existe mais la politique refuse les adaptateurs payants, et il ne connaît ni prix ni image de
référence. Le changement reprend le modèle de l'option voix payante OpenAI (VOX-5) :

1. **Option de l'opérateur, éteinte par défaut** : `MEDIA_GEMINI_PORTRAITS_ENABLED=true` et `GEMINI_API_KEY`. Elle ne
   vaut que pour les portraits d'identité de la préparation d'univers (`type=portrait`, jeton de service
   `media:prepare`) ; scènes, cartes, battlemaps et portraits de personnages joueurs restent gratuits ou locaux.
   L'ordre du fournisseur `default` pour un portrait d'identité devient : Gemini si l'option est active, sinon l'ordre
   actuel : PC de calcul local, puis OpenRouter gratuit.
2. **Prix connu et réservé avant l'appel** (le prix maximum est mis de côté avant l'appel ; sans budget, rien ne
   part) : `cost_upper_bound` = prix public de l'image au format demandé + entrée,
   table de prix versionnée dans le code ; un modèle hors table est refusé (`cost_unknown`). Le worker réserve ce
   montant sur `MEDIA_BUDGET_EUR` (budget global partagé avec la voix payante, cumulatif) avant l'envoi, puis solde
   au coût calculé depuis les jetons de la réponse (`usageMetadata`). `MEDIA_USD_TO_EUR` est obligatoire ; valeur proposée `1`
   (majorant prudent).
3. **Plafond** : budget épuisé ⇒ refus `budget_exceeded`, sans repli payant ; le Studio propose alors le moteur
   local. Aucune relance automatique facturable après envoi (règle déjà en place).
4. **Variante depuis le portrait confirmé** (le portrait choisi est joint à la demande de variante) : `ImageRequest` reçoit `reference_asset_id` (portrait de la même
   identité, même univers, vérifié par rpg-media), envoyé en `inlineData`. Format 3:4 déclaré pour Gemini.
5. **Jeton détouré inchangé** : rembg reste sur le PC local (`/cutout`, YVE-461 lot 1) et s'applique au portrait
   payant comme au portrait local.
6. **Santé et journal** : chaque appel payant écrit modèle, coût réservé et coût réel au journal (jamais la clé) ; la
   page santé affiche le budget restant.

Lots prévus, après accord : banc (rpg-platform, `bench/`) ; option et réservation (rpg-media) ; variante par référence
(rpg-media puis rpg-codex, Studio) ; documentation de déploiement (`docs/deploiement/`, nouvelle clé et variables).

## Plafond proposé

- Banc : **3 €**.
- Production : `MEDIA_BUDGET_EUR=25` (le banc, un premier univers complet en Nano Banana 3 et la marge), relevé par
  Julien seul quand il le décide. Le budget est cumulatif : il ne se recharge pas chaque mois.
- Conseillé en plus côté Google : un plafond de dépense sur le projet de facturation de la clé.
