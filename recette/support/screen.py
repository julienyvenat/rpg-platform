"""Écran d'un membre branché sur le WebSocket de la table, partagé par les recettes."""
import json
import threading
import time
from uuid import uuid4

import pytest
from websockets.sync.client import connect


class Listener:
    """Écran d'un membre branché sur le WebSocket de la table ; note chaque événement à sa réception."""

    def __init__(self, stack, user, session, view=None):
        """`view="tv"` : la vue télé du compte (écran partagé, ce que voit le groupe)."""
        url = stack.urls["table"].replace("http:", "ws:") + f"/api/v1/sessions/{session}/ws"
        self.ws = connect(url, additional_headers={"Authorization": "Bearer " + stack.user_token(user, "table")},
                          subprotocols=["rpg-table.v1"])
        payload = {"after_seq": 0} | ({"view": view} if view else {})
        self.ws.send(json.dumps({"v": 1, "type": "resume", "request_id": str(uuid4()), "payload": payload}))
        self.events, self.stopped = [], threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        while not self.stopped.is_set():
            try:
                event = json.loads(self.ws.recv(timeout=0.5))
            except TimeoutError:
                continue
            except Exception:
                return
            self.events.append((time.time(), event))

    def mark(self):
        return len(self.events)

    def since(self, mark, *types):
        return [(at, event) for at, event in self.events[mark:] if not types or event["type"] in types]

    def wait(self, mark, kind, timeout=60.0, where=lambda event: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for at, event in self.since(mark, kind):
                if where(event):
                    return at, event
            time.sleep(0.05)
        pytest.fail(f"aucun {kind} : " + json.dumps([e["type"] for _, e in self.events[mark:]]))

    def close(self):
        self.stopped.set()
        self.ws.close()
