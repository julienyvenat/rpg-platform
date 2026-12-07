# Création des agents dans Paperclip

Les trois agents vivent dans l'**équipe Paperclip de Julien**, à côté des agents de développement (AGD-1). Une création
d'agent est une **embauche** : le Chief of Staff la soumet, Julien l'approuve. Aucun autre agent ne crée, ne modifie ou ne
supprime ces trois agents.

## Réglages

| Réglage | Agent de préprod | Agent de recette | Agent de rapport | Pourquoi |
|---|---|---|---|---|
| Nom | `Agent de préprod JDR` | `Agent de recette JDR` | `Agent de rapport JDR` | |
| Rôle Paperclip | `devops` | `qa` | `general` | |
| Rattachement (`reportsTo`) | Chief of Staff | Chief of Staff | Chief of Staff | Hors de la chaîne des agents de développement : un agent de développement ne peut pas proposer de secret pour eux |
| Adaptateur | `claude_local` | `claude_local` | `claude_local` | Le même que l'équipe |
| Modèle | `claude-sonnet-5-5`, effort `medium` | `claude-sonnet-5-5`, effort `medium` | `claude-sonnet-5-5`, effort `medium` | Suivre une procédure à la lettre et rédiger clairement ; Opus n'apporte rien ici |
| Minuteur (`heartbeat.enabled`) | non | non | non | Réveillés seulement par l'assignation d'un passage |
| Réveil sur demande | oui | oui | oui | |
| Exécutions simultanées | 1 | 1 | 1 | Une seule préprod : deux passages en même temps la casseraient |
| Budget mensuel | 10 $ | 15 $ | 5 $ | Coût des sessions de l'agent ; la recette Claude API a ses propres plafonds (voir [accès](acces.md#clé-claude-api)) |

Le modèle se vérifie avant l'embauche : `GET /api/companies/{companyId}/adapters/claude_local/models` doit lister
`claude-sonnet-5-5`. S'il a été retiré, prendre le Sonnet le plus récent et corriger cette page et `embauche/*.json`.

## Skills Claude Code

| Skill | Préprod | Recette | Rapport | Rôle |
|---|---|---|---|---|
| `paperclip` | oui | oui | oui | Lire le passage, commenter (journal), réassigner, notifier |
| `verification-before-completion` | oui | oui | oui | Ne rien déclarer réussi sans la sortie de la commande |
| `systematic-debugging` | non | oui | non | Décrire précisément un échec de checklist (sans le corriger) |

Ne **pas** leur donner `rpg-platform-dev` ni `test-driven-development` : ces skills apprennent à écrire du code, ouvrir des
PR et fusionner, ce que ces agents n'ont pas le droit de faire. Les procédures restent dans `docs/deploiement/` (AGD-2) : la
consigne de chaque agent y renvoie au lieu de les recopier, pour que l'outil puisse changer sans perdre la documentation.

## Fichiers d'embauche

Un fichier par agent dans [`embauche/`](embauche/) : [`preprod.json`](embauche/preprod.json),
[`recette.json`](embauche/recette.json), [`rapport.json`](embauche/rapport.json). Ils contiennent tout sauf le texte des
consignes, qui vient de [`consignes/`](consignes/), le rattachement et l'adresse du NAS, propres à l'instance. Aucun secret
n'y figure.

Les clés de `desiredSkills` sont celles de la bibliothèque de skills de la société au 01/12/2026
(`GET /api/companies/{companyId}/skills`). Dans une nouvelle société, installer d'abord ces trois skills dans la
bibliothèque, puis remplacer les clés dans les fichiers.

## Soumettre l'embauche (Chief of Staff)

Pour chaque agent (`preprod`, `recette`, `rapport`), depuis un clone de `rpg-platform` à jour :

```bash
PAPERCLIP_API_BASE="${PAPERCLIP_API_URL%/}"; PAPERCLIP_API_BASE="${PAPERCLIP_API_BASE%/api}"
AGENT=preprod
CHIEF=<id de l'agent Chief of Staff>
NAS=<adresse du NAS joignable en SSH depuis Paperclip, ex. 192.168.0.4>
HOTE="<clé d'hôte affichée par install.sh, ex. ssh-ed25519 AAAA…>"
PREPROD=<dossier de la préprod sur le NAS, ex. /home/julieny/rpg-platform-preprod>
PRODUCTION=<dossier de production sur le NAS, ex. /home/julieny/rpg-platform>
python3 - "$AGENT" "$CHIEF" "$NAS" "$HOTE" "$PREPROD" "$PRODUCTION" > /tmp/embauche.json <<'PY'
import json, sys
agent, chief, nas, hote, preprod, production = sys.argv[1:7]
base = 'docs/deploiement/agents/'
hire = json.load(open(f'{base}embauche/{agent}.json'))
hire['reportsTo'] = chief
consigne = open(f'{base}consignes/{agent}.md').read().replace('<NAS>', nas).replace('<CLE_HOTE_NAS>', hote)
consigne = consigne.replace('<PREPROD>', preprod).replace('<PRODUCTION>', production)
hire['instructionsBundle'] = {'entryFile': 'AGENTS.md', 'files': {'AGENTS.md': consigne}}
print(json.dumps(hire, ensure_ascii=False))
PY
curl -s -w '\n%{http_code}\n' -X POST -H "Authorization: Bearer $PAPERCLIP_API_KEY" -H "Content-Type: application/json" \
  --data-binary @/tmp/embauche.json "$PAPERCLIP_API_BASE/api/companies/$PAPERCLIP_COMPANY_ID/agent-hires"
```

Attendu : `201` avec `{ "agent": { "status": "pending_approval", … }, "approval": { … } }`. Ne pas renvoyer la demande
après un succès ; après une réponse incertaine, lister les agents de la société avant de réessayer.

## Approuver (Julien)

1. Ouvrir l'approbation `hire_agent` de chaque agent dans Paperclip.
2. Vérifier avant d'accepter : nom, modèle, skills (tableau ci-dessus), minuteur **désactivé**, exécutions simultanées
   **1**, consignes = fichier de `consignes/` sans modification.
3. Approuver. Attendu : l'agent passe à `idle`.

## Lier les secrets

Une fois les agents approuvés, lier les secrets décrits dans [Accès et révocation](acces.md#secrets-paperclip), **un agent
à la fois**, puis vérifier depuis une exécution de chaque agent (`GET /api/agents/me/secrets`) qu'il ne voit que les
siens. Le [test de bon fonctionnement](test-de-bon-fonctionnement.md) le contrôle aussi.

## Modifier ou retirer un agent

- **Changer une consigne** : modifier le fichier de `consignes/` par une PR sur `rpg-platform`, puis recopier le texte
  dans l'agent (Paperclip, onglet Instructions). Jamais l'inverse : la source est ce dépôt.
- **Suspendre** : mettre l'agent en pause dans Paperclip. Aucun passage ne démarre ; les passages en cours restent
  assignés.
- **Retirer** : révoquer d'abord ses accès ([révocation](acces.md#révoquer)), puis supprimer l'agent.
