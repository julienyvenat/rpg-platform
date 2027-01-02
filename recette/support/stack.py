"""Pile de VRAIS services (hub, rules, characters, codex, media, table, gm-agents), chacun dans son processus.

Chaque service tourne avec SON venv (`<dépôt>/.venv/bin/python`), sa base SQLite et ses données dans un dossier
temporaire, sur un port réservé d'avance : le hub connaît ainsi toutes les origines dès son démarrage. Les dépôts frères
sont cherchés à côté de rpg-platform (`ROOT/rpg-<service>`). Les jetons viennent du VRAI hub. Seuls le modèle de langue
(fournisseur factice réactif) et les fichiers générés (voix et image `fake-*` de rpg-media) sont factices ; les
ambiances viennent d'une vraie banque de sons, le catalogue de l'opérateur. Voir docs/recette-preparation.md.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

import httpx

PLATFORM = Path(__file__).resolve().parents[2]
# Dépôts des services : rangés dans rpg-platform (disposition du NAS), sinon à côté (dossier de tâche), ou RECETTE_ROOT.
ROOT = Path(os.environ.get("RECETTE_ROOT") or (PLATFORM if (PLATFORM / "rpg-hub").is_dir() else PLATFORM.parent))
SUPPORT = Path(__file__).resolve().parent
SERVICES = ("hub", "rules", "characters", "codex", "media", "table", "gm-agents")


def python(name: str) -> Path:
    return ROOT / f"rpg-{name}" / ".venv" / "bin" / "python"


def missing_reason() -> str | None:
    """Pourquoi la pile ne peut pas démarrer (None : tout est là)."""
    for name in SERVICES:
        package = ROOT / f"rpg-{name}" / ("rpg_" + name.replace("-", "_"))
        if not package.is_dir():
            return f"sources de rpg-{name} introuvables ({package})"
        if not python(name).exists():
            return f"venv de rpg-{name} introuvable ({python(name)})"
    if not (ROOT / "rpg-rules" / "data" / "dnd5e" / "srd-5.2.1").is_dir():
        return "données SRD de rpg-rules absentes"
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tone(path: Path, frequency: float) -> None:
    """Un son WAV d'une seconde, déposé dans le catalogue de la banque de sons."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"".join(struct.pack("<h", int(8000 * ((i * frequency / 8000) % 1 - 0.5))) for i in range(8000)))


