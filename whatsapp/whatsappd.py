"""Serviço de WhatsApp (não oficial, via neonize/whatsmeow) para os avisos de trade.

Roda como processo separado na porta 8090 (privada, só 127.0.0.1 dentro do
container). O dashboard fala com ele; nada é exposto direto na internet.

Fluxo:
  1) POST /pair {"phone": "5554991413601"} -> devolve um código de 8 dígitos
  2) no celular: WhatsApp > Aparelhos conectados > Conectar aparelho >
     "Conectar com número de telefone" -> digitar o código
  3) GET /status passa a mostrar connected=true
  4) POST /send {"text": "..."} envia a mensagem

A sessão fica em /freqtrade/user_data/state/wa/session.db (volume), então
sobrevive a restart. Se o celular desconectar o aparelho, refaça o /pair.
"""
from __future__ import annotations

import os
import pathlib
import threading
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

STATE_DIR = pathlib.Path(os.environ.get("WA_STATE_DIR", "/freqtrade/user_data/state/wa"))
SESSION = os.environ.get("WA_SESSION", str(STATE_DIR / "session.db"))
DEFAULT_TO = os.environ.get("NOTIFY_PHONE", "5554991413601").lstrip("+")

app = FastAPI(title="whatsapp sender", docs_url=None, redoc_url=None)

state: dict[str, Any] = {
    "booted": False,
    "connected": False,
    "paired": False,
    "me": None,
    "error": None,
    "last_pair_code": None,
}
client = None
_lock = threading.Lock()


def _log(msg: str) -> None:
    print(f"[wa] {msg}", flush=True)


def _boot() -> None:
    """Sobe o cliente neonize em thread própria: connect() bloqueia."""
    global client
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        from neonize.client import NewClient
        from neonize.events import ConnectedEv, DisconnectedEv

        client = NewClient(SESSION)

        @client.event(ConnectedEv)
        def _on_connected(c, _ev):  # noqa: ANN001
            state["connected"] = True
            state["paired"] = True
            state["error"] = None
            try:
                jid = getattr(getattr(c, "me", None), "jid", None)
                state["me"] = str(jid) if jid else None
            except Exception:  # noqa: BLE001
                pass
            _log(f"conectado como {state['me']}")

        @client.event(DisconnectedEv)
        def _on_disconnected(_c, _ev):  # noqa: ANN001
            state["connected"] = False
            _log("desconectado")

        state["booted"] = True
        _log(f"iniciando sessão em {SESSION}")
        client.connect()
        _log("connect() retornou (sessão encerrada)")
        state["connected"] = False
    except Exception as exc:  # noqa: BLE001
        state["error"] = f"{type(exc).__name__}: {exc}"[:300]
        _log(f"falha ao iniciar: {state['error']}")


@app.on_event("startup")
def _startup() -> None:
    threading.Thread(target=_boot, daemon=True).start()


class PairBody(BaseModel):
    phone: str


class SendBody(BaseModel):
    text: str
    to: str | None = None


@app.get("/status")
def status() -> dict[str, Any]:
    out = dict(state)
    out["default_to"] = DEFAULT_TO
    out["session_file"] = SESSION
    out["session_exists"] = pathlib.Path(SESSION).exists()
    return out


@app.post("/pair")
def pair(body: PairBody) -> dict[str, Any]:
    phone = body.phone.strip().lstrip("+")
    if not phone.isdigit() or len(phone) < 10:
        raise HTTPException(400, "telefone inválido (use DDI+número, ex 5554991413601)")
    if client is None:
        raise HTTPException(503, f"cliente não iniciado: {state.get('error')}")
    if state.get("paired") and state.get("connected"):
        return {"already_paired": True, "me": state.get("me")}
    with _lock:
        try:
            code = client.PairPhone(phone, True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(500, f"falha ao gerar código: {type(exc).__name__}: {exc}") from exc
    state["last_pair_code"] = code
    _log(f"código de pareamento gerado: {code}")
    return {"code": code, "phone": phone, "hint": "WhatsApp > Aparelhos conectados > Conectar com número de telefone"}


@app.post("/send")
def send(body: SendBody) -> dict[str, Any]:
    if client is None:
        raise HTTPException(503, f"cliente não iniciado: {state.get('error')}")
    if not state.get("connected"):
        raise HTTPException(409, "whatsapp não conectado (pareie com /pair ou reescaneie)")
    to = (body.to or DEFAULT_TO).lstrip("+")
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "texto vazio")
    try:
        resp = client.send_message(to, text[:4000])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"falha ao enviar: {type(exc).__name__}: {exc}") from exc
    return {"ok": True, "to": to, "id": str(getattr(resp, "ID", "") or "")}
