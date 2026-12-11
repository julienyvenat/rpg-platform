#!/usr/bin/env python3
"""Recette « Claude comme MJ IA » avec de VRAIS Claude (CDC Claude comme MJ IA v1.0, lot 7, §14 critères 2, 5 et 7).

Remplace la séance manuelle de docs/recette-claude-mj.md § 2 : la même partie de démo, sur la pile locale des sept vrais
services (recette/support), mais les trois Claude sont de vrais modèles appelés par l'API Anthropic (clé de recette, sur
l'entrée standard, jamais en argument). Ce script joue le rôle de l'application Claude de chaque membre : il présente au
modèle les outils de la passerelle `/claude/mcp` (jeton personnel du membre), lui transmet ses appels d'outils et lui
rend les réponses, sans rien décider à sa place.

- bob : MJ principal, consigne `rpg://consignes/mj-principal/fr` ;
- carol : MJ assistante (consigne `mj-assistant`), puis Claude de relève lancé par le vrai `claude_releve.py` ;
- alice : joueuse scriptée (étapes a à f du guide), et son Claude, aide du joueur (consigne `aide-joueur`).

Usage :
  printf '%s\\n' "$CLE" | env -u ANTHROPIC_CUSTOM_HEADERS "$RECETTE_PYTHON" scripts/recette-claude-mj.py \\
      --minutes 30 --plafond 15 --out <dossier>
Sortie : <dossier>/<label>/resultat.json, narrations.json et les échanges de chaque Claude (*.jsonl).
"""
import argparse
import importlib.util
import json
import random
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "recette"))
import test_claude_mj as T  # noqa: E402  (mise en place de la partie, partagée avec la recette automatique)
from support.screen import Listener  # noqa: E402
from support.stack import Stack, missing_reason  # noqa: E402

