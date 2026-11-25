"""E2E plateforme : monde (codex) -> campagne et session (hub) -> joueurs humains + MJ IA (table + gm-agents)
-> narration d'ambiance (media). LLM FAKE uniquement, aucun réseau externe, aucune clé, aucun audio sous licence.

Les services sont importés en processus (pip install -e des dépôts frères, voir scripts/e2e.sh).
Ce qui n'est PAS relié entre services est affirmé par des tests `xfail(strict=True)` « LACUNE : ... »
(voir docs/e2e-parcours.md) : si une brique devient intégrée, le test passe en XPASS strict et échoue,
ce qui force à mettre à jour le test et la doc.
"""
import asyncio
import os
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest

for _mod in ("rpg_codex", "rpg_hub", "rpg_table", "rpg_gm_agents", "rpg_media", "argon2", "httpx"):
    pytest.importorskip(_mod, reason=f"module {_mod} absent : lancer scripts/e2e.sh (installe les dépôts frères)")

import httpx  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from rpg_codex.config import Settings as CodexSettings  # noqa: E402
from rpg_codex.domain.database import make_engine as codex_engine, migrate  # noqa: E402
from rpg_codex.domain.repository import Repository  # noqa: E402
from rpg_codex.domain.schemas import UniverseCreate  # noqa: E402

from rpg_hub.api.app import create_app as hub_app  # noqa: E402
from rpg_hub.config import Settings as HubSettings  # noqa: E402
from rpg_hub.core.accounts import now  # noqa: E402

from rpg_gm_agents.api.app import create_app as gm_app  # noqa: E402
from rpg_gm_agents.auth import Authenticator, Principal, StaticMembership  # noqa: E402
from rpg_gm_agents.config import Limits, Settings as GmSettings  # noqa: E402
from rpg_gm_agents.db import make_engine as gm_engine, Turn  # noqa: E402
from rpg_gm_agents.llm.client import LLMClient  # noqa: E402
from rpg_gm_agents.llm.fake import FakeProvider  # noqa: E402
from rpg_gm_agents.mcp_clients.backend import CallableBackend  # noqa: E402
from rpg_gm_agents.mcp_clients.tokens import StaticTokenProvider  # noqa: E402
from rpg_gm_agents.services import build_services  # noqa: E402
from rpg_gm_agents.testing.world import World  # noqa: E402

from rpg_table.actions import Activity, ActionCommand, AgentSetup  # noqa: E402
from rpg_table.agent_client import AgentClient  # noqa: E402
from rpg_table.agents import Agents  # noqa: E402
from rpg_table.errors import TableError  # noqa: E402
from rpg_table.realtime import Rooms  # noqa: E402
from rpg_table.store import Store  # noqa: E402

from rpg_media.config import Settings as MediaSettings  # noqa: E402
from rpg_media.core.ambiance import AmbianceBoard, sound_presets_from_env  # noqa: E402
from rpg_media.core.jobs import JobQueue  # noqa: E402
from rpg_media.core.storage import AssetStore  # noqa: E402
from rpg_media.providers.speech import FakeSpeechProvider, validate_audio  # noqa: E402

PASSWORD = "A-private-long-password"
EDITION = "dnd5e-srd-5.2.1"
RID = str(uuid.uuid4())
ROLEPLAY = {"intent": "roleplay", "summary": "dialogue", "target": None, "action_type": "dialogue"}


@pytest.fixture(autouse=True, scope="module")
def _garde_fake_seulement():
    """Garde : jamais de vrai LLM ni de clé dans ce parcours."""
    assert os.environ.get("GM_AGENTS_ENV", "dev").strip().lower() in ("dev", "test"), "e2e interdit hors dev/test"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- étape 1 : monde (codex)