@dataclass
class Stack:
    tmp: Path
    sounds: list[dict]
    procs: dict[str, subprocess.Popen] = field(default_factory=dict)
    logs: dict[str, Path] = field(default_factory=dict)
    urls: dict[str, str] = field(default_factory=dict)
    hub: dict = field(default_factory=dict)
    files: list = field(default_factory=list)
    env: dict = field(default_factory=dict)  # variables propres à une recette, par service (ex. passerelle Claude)
    spawned: dict = field(default_factory=dict)  # lancement de chaque service, pour restart()
    commands: threading.Lock = field(default_factory=threading.Lock)  # une commande à la fois sur stdin d'un service
    # PC de calcul simulé (support/pc_calcul.py, vrai serveur GPU de rpg-media, modèles simulés) derrière les vrais
    # fournisseurs de rpg-media : `local-music` (musique générée, lot 4), qui lit les parties en cours dans le /healthz du
    # hub (jamais pendant une partie), et `local-whisper` (saisie vocale, lot 4).
    music_pc: bool = False

    # ---- cycle de vie ----
    def start(self) -> "Stack":
        self.ports = {name: free_port() for name in SERVICES}
        self.urls = {name: f"http://127.0.0.1:{port}" for name, port in self.ports.items()}
        try:
            if self.music_pc:
                self._start_music_pc()
            self._start_hub()
            self._start_services()
        except BaseException:
            self.stop()
            raise
        return self

    def stop(self) -> None:
        for p in self.procs.values():
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
        for p in self.procs.values():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
        for log in self.files:
            log.close()

    def log_tail(self, name: str, n: int = 2500) -> str:
        try:
            return self.logs[name].read_text(errors="replace")[-n:]
        except OSError:
            return ""

    def kill(self, name: str) -> None:
        """Panne franche d'un service (recette de la page santé) : processus tué sans arrêt propre."""
        os.killpg(self.procs[name].pid, signal.SIGKILL)
        self.procs[name].wait(timeout=10)

    def restart(self, name: str) -> None:
        """Relance un service avec les mêmes réglages, sur le même port ; son journal continue dans le même fichier."""
        self._spawn(name, *self.spawned[name][:2], piped=self.spawned[name][2])
        if self.spawned[name][2]:
            self._ready_line(name)
        else:
            self._wait(name)

    # ---- pilotage par stdin (hub, gm-agents) ----
    def command(self, name: str, **cmd) -> dict:
        p = self.procs[name]
        with self.commands:  # un fil de fond (présence) et le test peuvent commander en même temps
            p.stdin.write(json.dumps(cmd) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
        if not line:
            raise RuntimeError(f"{name} s'est arrêté : {self.log_tail(name)}")
        return json.loads(line)

    def user_token(self, user: str, service: str) -> str:
        return self.command("hub", op="user_token", user=user, aud=f"rpg-{service}")["token"]

    def refresh_membership_tokens(self) -> None:
        self.command("hub", op="membership_files")

    # ---- démarrage ----
    def _members(self) -> Path:
        return self.tmp / "members"

    def _spawn(self, name: str, argv: list[str], env: dict[str, str], *, piped: bool = False) -> None:
        self.logs[name] = self.tmp / f"{name}.log"
        self.spawned[name] = (argv, env, piped)
        (self.tmp / name).mkdir(exist_ok=True)
        base = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))}
        log = open(self.logs[name], "a")
        self.files.append(log)
        # Groupe de processus à part : stop() arrête aussi ce que le service aurait lancé.
        self.procs[name] = subprocess.Popen(
            [str(python(name)), *argv], cwd=str(self.tmp / name), env=base | env | self.env.get(name, {}), stderr=log, text=True,
            stdout=subprocess.PIPE if piped else log, stdin=subprocess.PIPE if piped else subprocess.DEVNULL,
            start_new_session=True)

    def _ready_line(self, name: str) -> dict:
        line = self.procs[name].stdout.readline()
        if not line:
            raise RuntimeError(f"{name} : démarrage impossible : {self.log_tail(name)}")
        return json.loads(line)

    def _wait(self, name: str, timeout: float = 90.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.procs[name].poll() is not None:
                raise RuntimeError(f"{name} s'est arrêté : {self.log_tail(name)}")
            try:
                if httpx.get(self.urls[name] + "/healthz", timeout=2, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise RuntimeError(f"{name} n'a pas démarré : {self.log_tail(name)}")

    def _start_music_pc(self) -> None:
        # Le PC simulé ne sert ni voix ni image utile : sur cette pile, rpg-media enverrait aussi une image ou une voix
        # demandée en `provider: "default"` au PC (`local-image`, `local-speech`), qui rendrait un PNG d'un pixel ou une
        # erreur 500. Les services de la pile demandent les fournisseurs factices (gm_env) ; une nouvelle recette doit
        # faire de même.
        token = "recette-sante-musique"  # gitleaks:allow (jeton de la pile locale, sans valeur)
        self.ports["pc"] = free_port()
        self.urls["pc"] = f"http://127.0.0.1:{self.ports['pc']}"
        self.music_calls = self.tmp / "pc-musique.jsonl"
        self.music_calls.touch()
        for name, extra in (("hub", {"RPG_SANTE_TOKEN": token}), ("media", {
                "RPG_SANTE_TOKEN": token, "MEDIA_LOCAL_GPU_URL": self.urls["pc"],
                "MEDIA_GAME_ACTIVITY_URL": self.urls["hub"] + "/healthz"})):
            self.env[name] = self.env.get(name, {}) | extra
        self.start_music_pc()

    def start_music_pc(self) -> None:
        """PC de calcul allumé (de nouveau) sur son port ; `stop_music_pc` l'éteint (génération indisponible)."""
        self.logs["pc"] = self.tmp / "pc.log"
        log = open(self.logs["pc"], "a")
        self.files.append(log)
        self.procs["pc"] = subprocess.Popen(
            [str(python("table")), str(SUPPORT / "pc_calcul.py"), str(self.ports["pc"]), str(self.music_calls)],
            env={k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))},
            stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        end = time.monotonic() + 30
        while time.monotonic() < end:
            try:
                if httpx.get(self.urls["pc"] + "/health", timeout=2, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.3)
        raise RuntimeError("PC de calcul simulé : " + self.log_tail("pc"))

    def stop_music_pc(self) -> None:
        self.kill("pc")

    def music_generations(self) -> list[dict]:
        """Appels `/music` reçus par le PC de calcul simulé : `{kind, at, seed, prompt}`."""
        return self.pc_calls("music")

    def pc_calls(self, kind: str) -> list[dict]:
        """Appels d'un genre (`music`, `image`, `transcribe`) reçus par le PC de calcul simulé, dans l'ordre."""
        calls = [json.loads(line) for line in self.music_calls.read_text(encoding="utf-8").splitlines() if line]
        return [call for call in calls if call["kind"] == kind]

    def _start_hub(self) -> None:
        (self.tmp / "hub").mkdir()
        env = {"HUB_" + name.upper().replace("-", "_") + "_ORIGIN": url for name, url in self.urls.items() if name != "hub"}
        self._spawn("hub", [str(SUPPORT / "hub.py"), str(self.tmp / "hub"), str(self._members()), str(self.ports["hub"])],
                    env, piped=True)
        self.hub = self._ready_line("hub")
        jwks = httpx.get(self.urls["hub"] + "/.well-known/jwks.json", timeout=10, trust_env=False)
        (self.tmp / "hub-jwks.json").write_text(jwks.text)

    def _identity(self, prefix: str, name: str) -> dict[str, str]:
        hub = self.urls["hub"]
        return {f"{prefix}_DEVELOPMENT": "true", f"{prefix}_JWT_ISSUER": hub, f"{prefix}_JWKS_URL": hub + "/.well-known/jwks.json",
                f"{prefix}_DATA_DIR": str(self.tmp / name), f"{prefix}_HUB_ORIGIN": hub}

    def _start_services(self) -> None:
        members, urls, ports = self._members(), self.urls, self.ports
        self._spawn("rules", ["-m", "rpg_rules.cli", "serve", "--port", str(ports["rules"]), "--data",
                              str(ROOT / "rpg-rules" / "data"), "--db", str(self.tmp / "rules.sqlite")], {})
        codex = self._identity("CODEX", "codex") | {
            "CODEX_DATABASE_URL": "sqlite:///" + str(self.tmp / "codex.sqlite"), "CODEX_RULES_ORIGIN": urls["rules"],
            "CODEX_HUB_MEMBERSHIP_TOKEN_FILE": str(members / "codex.token"), "CODEX_UI_ORIGIN": urls["codex"],
            "CODEX_HUB_SECRET_FILE": str(members / "codex.secret"), "CODEX_MEDIA_ORIGIN": urls["media"],
            # IA intégrée au Studio avec la clé du membre (univers par chat, lot 7) : relayée à rpg-gm-agents.
            "CODEX_GM_AGENTS_ORIGIN": urls["gm-agents"]}
        migrate = subprocess.run([str(python("codex")), "-m", "rpg_codex.cli", "migrate"], capture_output=True, text=True,
                                 cwd=str(self.tmp), env=os.environ | codex)
        if migrate.returncode != 0:
            raise RuntimeError("codex migrate : " + (migrate.stdout + migrate.stderr)[-800:])
        self._spawn("codex", ["-m", "rpg_codex.cli", "serve", "--port", str(ports["codex"])], codex)
        self._wait("rules")
        self._wait("codex")
        self._spawn("characters", ["-m", "rpg_characters.cli", "serve", "--port", str(ports["characters"])],
                    self._identity("CHARACTERS", "characters") | {
                        "CHARACTERS_RULES_ORIGIN": urls["rules"], "CHARACTERS_CODEX_ORIGIN": urls["codex"],
                        "CHARACTERS_MECHANICS_VERSION": "1.3.1",  # comme compose.yaml
                        "CHARACTERS_HUB_TOKEN_FILE": str(members / "characters.token"),
                        "CHARACTERS_CODEX_TOKEN_FILE": str(members / "characters-codex.token"),
                        # Comme en production : jetons émis et renouvelés par characters (campagne neuve de la démo).
                        "CHARACTERS_HUB_SECRET_FILE": str(members / "characters.secret"),
                        "CHARACTERS_RULES_TRANSPORT": "rest", "CHARACTERS_UI_ORIGIN": urls["characters"],
                        # Portraits des joueurs au style de l'univers (direction artistique, lot 5).
                        "CHARACTERS_MEDIA_ORIGIN": urls["media"], "CHARACTERS_PORTRAIT_GENERATION_ENABLED": "true"})
        catalog = self.tmp / "sounds"
        catalog.mkdir()
        for index, sound in enumerate(self.sounds):
            tone(catalog / sound["file"], 220 + 110 * index)
        (catalog / "catalog.json").write_text(json.dumps(self.sounds, ensure_ascii=False), encoding="utf-8")
        self._spawn("media", [str(SUPPORT / "media.py"), str(ports["media"])], self._identity("MEDIA", "media") | {
            "MEDIA_DATABASE_URL": "sqlite:///" + str(self.tmp / "media.sqlite"),
            "MEDIA_HUB_TOKEN_FILE": str(members / "media.token"), "MEDIA_JWKS_FILE": str(self.tmp / "hub-jwks.json"),
            # rpg-media exige une URL https même quand il lit le fichier JWKS (non utilisée)
            "MEDIA_JWKS_URL": "https://hub.invalid/.well-known/jwks.json", "MEDIA_SOUND_CATALOG_DIR": str(catalog),
            # Fiche de direction artistique lue au codex avec le secret du membre media (lot 1), comme en production.
            "MEDIA_HUB_SECRET_FILE": str(members / "media.secret"), "MEDIA_CODEX_ORIGIN": urls["codex"],
            "MEDIA_OPENROUTER_FREE_IMAGE_MODELS": "recette/gratuit", "OPENROUTER_API_KEY": "recette-sans-reseau"})
        self._wait("characters")
        self._wait("media")
        self._spawn("table", ["-m", "rpg_table.cli", "serve", "--port", str(ports["table"])], {
            "TABLE_DEVELOPMENT": "true", "TABLE_DATABASE_URL": "sqlite:///" + str(self.tmp / "table.sqlite"),
            "TABLE_ISSUER": urls["hub"], "TABLE_JWKS_URL": urls["hub"] + "/.well-known/jwks.json",
            "TABLE_HUB_ORIGIN": urls["hub"], "TABLE_HUB_SECRET_FILE": str(members / "table.secret"),
            "TABLE_GM_AGENTS_ORIGIN": urls["gm-agents"], "TABLE_ALLOWED_ORIGINS": urls["table"],
            **{f"TABLE_{name.upper()}_ORIGIN": urls[name] for name in ("media", "characters", "codex", "rules")}})
        self._wait("table")
        self.gm_env = {
            "LLM_PROVIDER": "fake", "GM_AGENTS_ENV": "dev", "GM_AGENTS_HUB_URL": urls["hub"],
            "GM_AGENTS_HUB_SECRET": self.hub["gm_secret"],
            "GM_AGENTS_DATABASE_URL": "sqlite:///" + str(self.tmp / "gm-agents.sqlite"), "GM_AGENTS_MEDIA": "off",
            # Passerelle « Claude comme MJ » ouverte sur le port local (http admis en développement, sur 127.0.0.1).
            "GM_AGENTS_CLAUDE_PUBLIC_URL": urls["gm-agents"],
            **{f"{name.upper()}_MCP_URL": urls[name] + "/mcp" for name in ("hub", "rules", "characters", "codex", "media", "table")},
            # Préparation du scénario : médias demandés à rpg-media (voix et image factices, banque de sons réelle).
            "GM_AGENTS_PREPARER_MEDIA": "on", "GM_AGENTS_PREPARER_SPEECH_PROVIDER": "fake-speech",
            "GM_AGENTS_PREPARER_IMAGE_PROVIDER": "fake-image", "GM_AGENTS_PREPARER_SOUND_PROVIDER": "default",
            # Identité des PNJ et images des lieux (liste de tâches de l'univers) : fichiers factices de rpg-media.
            "GM_AGENTS_IDENTITY_IMAGE_PROVIDER": "fake-image", "GM_AGENTS_IDENTITY_SPEECH_PROVIDER": "fake-speech"}
        self._spawn("gm-agents", [str(SUPPORT / "gm_agents.py"), str(ports["gm-agents"])], self.gm_env, piped=True)
        self._ready_line("gm-agents")

    # ---- agent de préparation (rpg-gm-agents prepare, un passage) ----
    def prepare(self, owners=()) -> dict:
        """Un passage de `rpg-gm-agents prepare`, la commande que `--watch` répète en production ; `owners`
        (`universe/x:scene/y`) : ces scènes seulement, sinon la file du codex."""
        run = subprocess.run([str(python("gm-agents")), "-m", "rpg_gm_agents.cli", "prepare", "--limit", "50",
                              *[arg for owner in owners for arg in ("--scene", owner)]],
                             capture_output=True, text=True, cwd=str(self.tmp / "gm-agents"), timeout=300,
                             env={k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))}
                             | self.gm_env | {"GM_AGENTS_DATABASE_URL": "sqlite:///" + str(self.tmp / "preparer.sqlite")})
        if run.returncode not in (0, 1):
            raise RuntimeError("rpg-gm-agents prepare : " + (run.stdout + run.stderr)[-1500:])
        return json.loads(run.stdout)

    def start_watchers(self, interval: float = 2.0) -> None:
        """Les deux processus de production (compose.yaml : rpg-gm-agents-identities et rpg-gm-agents-prepare), tels quels :
        `rpg-gm-agents identities --watch` et `rpg-gm-agents prepare --watch`, sur la base de rpg-gm-agents. Seul l'intervalle
        entre deux passages sur file vide est raccourci (30 s par défaut)."""
        base = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))}
        for command in ("identities", "prepare"):
            name = f"{command}-watch"
            self.logs[name] = self.tmp / f"{name}.log"
            log = open(self.logs[name], "a")
            self.files.append(log)
            self.procs[name] = subprocess.Popen(
                [str(python("gm-agents")), "-m", "rpg_gm_agents.cli", command, "--watch", "--interval", str(interval)],
                cwd=str(self.tmp / "gm-agents"), env=base | self.gm_env, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                start_new_session=True)

    def identities(self, universe: str, until_done: bool = False) -> dict:
        """Un passage de `rpg-gm-agents identities` : portraits, voix et images de lieux de la liste de tâches ;
        `until_done` : jusqu'à ce que la file de l'univers soit vide (planche de référence de l'architecte comprise)."""
        run = subprocess.run([str(python("gm-agents")), "-m", "rpg_gm_agents.cli", "identities", "--universe", universe,
                              "--limit", "50", *(["--until-done", "--interval", "1"] if until_done else [])],
                             capture_output=True, text=True, cwd=str(self.tmp / "gm-agents"), timeout=600,
                             env={k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))}
                             | self.gm_env | {"GM_AGENTS_DATABASE_URL": "sqlite:///" + str(self.tmp / "identities.sqlite")})
        if run.returncode not in (0, 1):
            raise RuntimeError("rpg-gm-agents identities : " + (run.stdout + run.stderr)[-1500:])
        return json.loads(run.stdout.strip().splitlines()[-1])  # `--until-done` : un document par passage

    # ---- HTTP ----
    def api(self, service: str, method: str, path: str, token: str, *, expect=(200, 201), **kw) -> httpx.Response:
        r = httpx.request(method, self.urls[service] + path, headers={"Authorization": "Bearer " + token} | kw.pop("headers", {}),
                          timeout=60, trust_env=False, **kw)
        if expect and r.status_code not in expect:
            raise AssertionError(f"{service} {method} {path} -> {r.status_code} {r.text[:600]}")
        return r
