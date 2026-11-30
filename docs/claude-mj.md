# Claude comme MJ — mise en service (lots 1–2)

Un membre branche **son propre abonnement Claude** sur la plateforme. La plateforme ne fournit ni ne partage aucun
abonnement. Source : CDC « Claude comme MJ IA » v1.0 (validé le 27/11/2026).

## Ce qui est livré

| Brique | Dépôt | Rôle |
|---|---|---|
| Option par membre, désactivée par défaut | rpg-hub | Profil → « Claude » (`/profile/claude`). La couper révoque toutes les connexions. |
| Serveur d'autorisation OAuth | rpg-hub | `/.well-known/oauth-authorization-server`, enregistrement dynamique `/oauth/register`, consentement `/oauth/claude/authorize`, jetons `/oauth/claude/token`, révocation `/oauth/claude/revoke`. PKCE S256 obligatoire, jetons opaques, accès 1 h, rafraîchissement à usage unique, connexion de 30 jours au plus. |
| Jeton personnel | rpg-hub | Pour Claude Code ou un client MCP sans navigateur : 1 à 30 jours, affiché une seule fois. |
| Introspection | rpg-hub | `POST /api/v1/claude/introspect`, réservée au client machine `gm-agents` (scope `hub:membership`). Renvoie les campagnes **courantes** du membre et son profil dans chacune. |
| Aide du joueur | rpg-hub | Activée par défaut ; le joueur la coupe pour lui, le MJ pour tous ou pour un joueur (page de la campagne). |
| Passerelle MCP unique | rpg-gm-agents | `https://gm-agents.<domaine>/claude/mcp`, outils `gm_*` (MJ principal ou assistant, vision MJ de sa campagne) et `player_*` (aide du joueur, vue joueur stricte). Aucun outil d'administration, aucun dé, aucune écriture. |
| Exposition HTTPS | rpg-platform | Traefik (TLS, HTTP redirigé vers HTTPS). Les routes humaines OAuth du hub sont limitées en débit. |

Les outils de jeu (attente d'événements, résumé, état courant) arrivent au lot 3, la supervision au lot 4, plusieurs
Claude MJ au lot 5, les consignes de démarrage et le guide joueur au lot 6. La recette du lot 7 (partie de démo,
automatique et manuelle) est dans `docs/recette-claude-mj.md`.

## Ouvrir la passerelle

1. Déployer les versions de rpg-hub (migration `0006`), rpg-gm-agents et rpg-platform qui contiennent ces lots.
2. Vérifier que le client machine `gm-agents` du hub a bien le grant `rpg-hub: hub:membership` (déjà requis par
   gm-agents pour contrôler les appartenances).
3. Dans `.env` : `GM_AGENTS_CLAUDE_PUBLIC_URL=https://gm-agents.<PLATFORM_DOMAIN>` (vide = passerelle fermée).
   `HUB_CLAUDE_REDIRECT_HOSTS` peut rester vide (`claude.ai,claude.com` par défaut).
   `GM_AGENTS_CODEX_PLAYER_VIEW=projection` : sans ce réglage, l'aide du joueur ne lit aucun lore (refus
   `player_view_unavailable`) ; relevé par la recette du lot 7 (`docs/recette-claude-mj.md`).
4. Redémarrer `rpg-hub` et `rpg-gm-agents`.
5. Contrôle sans compte : `curl -s https://gm-agents.<domaine>/.well-known/oauth-protected-resource/claude/mcp`
   doit désigner `https://hub.<domaine>` ; `curl -si -X POST https://gm-agents.<domaine>/claude/mcp` doit répondre `401`
   avec un en-tête `WWW-Authenticate` qui pointe vers ces métadonnées.

## Côté membre

1. Hub → « Claude » → **Activer « Claude comme MJ »**.
2. Application Claude → Réglages → Connecteurs → **Ajouter un connecteur personnalisé** → coller l'adresse affichée.
3. Se connecter au hub dans la fenêtre ouverte par Claude, lire ce qui est autorisé, **Autoriser**.
4. Révocation : bouton « Révoquer » sur la connexion, ou couper l'option (tout est révoqué).

## Sécurité

- Les jetons ne sont jamais stockés en clair (condensat SHA-256) ni journalisés.
- Chaque appel MCP est vérifié par le hub (cache de 5 s au plus, `GM_AGENTS_CLAUDE_INTROSPECTION_TTL_S`, 10 s maximum) : une
  révocation, une expiration, un compte désactivé ou une exclusion de campagne coupe l'accès au plus 5 s après.
- Un jeton de rafraîchissement ou un code d'autorisation rejoué coupe toute la connexion.
- L'échange de jetons compte les échecs par client enregistré, jamais par IP (les membres passent par les mêmes serveurs de Claude).
- Une campagne étrangère répond comme une campagne inexistante (`not_found`).
- Point de vigilance (CDC, lot 0) : relire les conditions d'utilisation de l'abonnement Claude sur l'usage automatisé
  avant d'ouvrir la passerelle aux membres.