@pytest.fixture(scope="module")
def monde(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("codex")
    engine = codex_engine(CodexSettings(development=True, database_url="sqlite:///" + str(tmp / "codex.db")))
    migrate(engine)
    yield SimpleNamespace(engine=engine, repo=Repository(engine), tmp=tmp)
    engine.dispose()


def test_etape1_creation_de_monde(monde):
    created = monde.repo.create_universe(UniverseCreate(
        id="universe/aria", owner_sub="user/e2e-gm", edition_id=EDITION,
        name={"en": "Aria", "fr": "Aria"}, description={"en": "Test world", "fr": "Monde de test"}))
    assert created.id == "universe/aria" and created.edition_id == EDITION
    monde.universe = created


# ---------------------------------------------------------------- étape 2 : campagne + session (hub)
@pytest.fixture(scope="module")
def hub(tmp_path_factory, monde):
    tmp = tmp_path_factory.mktemp("hub")
    seen = []

    class Dependencies:
        """Double du client codex du hub : vérifie dans le codex local que le monde existe (sans HTTP)."""
        def universe(self, ref, edition, actor, rid):
            seen.append(ref)
            assert ref == "codex:universe/aria", ref

        def character(self, *args):
            pass

    app = hub_app(HubSettings(tmp, "sqlite:///" + str(tmp / "hub.sqlite"), origin="https://hub.test"),
                  dependencies=Dependencies())
    gm = app.state.accounts.bootstrap("admin", PASSWORD)
    alice = app.state.accounts.register("alice", PASSWORD, app.state.accounts.invite(gm.id))
    bob = app.state.accounts.register("bob", PASSWORD, app.state.accounts.invite(gm.id))
    yield SimpleNamespace(app=app, gm=gm, alice=alice, bob=bob, universe_checks=seen)
    app.state.accounts.close()


def _actor(user):
    return {"sub": user.id, "token_use": "user", "scope": ["hub:read", "hub:state", "hub:write"], "campaigns": {}}


def test_etape2_creation_de_campagne_et_session(hub, monde):
    c = hub.app.state.campaigns
    gm, alice, bob = _actor(hub.gm), _actor(hub.alice), _actor(hub.bob)
    campaign = c.create(gm, {"en": "E2E campaign", "fr": "Campagne e2e"}, "codex:universe/aria", EDITION, "ai")
    assert campaign.gm_type == "ai" and campaign.universe_ref == "codex:universe/aria"
    for joueur in (alice, bob):
        c.accept(joueur, c.invite(gm, campaign.id))
    sessions = hub.app.state.sessions
    game = sessions.plan(gm, campaign.id, {"en": "Evening", "fr": "Soirée"}, now() + timedelta(days=1))
    game = sessions.update(gm, game.id, game.version, state="open")
    game = sessions.update(gm, game.id, game.version, state="running")
    assert game.state == "running"
    hub.campaign, hub.game = campaign, game


# ---------------------------------------------------------------- étape 3 : session, 2 joueurs humains simulés + MJ IA fake
class MachineAuth(Authenticator):
    def __init__(self, campaign):
        super().__init__(None, issuer="x")
        self.campaign = campaign

    async def principal(self, request):
        return Principal({"sub": "service/table", "token_use": "service", "scope": ["gm-agents:run"],
                          "exp": int(time.time()) + 900, "campaigns": {self.campaign: "gm"}})


class TableHub:
    """Double du hub côté table (contexte + appartenance), alimenté par la VRAIE campagne/session de l'étape 2."""
    def __init__(self, session, campaign, universe, owners):
        self.context = {"campaign_ref": campaign, "universe_ref": universe, "edition_id": EDITION, "gm_type": "ai",
                        "session": {"id": "session/" + session, "state": "running"}}
        self.current_owners, self.revoked = owners, set()

    async def authorize(self, actor, session, rid, *, permission="state", gm=False, running=True):
        role = actor["campaigns"].get(self.context["campaign_ref"])
        assert not (gm and role != "gm")
        return dict(self.context) | {"role": role}

    async def owners(self, context, session, rid):
        return self.current_owners.copy()


class Sheets:
    def __init__(self, names):
        self.names = names

    async def character(self, ref, context, rid, *, owners=None):
        return {"name": self.names[ref], "owner_sub": owners[ref]}

    async def _token(self, service, rid, scopes=None):
        return "machine-token"


# Le monde factice de rpg-gm-agents (testing/world.py) ne connaît que « campaign/demo » : il rejette (404) l'identifiant
# de campagne généré par le hub (« campaign/<uuid> »). Le parcours joue donc la session sous « campaign/demo »
# (voir test_lacune_gm_agents_accepte_la_campagne_du_hub).
CAMPAGNE_MONDE_FACTICE = "campaign/demo"


def construire_table(tmp, hub, campaign):
    universe = hub.campaign.universe_ref
    table_id = str(uuid.uuid4())
    alice, bob = hub.alice.id, hub.bob.id
    world = World()
    ids = [world.characters.add_pc(name="Elarion"), world.characters.add_pc(name="Borin")]
    refs = ["characters:character/" + i for i in ids]
    owners = {refs[0]: alice, refs[1]: bob}
    for ident, ref in zip(ids, refs):
        world.characters.sheets[ident].update(owner_sub=owners[ref], universe_ref=universe, edition_id=EDITION)
    hub_state = {"session": {"id": "session/" + table_id, "state": "running"}, "campaign_ref": campaign,
                 "universe_ref": universe, "edition_id": EDITION, "gm_type": "ai", "total": 2,
                 "participants": [{"role": "player", "user_id": alice, "character_ref": refs[0]},
                                  {"role": "player", "user_id": bob, "character_ref": refs[1]}]}
    membership = StaticMembership({(alice, campaign): "player", (bob, campaign): "player",
                                   (hub.gm.id, campaign): "gm", ("service/table", campaign): "gm"})
    membership._url = "http://localhost:9"
    membership._transport = httpx.MockTransport(lambda request: httpx.Response(200, json=hub_state))
    membership._tokens = StaticTokenProvider({"rpg-hub": "hub-token"})
    settings = GmSettings(provider="fake", env="dev", limits=Limits(
        max_tokens_per_turn=100_000, max_tokens_per_session=1_000_000, max_eur_per_turn=1.0, max_eur_per_session=10.0))
    provider = FakeProvider([])
    table_mcp = CallableBackend(lambda tool, args, token: {
        "session_id": table_id, "campaign_ref": campaign, "universe_ref": universe,
        "edition_id": EDITION, "session_state": "running"})
    services = build_services(
        settings=settings, llm=LLMClient(provider, settings),
        backends={"rules": world.rules, "characters": world.chars, "codex": world.codex, "media": world.media,
                  "table": table_mcp},
        tokens=StaticTokenProvider({a: "T" for a in ("rpg-rules", "rpg-characters", "rpg-codex", "rpg-media",
                                                     "rpg-table")}),
        membership=membership, auth=MachineAuth(campaign), engine=gm_engine("sqlite://"), enable_planned=False)
    gm_http = gm_app(services)
    store = Store("sqlite:///" + str(tmp / "table.sqlite"))
    store.create(table_id, campaign)
    names = {refs[0]: "Elarion", refs[1]: "Borin"}
    thub = TableHub(table_id, campaign, universe, owners)
    rooms = Rooms(None, thub, store, Sheets(names))
    client = AgentClient(SimpleNamespace(gm_agents_origin="http://testserver"), Sheets(names),
                         transport=httpx.ASGITransport(app=gm_http))
    agents = Agents(rooms, client)

    def actor(sub, role):
        return {"sub": sub, "exp": time.time() + 900, "token_use": "user", "campaigns": {campaign: role},
                "scope": ["table:read", "table:state", "table:write"]}

    value = SimpleNamespace(id=table_id, refs=refs, provider=provider, services=services, store=store, agents=agents,
                            gm=actor(hub.gm.id, "gm"), alice=actor(alice, "player"), bob=actor(bob, "player"))
    run(agents.setup(value.gm, table_id, AgentSetup(operation_id=uuid.uuid4()), RID))
    return value


@pytest.fixture(scope="module")
def table(tmp_path_factory, hub, monkeypatch_module):
    monkeypatch_module.setenv("GM_AGENTS_ALLOWED_HOSTS", "testserver,testserver:*")
    value = construire_table(tmp_path_factory.mktemp("table"), hub, CAMPAGNE_MONDE_FACTICE)
    yield value
    value.store.engine.dispose()


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch
    mp = MonkeyPatch()
    yield mp
    mp.undo()


def _say(ref, text):
    return ActionCommand(operation_id=uuid.uuid4(), character_ref=ref, text=text)


def test_etape3_session_deux_joueurs_humains_et_mj_ia_fake(table):
    attendu = ["Le tavernier hoche la tête devant Elarion.", "Le garde recule d’un pas devant Borin."]
    for texte in attendu:
        table.provider.push(ROLEPLAY, texte)

    async def jouer():
        a, b = await asyncio.gather(
            table.agents.enqueue(table.alice, table.id, _say(table.refs[0], "Bonjour tavernier."), RID),
            table.agents.enqueue(table.bob, table.id, _say(table.refs[1], "Laissez-nous passer, garde."), RID))
        await table.agents.drain(table.id)
        return a, b

    a, b = run(jouer())
    actions = sorted((table.store.get_action(table.id, v["action_id"][7:]) for v in (a, b)), key=lambda x: x.seq)
    assert [x.status for x in actions] == ["completed", "completed"]
    with Session(table.store.engine) as db:
        rows = db.exec(select(Activity).where(Activity.type == "agent.narration").order_by(Activity.seq)).all()
    assert [r.payload["data"]["text"] for r in rows] == attendu
    with Session(table.services.engine) as s:
        assert [t.status for t in s.exec(select(Turn).order_by(Turn.seq)).all()] == ["completed", "completed"]
    table.narrations = attendu


# ---------------------------------------------------------------- étape 4 : narration d'ambiance (media)
AMBIANCE_ENV = {"MEDIA_AMBIANCE_SOUND_BASE_URL": "https://sons.example.org/pack",  # chaîne de config, jamais appelée
                "MEDIA_AMBIANCE_SOUND_PRESETS": "taverne=tavern.ogg"}


def test_etape4_narration_d_ambiance_media_fake(tmp_path, hub, table):
    campaign = hub.campaign.id
    gm_identity = {"sub": hub.gm.id, "token_use": "user", "campaigns": {campaign: "gm"},
                   "scope": ["media:read", "media:generate"]}

    async def membership(principal, ref):
        return principal["campaigns"].get(ref)

    store = AssetStore(MediaSettings(tmp_path, "sqlite:///" + str(tmp_path / "media.sqlite")))
    try:
        queue = JobQueue(store, {"fake": FakeSpeechProvider()}, membership=membership)
        board = AmbianceBoard(sound_presets_from_env(AMBIANCE_ENV))
        # Texte d'ouverture = la narration produite à l'étape 3 par le MJ IA fake.
        board.add_scene("taverne", "La taverne", table.narrations[0], visuals=("asset/a",), sound="taverne")
        opened = run(board.open_scene(queue, gm_identity, "taverne", campaign_ref=campaign, provider="fake"))
        assert opened["narration"]["status"] == "queued" and opened["sound_url"].startswith("https://sons.example.org/")
        run(queue.run_one())
        job = queue.get(opened["narration"]["job_id"].removeprefix("job/"), gm_identity)
        assert job.status == "done" and len(job.asset_ids) == 1
        asset = store.get(job.asset_ids[0].removeprefix("asset/"), gm_identity)
        assert asset.provider == "fake-speech" and asset.mime == "audio/wav"
        assert validate_audio(store.blob_path(asset).read_bytes(), asset.mime) > 0  # WAV synthétique, pas de licence
    finally:
        store.close()


# ---------------------------------------------------------------- lacunes d'intégration (documentées, strictes)
def _lacune(raison):
    return pytest.mark.xfail(strict=True, raises=(AssertionError, TableError), reason="LACUNE : " + raison)


@_lacune("l'ambiance media n'est qu'une bibliothèque : aucune route REST/MCP ne l'expose (docs/ambiance.md de rpg-media)")
def test_lacune_ambiance_exposee_par_l_api_media(tmp_path):
    from rpg_media.api.app import create_app
    app = create_app(MediaSettings(tmp_path, "sqlite:///" + str(tmp_path / "m.sqlite")), run_worker=False)
    assert any("ambiance" in getattr(r, "path", "") for r in app.routes)


@_lacune("rpg-gm-agents ne déclenche aucune ambiance media : aucun appel à l'ambiance dans narrator/director")
def test_lacune_gm_agents_declenche_l_ambiance():
    import pathlib
    import rpg_gm_agents
    src = "".join(p.read_text(encoding="utf-8") for p in pathlib.Path(rpg_gm_agents.__file__).parent.rglob("*.py"))
    assert "ambiance" in src.lower().replace("ambiance_", "") and "open_scene" in src


@_lacune("rpg-gm-agents refuse (404) l'identifiant de campagne réel du hub : son monde factice ne connaît que campaign/demo")
def test_lacune_gm_agents_accepte_la_campagne_du_hub(tmp_path, hub, table, monkeypatch_module):
    value = construire_table(tmp_path, hub, hub.campaign.id)
    value.store.engine.dispose()


def test_lacune_hub_valide_le_monde_via_le_vrai_codex():
    pytest.skip("LACUNE : le hub valide le monde via un client HTTP codex ; ici un double en processus remplace ce client "
                "(pas de serveur codex lancé, pas de SSO). Lien hub<->codex non vérifié de bout en bout.")


def test_lacune_table_branchee_au_vrai_hub_et_au_websocket():
    pytest.skip("LACUNE : la table et gm-agents sont reliés par ASGI en mémoire, le hub est un double côté table ; "
                "ni HTTP réel, ni WebSocket, ni pile Docker (absente de l'atelier). Contexte de session non lu depuis le vrai hub.")
