"""Conversa de teste no terminal: o aluno fala com o agente como se fosse um lead, sem WhatsApp.

Usa a configuração de verdade (agente, agenda, IA), mas grava tudo num banco à parte (data/conversa-teste.db):
a call marcada aqui não ocupa a agenda real, não vira lead e não avisa ninguém.
"""

from __future__ import annotations

import contextlib
import sys

from . import engine
from .db import ACTIVE_STATUSES
from .db_local import LocalDatabase
from .http import HttpError, NetworkError
from .util import get_tz, iso, parse_ts, slot_label

ARQUIVO = "conversa-teste.db"
TEST_PHONE = "+5500000000000"   # número que não existe: esta conversa nunca sai para o WhatsApp
SAIR = ("sair", "/sair", "fim")
_EXPLICACAO = {
    "opt_out": "você pediu para sair da lista; use --recomecar para uma conversa nova",
    "opt_out_registrado": "você pediu para sair da lista; use --recomecar para uma conversa nova",
    "takeover": "o agente passou a conversa para uma pessoa; use --recomecar para uma conversa nova",
    "estagio_final": "esta conversa já terminou; use --recomecar para uma conversa nova",
    "pausado": "o agente está pausado; retome com python3 setup/operar.py retomar",
    "autoresponder": "a mensagem pareceu resposta automática, e o agente não responde robôs",
}


class TerminalMessenger(engine.SimMessenger):
    """Mostra as mensagens no terminal. Diferente da simulação, a reserva é gravada (no banco da conversa de teste)."""

    def __init__(self, db, now_fn, agent_name: str, out=print):
        super().__init__(db, now_fn, out)
        self.simulated = False
        self.agent_name = agent_name
        self.replies = 0

    def send(self, phone, text, *, lead_id=None, author="agente", proactive=False, internal=False, on_sent=None):
        self.sent.append((phone, text))
        key = "teste-%d" % len(self.sent)
        if on_sent:
            on_sent(key)
        if internal or phone != TEST_PHONE:
            self.out("   (aviso que iria para a equipe: %s)" % text)
            return key
        self.replies += 1
        self.out("%s: %s" % (self.agent_name, text))
        if lead_id:
            self.db.add_message(lead_id, "out", author, text)
            self.db.update_lead(lead_id, {"last_outbound_at": iso(self.now_fn())})
        return key


def _booked(db) -> dict | None:
    lead = db.get_lead_by_phone(TEST_PHONE)
    appt = db.active_appointment(lead["id"]) if lead else None
    return appt if appt and appt.get("status") in ACTIVE_STATUSES else None


def turn(ctx, text: str, out=print) -> dict:
    """Uma mensagem do aluno e a resposta do agente. `ctx` já aponta para o banco da conversa de teste."""
    engine.refresh(ctx)
    db = ctx.db
    lead = db.get_lead_by_phone(TEST_PHONE) or db.create_lead(TEST_PHONE, source="teste")
    before = _booked(db)
    db.add_message(lead["id"], "in", "lead", text)
    db.update_lead(lead["id"], {"last_inbound_at": iso(ctx.now()), "followup_step": 0})
    shown = ctx.messenger.replies
    result = engine.handle_turn(ctx, lead["id"])
    status = result.get("status")
    if status == "ia_falhou":
        out("❌ A IA não respondeu. Confira a chave e o provedor com: python3 -m motor check")
    elif ctx.messenger.replies == shown:
        out("   (o agente não respondeu: %s)" % _EXPLICACAO.get(status, status))
    appt = _booked(db)
    if appt and (before or {}).get("id") != appt["id"]:
        tz = get_tz((ctx.state.get("settings") or {}).get("timezone"))
        closer = db.get_closer(appt["closer_id"]) or {}
        out("   📅 Call marcada: %s, com %s (só na conversa de teste)" % (
            slot_label(parse_ts(appt["starts_at"]), tz, ctx.now()), closer.get("name") or "a equipe"))
    return result


def run(ctx, text: str | None = None, restart: bool = False, out=print, read=input) -> int:
    path = ctx.cfg.data_dir / ARQUIVO
    if restart:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        out("Conversa de teste recomeçada.")
    test_db = LocalDatabase(path, ctx.now_fn)
    try:
        agent = ctx.db.get_agent_config()
        if not agent.get("company"):
            out("❌ O agente ainda não foi configurado. Veja o próximo passo com: python3 setup/estado.py status")
            return 2
        test_db.copy_setup_from(ctx.db)
    except (HttpError, NetworkError) as exc:
        out("❌ Não consegui preparar a conversa de teste: %s" % str(exc)[:200])
        return 1
    ctx.db, ctx.evo, ctx.gcal = test_db, None, None   # nada de WhatsApp nem de Google Agenda
    ctx.messenger = TerminalMessenger(test_db, ctx.now_fn, agent.get("agent_name") or "Agente", out)
    if text is not None:
        return _safe_turn(ctx, text, out)
    if restart and not sys.stdin.isatty():
        return 0
    if not sys.stdin.isatty():
        out("❌ Sem terminal para digitar. Mande uma mensagem por vez: python3 -m motor conversa --text \"Oi\"")
        return 2
    out("Você é o lead. Escreva como um cliente escreveria. Para sair, digite: sair\n")
    code = 0
    while True:
        try:
            line = read("Você: ").strip()
        except (EOFError, KeyboardInterrupt):
            out("")
            return code
        if line.lower() in SAIR:
            return code
        if line:
            code = _safe_turn(ctx, line, out)


def _safe_turn(ctx, text: str, out) -> int:
    if not text.strip():
        out("❌ A mensagem está vazia.")
        return 2
    try:
        return 1 if turn(ctx, text.strip(), out).get("status") == "ia_falhou" else 0
    except (HttpError, NetworkError) as exc:
        out("❌ A conversa de teste parou: %s" % str(exc)[:200])
        return 1
