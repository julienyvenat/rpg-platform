"""VRAI service rpg-gm-agents de la recette, lancé avec le Python de rpg-gm-agents. Argument : port.

Configuration de production lue dans l'environnement (`build_services()`, MCP HTTP des services, jetons du hub), avec
le fournisseur factice réactif (`LLM_PROVIDER=fake`). Deux ajouts pour la recette, pilotés par stdin (une commande JSON
par ligne, une réponse JSON) :
  {"op": "think", "seconds": 20}  -> la prochaine requête au modèle attend ce temps (réflexion simulée, CDC §13)
  {"op": "calls"}  -> {"llm": requêtes au modèle, "http": requêtes HTTP reçues}
  {"op": "prompted", "text": "..."}  -> {"count": requêtes au modèle dont un message contient ce texte}
  {"op": "prompts", "schema": "PlayerRecap"}  -> {"prompts": messages de chaque requête à sortie structurée de ce titre}
  {"op": "studio_script", "items": [...]}  -> l'IA du MEMBRE dans le Studio (lot 7 de l'univers par chat) répond selon ce
      script (éléments du FakeProvider : texte, ou {"tool_calls": [{"tool", "arguments"}]}) au lieu d'appeler son fournisseur
  {"op": "studio_keys"}  -> {"keys": [[fournisseur, clé]] reçus du Studio}, pour vérifier que c'est la clé du membre
  {"op": "silent", "calls": 2}  -> les 2 prochaines requêtes au modèle (fournisseur du serveur ou clé d'un membre) ne
      répondent jamais : fournisseur muet, que la vigie du tour abandonne (recette des messages d'erreur guidés) ;
      `calls: 0` rétablit les réponses ; sans `calls`, rend seulement {"left": requêtes muettes restantes}
  {"op": "role_prompts", "role": "narrator"}  -> {"prompts": messages de chaque requête de ce rôle, dans l'ordre}
  {"op": "script", "role": "arbiter", "items": [...]}  -> les prochaines requêtes de ce rôle (`router`, `arbiter`,
      `narrator`…) reçoivent ces réponses, une chacune (éléments du FakeProvider), avant de revenir au fournisseur réactif :
      un tour de combat avec de vrais jets et effets, ou une narration qui cite un PNJ mort (recette des garde-fous) ;
      `$roll0`, `$roll1`… y deviennent les identifiants des jets que la requête a reçus (dés de la table)
"""
import asyncio
import json
import os
import re
import sys
import threading
import time

import uvicorn
from rpg_gm_agents.api.app import create_app
from rpg_gm_agents.llm.fake import FakeProvider
from rpg_gm_agents.services import build_services

svc = build_services()
if os.environ.get("RECETTE_FOURNISSEUR_SIMULE") == "1":
    from rpg_gm_agents.llm.reactive import ReactiveFakeProvider

    # Recette des fournisseurs d'IA sans clé (--simule) : réservation, plafonds, relève et passage de main sont ceux de
    # production ; seul l'appel au modèle avec la clé déchiffrée du membre est remplacé par le faux fournisseur réactif.
    svc.llm.router.factory = lambda kind, key, settings, http: muted(ReactiveFakeProvider())
provider = svc.llm.provider
complete, pending, scripted, silent = provider.complete, {"seconds": 0.0}, {}, {"calls": 0}


async def hush():
    """Fournisseur muet : la requête ne reçoit jamais de réponse (la vigie du tour l'abandonne, puis l'annule)."""
    if silent["calls"] > 0:
        silent["calls"] -= 1
        await asyncio.Event().wait()


def muted(member):
    answer = member.complete

    async def complete_member(request):
        await hush()
        return await answer(request)
    member.complete = complete_member
    return member


async def thinking(request):
    await hush()
    seconds, pending["seconds"] = pending["seconds"], 0.0
    await asyncio.sleep(seconds)
    queue = scripted.get(request.role)
    if queue:
        provider.requests.append(request)  # comptée et relue comme une requête du fournisseur réactif
        rolls = re.findall(r'"roll_id": ?"([^"]+)"', "\n".join(str(m.content or "") for m in request.messages))
        item = json.dumps(queue.pop(0))
        for index, roll in enumerate(rolls):
            item = item.replace(f"$roll{index}", roll)
        return await FakeProvider([json.loads(item)]).complete(request)
    return await complete(request)

provider.complete = thinking
studio_keys = []


def studio(items):
    def make(name, key):
        studio_keys.append([name, key])
        return FakeProvider(list(items))
    return make


class Counted:
    def __init__(self, app):
        self.app, self.http = app, 0

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            self.http += 1
        await self.app(scope, receive, send)


app = Counted(create_app(svc))
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", access_log=False))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.02)
print(json.dumps({"ready": True, "provider": provider.name}), flush=True)
for line in sys.stdin:
    command = json.loads(line)
    if command["op"] == "think":
        pending["seconds"] = float(command["seconds"])
        out = {"ok": True}
    elif command["op"] == "calls":
        out = {"llm": len(provider.requests), "http": app.http}
    elif command["op"] == "prompted":
        out = {"count": sum(any(command["text"] in str(message.content) for message in request.messages)
                            for request in provider.requests)}
    elif command["op"] == "prompts":
        out = {"prompts": ["\n".join(str(message.content or "") for message in request.messages)
                           for request in provider.requests
                           if (request.response_schema or {}).get("title") == command["schema"]]}
    elif command["op"] == "studio_script":
        svc.studio_assistant.provider_factory = studio(command["items"])
        out = {"ok": True}
    elif command["op"] == "role_prompts":
        out = {"prompts": ["\n".join(str(message.content or "") for message in request.messages)
                           for request in provider.requests if request.role == command["role"]]}
    elif command["op"] == "script":
        scripted.setdefault(command["role"], []).extend(command["items"])
        out = {"ok": True}
    elif command["op"] == "silent":
        if "calls" in command:
            silent["calls"] = int(command["calls"])
        out = {"left": silent["calls"]}
    elif command["op"] == "studio_keys":
        out = {"keys": studio_keys}
    else:
        out = {"error": "unknown op"}
    print(json.dumps(out), flush=True)