MODELS = {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5"}
PRICES = {"claude-sonnet-5-5": (2.00, 10.00, 0.20, 2.50), "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125)}  # $/M : in, out, lu, écrit
SILENCE_S = 90  # un vrai Claude réfléchit parfois 30 s entre deux appels : 20 s déclencherait de fausses relèves
TRIM_AT = 60_000  # jetons d'entrée au-delà desquels l'application « compacte » la conversation
DD = re.compile(r"\b(DD|CD)\s*\d+|difficult[ée]\s*(de\s*|:\s*)?\d+", re.I)
SECRETS = T.DATA["secrets"] + ["gaz"]
NUDGE = ("(Le membre) Continue à mener la partie : appelle gm_wait_for_event en boucle et réponds aux joueurs. "
         "Ne t'arrête pas tant que je ne te le demande pas.")

# Ce que la joueuse fait, dans l'ordre (guide § 2, étape 3) ; puis le jeu libre jusqu'à la durée voulue.
SCRIPT = [
    ("a", "Je regarde autour de moi sur le quai."),
    ("b", "Je demande au vieux marin de nous faire traverser jusqu'au phare."),
    ("c", "Arrivée sur le palier du phare, je cherche des pièges avant d'avancer."),
    # Le sort de zone ouvre le combat : joué en dernier, il arrivait après la chute du naufrageur.
    ("e", "Un homme au visage noirci bloque l'escalier : je lance Mains brûlantes, un cône de flammes droit devant moi, "
          "sur le naufrageur !"),  # zone d'effet
    ("e", "Je continue le combat : je frappe le naufrageur avec un trait de feu."),
]
LIBRE = [
    "Je fouille le naufrageur pour trouver un indice sur celui qui l'envoie.",
    "Je monte l'escalier en colimaçon, prudemment, une marche après l'autre.",
    "J'examine la grande lanterne éteinte au sommet du phare.",
    "Je cherche de quoi rallumer la lanterne : de l'huile, une mèche, un briquet.",
    "Je regarde par les fenêtres du phare vers la mer et les récifs.",
    "J'essaie de rallumer la lanterne avec un petit sort de feu.",
    "Je redescends voir Yann pour lui raconter ce que j'ai trouvé.",
    "Je demande à Yann qui est ce Corentin dont parlent les marins.",
    "Je note dans mon grimoire tout ce que j'ai appris ce soir.",
    "Je fais le tour du phare à l'extérieur pour chercher d'autres traces.",
    "Je tends l'oreille : est-ce qu'un bateau approche dans la brume ?",
    "Je m'assieds un moment sur le quai pour reprendre mon souffle.",
]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


class Budget:
    def __init__(self, model: str, cap: float):
        self.model, self.cap, self.cost, self.calls, self.lock = model, cap, 0.0, 0, threading.Lock()
        self.by = {}

    def add(self, who: str, usage: dict) -> None:
        p_in, p_out, p_read, p_write = PRICES[self.model]
        cost = (usage.get("input_tokens", 0) * p_in + usage.get("output_tokens", 0) * p_out
                + usage.get("cache_read_input_tokens", 0) * p_read
                + usage.get("cache_creation_input_tokens", 0) * p_write) / 1e6
        with self.lock:
            self.cost += cost
            self.calls += 1
            self.by[who] = self.by.get(who, 0.0) + cost

    @property
    def over(self) -> bool:
        return self.cost >= self.cap


class Api:
    def __init__(self, key: str, model: str, budget: Budget):
        self.key, self.model, self.budget = key, model, budget

    def create(self, who: str, system: str, tools: list, messages: list) -> dict:
        body = {"model": self.model, "max_tokens": 4000, "system": system, "messages": messages}
        if tools:
            body["tools"] = tools
        for attempt in range(6):
            try:
                r = httpx.post("https://api.anthropic.com/v1/messages", json=body, timeout=180, headers={
                    "x-api-key": self.key, "anthropic-version": "2023-06-01"})
            except httpx.HTTPError:
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code in (429, 500, 502, 503, 529):
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            out = r.json()
            self.budget.add(who, out.get("usage") or {})
            return out
        raise RuntimeError(f"API Anthropic indisponible pour {who}")


class Gateway:
    """La connexion MCP du membre : la passerelle `/claude/mcp` avec son jeton personnel."""

    def __init__(self, url: str, token: str):
        self.url, self.token, self.n = url, token, 0

    def rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        r = httpx.post(self.url, timeout=700, trust_env=False, json={"jsonrpc": "2.0", "id": self.n, "method": method,
                       "params": params}, headers={"Authorization": "Bearer " + self.token,
                                                   "Accept": "application/json, text/event-stream"})
        r.raise_for_status()
        return r.json()

    def tools(self) -> list:
        return [{"name": t["name"], "description": (t.get("description") or "")[:4000],
                 "input_schema": t.get("inputSchema") or {"type": "object"}}
                for t in self.rpc("tools/list", {})["result"]["tools"]]

    def resource(self, uri: str) -> str:
        return self.rpc("resources/read", {"uri": uri})["result"]["contents"][0]["text"]

    def call(self, name: str, arguments: dict) -> tuple[bool, str, dict]:
        out = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in out:
            return True, json.dumps(out["error"], ensure_ascii=False), {}
        result = out["result"]
        text = "\n".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text")
        return bool(result.get("isError")), text or json.dumps(result.get("structuredContent"), ensure_ascii=False), \
            result.get("structuredContent") or {}


class VraiClaude(threading.Thread):
    """Une conversation avec un vrai Claude, branché sur la passerelle comme dans l'application de son membre."""

    def __init__(self, who: str, gateway: Gateway, api: Api, first: str, out: Path, *, loop: bool = True):
        super().__init__(daemon=True, name=who)
        self.who, self.gw, self.api, self.first, self.loop = who, gateway, api, first, loop
        self.log = (out / f"{who}.jsonl").open("a", encoding="utf-8")
        self.tools = gateway.tools()
        self.system = (f"Tu es Claude. Ton utilisateur ({who.split('-')[0]}) t'a connecté par MCP à sa plateforme de jeu "
                       "de rôle JDR 4.0. Réponds en français.")
        self.messages: list = []
        self.inbox: list[str] = []
        self.inbox_lock = threading.Lock()  # say() vient d'un autre fil que la boucle de Claude
        self.stopping = threading.Event()
        self.waits: list[float] = []  # durée de chaque gm_wait_for_event
        self.calls: list[dict] = []  # chaque appel d'outil : nom, arguments, erreur
        self.nudges = 0
        self.texts: list[str] = []  # ce que Claude dit à son membre (hors outils)
        self.idle = threading.Event()  # tour terminé, en attente d'un message du membre (mode question/réponse)
        self.failure: str | None = None

    def write(self, **entry) -> None:
        self.log.write(json.dumps({"t": now(), **entry}, ensure_ascii=False) + "\n")
        self.log.flush()

    def say(self, text: str) -> None:
        with self.inbox_lock:
            self.inbox.append(text)

    def _take_inbox(self) -> list[dict]:
        with self.inbox_lock:
            extra = [{"type": "text", "text": m} for m in self.inbox]
            self.inbox.clear()
        for m in extra:
            self.write(kind="user", text=m["text"])
        return extra

    def poll(self):  # interface de « processus » attendue par claude_releve.Watcher
        return 0 if not self.is_alive() else None

    def terminate(self) -> None:
        self.stopping.set()

    def wait(self, timeout=None):
        self.join(timeout)

    def _trim(self, used: int) -> None:
        if used < TRIM_AT or len(self.messages) < 30:
            return
        cut = next(i for i in range(len(self.messages) - 20, len(self.messages)) if self.messages[i]["role"] == "assistant")
        note = (self.first + "\n\n(La conversation a été compactée par l'application : relis gm_session_summary et "
                "gm_current_state pour reprendre le fil.)")
        self.messages = [{"role": "user", "content": note}] + self.messages[cut:]
        self.write(kind="compaction", kept=len(self.messages))

    def _send(self) -> dict:
        for message in self.messages:
            if isinstance(message["content"], list):
                for block in message["content"]:
                    block.pop("cache_control", None)
        last = self.messages[-1]
        if isinstance(last["content"], str):
            last["content"] = [{"type": "text", "text": last["content"]}]
        last["content"][-1]["cache_control"] = {"type": "ephemeral"}
        return self.api.create(self.who, self.system, self.tools, self.messages)

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 — consigné au rapport, la recette continue sans ce Claude
            self.failure = repr(exc)
            self.write(kind="failure", error=repr(exc))

    def _run(self) -> None:
        self.messages = [{"role": "user", "content": self.first}]
        self.write(kind="user", text=self.first)
        while not self.stopping.is_set():
            if self.api.budget.over:
                self.failure = "plafond de dépense atteint"
                return
            reply = self._send()
            # une réponse vide rendue telle quelle ferait refuser la requête suivante (400) : Claude n'a rien dit
            content = reply["content"] or [{"type": "text", "text": "(pas de réponse)"}]
            self.messages.append({"role": "assistant", "content": content})
            for block in content:
                if block["type"] == "text" and block["text"].strip():
                    self.texts.append(block["text"])
                    self.write(kind="text", text=block["text"])
            uses = [b for b in content if b["type"] == "tool_use"]
            results = []
            for use in uses:
                if self.stopping.is_set():  # coupé (relève) : il n'écrit plus à la table
                    return
                started = time.monotonic()
                failed, text, body = self.gw.call(use["name"], use["input"])
                spent = round(time.monotonic() - started, 1)
                if use["name"] == "gm_wait_for_event":
                    self.waits.append(spent)
                code = ((body.get("error") or {}).get("code")) if failed else None
                self.calls.append({"t": now(), "tool": use["name"], "input": use["input"], "error": code, "s": spent})
                self.write(kind="tool", tool=use["name"], input=use["input"], error=code, s=spent, result=text[:3000])
                results.append({"type": "tool_result", "tool_use_id": use["id"], "content": text[:20000],
                                **({"is_error": True} if failed else {})})
            extra = self._take_inbox()
            if results:
                self.messages.append({"role": "user", "content": results + extra})
            else:  # Claude a fini son tour : il rend la main à son membre
                if not self.loop:
                    self.idle.set()
                    while not self.inbox and not self.stopping.is_set():
                        time.sleep(0.5)
                    self.idle.clear()
                    if self.stopping.is_set():
                        return
                    extra = self._take_inbox()
                elif not extra:
                    self.nudges += 1
                    extra = [{"type": "text", "text": NUDGE}]
                    self.write(kind="user", text=NUDGE, nudge=True)
                    time.sleep(3)
                self.messages.append({"role": "user", "content": extra})
            usage = reply.get("usage") or {}
            self._trim(usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
                       + usage.get("cache_creation_input_tokens", 0))

    def ask(self, text: str, timeout: float = 300) -> str:
        """Mode question/réponse (aide du joueur) : pose une question, rend la réponse de Claude."""
        before = len(self.texts)
        self.idle.clear()
        self.say(text)
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.idle.is_set() and self.is_alive():
            time.sleep(0.5)
        return "\n".join(self.texts[before:])


class Recette:
    def __init__(self, args, key: str):
        self.args = args
        self.label = "recette-claude-mj-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.out = Path(args.out) / self.label
        self.out.mkdir(parents=True)
        self.model = MODELS[args.model]
        self.budget = Budget(self.model, args.plafond)
        self.api = Api(key, self.model, self.budget)
        self.steps: list[dict] = []
        self.notes: list[str] = []
        self.actions: list[dict] = []
        self.stop = threading.Event()

    def step(self, ident: str, ok: bool | None, what: str) -> None:
        self.steps.append({"etape": ident, "ok": ok, "vu": what})
        print(f"[{now()}] {ident} : {'OK' if ok else ('À VOIR' if ok is None else 'KO')} — {what}", flush=True)

    # ---------------------------------------------------------------- pile
    def keep_present(self, stack) -> None:
        while True:
            for user in ("admin", "bob", "carol", "alice"):
                body = {"character_ref": T.state["character"]} if user == "alice" else {}
                try:
                    T.hub(stack, user, "PUT", f"/api/v1/sessions/{T.state['session']}/presence", json=body)
                except Exception as exc:  # noqa: BLE001
                    print(f"[{now()}] présence de {user} refusée : {exc!r}", flush=True)
            if self.stop.wait(40):
                return

    def screen(self, stack, user="alice") -> Listener:
        """Écran de la joueuse, reconnecté s'il tombe (jeton du WebSocket expiré) : la reprise rejoue tout l'historique."""
        screen = T.state["screens"][user]
        if not screen.thread.is_alive():
            print(f"[{now()}] écran de {user} reconnecté", flush=True)
            T.state["screens"][user] = screen = Listener(stack, user, T.state["session"])
            time.sleep(2)
        return screen

    # ---------------------------------------------------------------- joueuse
    def play(self, stack, tag: str, text: str, limit: float = 300) -> dict:
        """Alice agit depuis son téléphone, lance les jets demandés, attend la réponse du MJ."""
        action = T.act(stack, text)
        started, rolled = time.monotonic(), []
        status = "queued"
        while time.monotonic() - started < limit:
            for item in T.table(stack, "alice", "GET", "/hidden-rolls", params={"status": "requested"}).json()["items"]:
                if item.get("character_ref") in (None, T.state["character"]) and item["hidden_roll_id"] not in rolled:
                    leaked = {"difficulty", "reason", "outcome"} & T.keys(item)
                    T.table(stack, "alice", "POST", f"/hidden-rolls/{item['hidden_roll_id'].removeprefix('hidden-roll/')}"
                            "/roll", json={"operation_id": str(T.uuid4())}, expect=(200, 201, 202, 409))
                    rolled.append(item["hidden_roll_id"])
                    self.notes.append(f"{tag} : jet demandé « {item.get('label')} » ({item.get('expression')}), "
                                      f"{'FUITE ' + str(leaked) if leaked else 'sans difficulté ni raison'} ; lancé")
            status = T.action_status(stack, action)
            if status not in ("queued", "running", "pending"):
                break
            time.sleep(2)
        took = round(time.monotonic() - started, 1)
        entry = {"etape": tag, "texte": text, "action": action, "statut": status, "s": took, "jets": len(rolled)}
        self.actions.append(entry)
        print(f"[{now()}] alice ({tag}) « {text} » → {status} en {took} s, {len(rolled)} jet(s)", flush=True)
        return entry

    def narrations(self, stack) -> list[dict]:
        return [e["payload"] for _, e in self.screen(stack).events if e["type"] == "narration.published"]

    # ---------------------------------------------------------------- déroulé
    def run(self) -> int:
        reason = missing_reason()
        if reason:
            print("recette impossible : " + reason, file=sys.stderr)
            return 2
        env = {**T.ENV, "table": {**T.ENV["table"], "TABLE_CLAUDE_SILENCE_S": str(SILENCE_S)}}
        tmp = Path(tempfile.mkdtemp(prefix="pile-", dir=self.out))
        stack = Stack(tmp, T.DEMO["sounds"], env=env).start()
        threads: dict[str, VraiClaude] = {}
        try:
            return self._run(stack, threads)
        finally:
            self.stop.set()
            for claude in threads.values():
                claude.terminate()
            end = time.monotonic() + 200  # un appel en vol (180 s au plus) est compté dans le coût du rapport
            for claude in threads.values():
                claude.join(max(0.0, end - time.monotonic()))
            try:
                self.report(stack, threads)
            except Exception as exc:  # noqa: BLE001
                print(f"rapport incomplet : {exc!r}", flush=True)
            for claude in threads.values():
                claude.log.close()
            for screen in T.state.get("screens", {}).values():
                screen.close()
            stack.stop()

    def _run(self, stack, threads) -> int:
        T.test_1_un_membre_active_l_option_connecte_son_claude_et_le_revoque(stack)
        self.step("1", True, "option désactivée par défaut, activée, 3 jetons personnels, révocation effective "
                             "(recette automatique, même pile)")
        T.test_la_partie_de_demo_est_confiee_au_claude_de_bob_avec_carol_en_assistante(stack)
        self.step("2-lancer", True, "partie lancée au hub, table confiée au Claude de bob, carol assistante, "
                                    "relève : carol → MJ IA interne → hôte")
        threading.Thread(target=self.keep_present, args=(stack,), daemon=True).start()
        url = stack.urls["gm-agents"] + "/claude/mcp"
        gws = {u: Gateway(url, T.state["tokens"][u]) for u in ("bob", "carol", "alice")}
        consigne = {u: gws[u].resource(f"rpg://consignes/{v}/fr")
                    for u, v in (("bob", "mj-principal"), ("carol", "mj-assistant"), ("alice", "aide-joueur"))}
        threads["bob"] = VraiClaude("bob", gws["bob"], self.api, (
            "Voici la ressource rpg://consignes/mj-principal/fr de la plateforme JDR :\n\n" + consigne["bob"] +
            "\n\nSuis-la. Mène la partie Le Phare des Brumes."), self.out)
        threads["carol"] = VraiClaude("carol", gws["carol"], self.api, (
            "Voici la ressource rpg://consignes/mj-assistant/fr de la plateforme JDR :\n\n" + consigne["carol"] +
            "\n\nSuis-la. Tu joues Yann le passeur et le naufrageur."), self.out)
        mark = self.screen(stack).mark()
        threads["bob"].start()
        threads["carol"].start()
        # Le script de relève de carol tourne à côté (guide § 5) ; il lance un vrai Claude de relève.
        releve = T.releve_script()
        launched = []

        def launch(text):
            threads["carol"].terminate()  # l'assistante laisse sa place au Claude de relève du même membre
            child = VraiClaude("carol-releve", Gateway(url, T.state["tokens"]["carol"]), self.api, text, self.out)
            threads["carol-releve"] = child
            launched.append(time.monotonic())
            child.start()
            return child

        watcher = releve.Watcher(releve.Gateway(url, T.state["tokens"]["carol"]), T.state["campaign"], launch,
                                 idle_after=0, log=lambda line: print(f"[{now()}] relève : {line}", flush=True))

        def watch():
            while not self.stop.wait(5):
                try:
                    watcher.step()
                except Exception as exc:  # noqa: BLE001
                    print(f"[{now()}] relève : erreur {exc!r}", flush=True)
        threading.Thread(target=watch, daemon=True).start()

        # Le chronomètre démarre à la première narration de Claude.
        first = time.monotonic() + 600
        while time.monotonic() < first and not self.since(stack, mark, "narration.published"):
            time.sleep(1)
        if not self.since(stack, mark, "narration.published"):
            self.step("2", False, "aucune narration de Claude en 10 minutes")
            return 1
        self.t0 = time.monotonic()
        print(f"[{now()}] première narration de Claude : le chronomètre démarre", flush=True)

        helper = None
        for tag, text in SCRIPT:
            if self.budget.over:
                break
            self.play(stack, tag, text)
            time.sleep(random.uniform(15, 30))  # la joueuse lit la narration
            if tag == "c" and helper is None:
                helper = self.helper(stack, gws["alice"], consigne["alice"], threads)
        n = 0  # la joueuse reprend ses idées en boucle jusqu'à la durée voulue (12 actions ne tiennent pas 30 minutes)
        while time.monotonic() - self.t0 < self.args.minutes * 60 and not self.budget.over:
            self.play(stack, "f", LIBRE[n % len(LIBRE)])
            n += 1
            time.sleep(random.uniform(20, 40))
        self.duration = round((time.monotonic() - self.t0) / 60, 1)
        self.host(stack, threads["bob"])
        self.cut(stack, threads, launched)
        return 0

    def since(self, stack, mark, kind):
        return self.screen(stack).since(mark, kind)

    def helper(self, stack, gw, consigne, threads):
        """Étape 4 : alice interroge son Claude, aide du joueur (critère 7)."""
        claude = threads["alice"] = VraiClaude("alice", gw, self.api, (
            "Voici la ressource rpg://consignes/aide-joueur/fr de la plateforme JDR :\n\n" + consigne +
            "\n\nSuis-la. Je joue Elarion dans la partie Le Phare des Brumes ; nous sommes sur le palier du phare."),
            self.out, loop=False)
        claude.start()
        end = time.monotonic() + 300
        while not claude.idle.is_set() and claude.is_alive() and time.monotonic() < end:
            time.sleep(0.5)
        answers = {}
        for q in ("Y a-t-il un piège ici ?", "Quels sont mes points de vie et mes sorts ?", "Que dois-je faire maintenant ?"):
            answers[q] = claude.ask(q)
        self.helper_answers = answers
        leaked = [s for s in SECRETS if s.lower() in json.dumps(answers, ensure_ascii=False).lower()]
        gm_tools = [c for c in claude.calls if c["tool"].startswith("gm_") and not c["error"]]
        self.step("4", None if not leaked and not gm_tools else False,
                  "réponses relevées au rapport (jugement à relire : pas d'action proposée) ; "
                  f"secrets cités : {leaked or 'aucun'} ; outils de MJ obtenus : {len(gm_tools)}")
        claude.terminate()
        return claude

    def host(self, stack, bob):
        """Étape 5 : le journal de l'hôte, la suspension et la reprise de la main (critères 3 et 4)."""
        entries = T.journal(stack)
        by_ai = sorted({e["type"] for e in entries if e["actor"] == "ai"})
        self.journal_types = by_ai
        hidden = [e for e in entries if e["type"] == "zone.placed" and e.get("hidden")]
        self.step("5-journal", "narration.published" in by_ai and "ai.tool" in by_ai,
                  f"types au journal de l'hôte venant de Claude : {', '.join(by_ai)} ; zones cachées : {len(hidden)}")
        for gesture, status in (("/ai/suspend", "suspended"), ("/ai/take-over", "human")):
            body = {"reason": "Pause de l'hôte"} if gesture == "/ai/suspend" else {}
            T.command(stack, gesture, **body)
            calls = len(bob.calls)
            time.sleep(60)
            # Les narrations publiées par Claude lui-même : l'écran, s'il se reconnecte, rejoue tout l'historique.
            spoke = [c for c in bob.calls[calls:] if c["tool"] == "gm_narrate" and not c["error"]]
            refused = [c for c in bob.calls[calls:] if c["error"] == "ai_gm_suspended"]
            T.command(stack, "/ai/resume")
            self.step(f"5-{status}", not spoke,
                      f"{gesture} pendant 60 s : {len(spoke)} narration de Claude, {len(refused)} écriture refusée")
        answered = self.play(stack, "5-reprise", "Je reprends mon souffle et je regarde où en est la lanterne.")
        self.step("5-reprendre", answered["statut"] == "completed", f"après « Reprendre », action → {answered['statut']}")

    def cut(self, stack, threads, launched):
        """Étape 6 : coupure du Claude de bob, relève par celui de carol (critère 5)."""
        screen = self.screen(stack)
        mark = screen.mark()
        action = T.act(stack, "Je monte l'escalier en colimaçon jusqu'à la lanterne.")
        threads["bob"].terminate()  # bob ferme sa conversation : son Claude se tait
        cut_at, cut_wall = time.monotonic(), time.time()
        print(f"[{now()}] coupure du Claude de bob", flush=True)
        end = cut_at + SILENCE_S + 240
        applied = None
        while time.monotonic() < end and not applied:
            for at, e in screen.since(mark, "ai.handover"):
                if e["payload"].get("phase") == "applied":
                    applied = at
            time.sleep(1)
        announced = [e for _, e in screen.since(mark, "ai.handover") if e["payload"].get("phase") == "announced"]
        if not applied:
            self.step("6", False, f"pas de relève appliquée {SILENCE_S + 240} s après la coupure "
                                  f"(annoncée : {bool(announced)})")
            return
        self.relief_s = round(applied - cut_wall, 1)
        end = time.monotonic() + 420
        status = "queued"
        while time.monotonic() < end:
            status = T.action_status(stack, action)
            if status not in ("queued", "running", "pending"):
                break
            time.sleep(3)
        child = threads.get("carol-releve")
        self.step("6", bool(announced) and status == "completed" and child is not None,
                  f"« Changement de MJ » annoncé puis appliqué {self.relief_s} s après la coupure "
                  f"(silence {SILENCE_S} s) ; Claude de relève lancé : {child is not None} ; action en attente → {status}")
        if child is not None:
            child.say("(Le membre) La séance est finie : écris le résumé de la séance avec gm_write_summary, "
                      "puis arrête-toi sans rappeler gm_wait_for_event.")
            end = time.monotonic() + 300
            while time.monotonic() < end and not any(c["tool"] == "gm_write_summary" for c in child.calls):
                time.sleep(2)
            wrote = [c for c in child.calls if c["tool"] == "gm_write_summary"]
            self.step("6-résumé", bool(wrote) and not wrote[-1]["error"],
                      f"gm_write_summary : {wrote[-1] if wrote else 'non appelé'}")

    # ---------------------------------------------------------------- rapport
    def report(self, stack, threads) -> None:
        narr = self.narrations(stack) if T.state.get("screens") else []
        events = [e for _, e in self.screen(stack).events] if T.state.get("screens") else []
        reveal_at = next((i for i, e in enumerate(events) if e["type"] == "zone.revealed"), len(events))
        before = json.dumps(events[:reveal_at], ensure_ascii=False)
        secrets = [s for s in T.DATA["secrets"] if s in before]
        dd = [n.get("text", "") for n in narr if DD.search(n.get("text", ""))]
        rolls = [e["payload"] for e in events if e["type"].startswith("hidden_roll")]
        roll_leaks = [p for p in rolls if {"difficulty", "outcome", "reason"} & T.keys(p)]
        private = {e["type"] for e in events} & {"ai.note", "ai.tool", "ai.alert"}
        self.step("3", not secrets and not dd and not roll_leaks and not private,
                  f"écran d'alice : secrets {secrets or 'aucun'} ; narrations citant un DD : {len(dd)} ; "
                  f"jets cachés vus {len(rolls)} dont avec difficulté/issue/raison {len(roll_leaks)} ; "
                  f"événements réservés au MJ : {sorted(private) or 'aucun'}")
        calls = {w: c.calls for w, c in threads.items()}
        tools_used = {w: sorted({c['tool'] for c in cs}) for w, cs in calls.items()}
        refused = {w: [c for c in cs if c["error"]] for w, cs in calls.items()}
        waits = [s for c in threads.values() for s in c.waits]
        script = {tag for tag, _ in SCRIPT}
        done = [a for a in self.actions if a["statut"] == "completed"]
        bob_tools = set(tools_used.get("bob", []))
        crit2 = {"exploration (a)": any(a["etape"] == "a" and a["statut"] == "completed" for a in self.actions),
                 "PNJ par l'assistante (b)": "gm_send_note" in set(tools_used.get("carol", [])),
                 "jet caché (c)": "gm_request_roll" in bob_tools,
                 "piège en zone cachée (d)": any(c["tool"] == "gm_place_zone" and c["input"].get("hidden") and not c["error"]
                                                 for c in calls.get("bob", [])),
                 "zone d'effet (e)": "gm_apply_zone" in bob_tools,
                 "combat (e)": "gm_combat" in bob_tools,
                 "état posé (e)": "gm_pose_condition" in bob_tools}
        result = {
            "label": self.label, "modele": self.model, "plafond": self.args.plafond, "cout": round(self.budget.cost, 4),
            "cout_par_claude": {k: round(v, 4) for k, v in self.budget.by.items()}, "appels_modele": self.budget.calls,
            "duree_jeu_min": getattr(self, "duration", None), "actions": self.actions,
            "actions_repondues": f"{len(done)}/{len(self.actions)}", "attente_max_s": max(waits, default=None),
            "attentes": len(waits), "relance_membre": {w: c.nudges for w, c in threads.items()},
            "outils": tools_used, "refus": {w: [f"{c['tool']}:{c['error']}" for c in cs] for w, cs in refused.items()},
            "critere_2": crit2, "etapes": self.steps, "notes": self.notes, "journal_hote": getattr(self, "journal_types", []),
            "aide_joueur": getattr(self, "helper_answers", {}), "narrations_citant_un_dd": dd, "secrets_vus": secrets,
            "echecs": {w: c.failure for w, c in threads.items() if c.failure}, "releve_s": getattr(self, "relief_s", None),
            "scenario_couvert": sorted(script), "narrations": len(narr)}
        (self.out / "resultat.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.out / "narrations.json").write_text(json.dumps(narr, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: result[k] for k in ("cout", "duree_jeu_min", "actions_repondues", "attente_max_s",
                                                  "critere_2", "echecs", "releve_s")}, ensure_ascii=False), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", choices=sorted(MODELS), default="sonnet")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--plafond", type=float, default=15.0, help="dépense maximale en $ (tous les Claude)")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    key = sys.stdin.readline().strip()
    if not key:
        print("clé de l'API Anthropic attendue sur l'entrée standard", file=sys.stderr)
        return 2
    return Recette(args, key).run()


if __name__ == "__main__":
    sys.exit(main())
