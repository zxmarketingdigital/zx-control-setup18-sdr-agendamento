"""Banco local da Parte 1: os mesmos dados do Supabase num arquivo SQLite deste computador.

O motor usa a MESMA classe `Database` (métodos de domínio); aqui só mudam as quatro operações de baixo nível
(select, insert, update, rpc), que passam a ler e gravar em data/sdr-local.db com as regras da migration:
padrões das colunas, travas de duplicidade, funil do lead, horários livres, reserva e reagendamento.

Na Parte 2 os dados vão para o Supabase (setup/parte2.py) e este arquivo deixa de ser usado. O que depende do
Supabase (painel, página pública, reconexão do WhatsApp pelo painel) não existe no modo local.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import sqlite3
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .db import ACTIVE_STATUSES, Database
from .http import HttpError, NetworkError
from .util import get_tz, parse_ts, utcnow

ARQUIVO = "sdr-local.db"
BUSY_SECONDS = 10

_STAGES = ("novo", "respondeu", "qualificado", "desqualificado", "horarios_ofertados", "agendado", "confirmado",
           "compareceu", "no_show", "reagendado", "venda", "perdido")
_STATUS = ("agendado", "confirmado", "feito", "no_show", "reagendado", "cancelado", "venda")
_KEEP_STAGES = ("venda", "compareceu", "desqualificado", "perdido")
_STAGE_BY_STATUS = {"agendado": "agendado", "confirmado": "confirmado", "feito": "compareceu", "no_show": "no_show",
                    "reagendado": "reagendado", "venda": "venda"}
_SEND_FLAGS = ("reminder_24h_at", "reminder_2h_at", "handoff_sent_at", "handoff_1h_sent_at")


def _in(column: str, values) -> str:
    return "check (%s in (%s))" % (column, ", ".join("'%s'" % v for v in values))


# coluna: (tipo, definição SQL). Tipos: text, int, real, bool, json, time (HH:MM:SS) e ts (instante em UTC).
TABLES: dict = {
    "agent_config": {
        "id": ("int", "integer primary key check (id = 1)"),
        "agent_name": ("text", "text not null default 'Ana'"),
        "company": ("text", "text"), "tone": ("text", "text"), "niche": ("text", "text"),
        "offer": ("text", "text"), "knowledge": ("text", "text"),
        "qualification_questions": ("json", "text not null default '[]'"),
        "disqualify_rules": ("json", "text not null default '[]'"),
        "objection_playbook": ("json", "text not null default '[]'"),
        "followup_messages": ("json", "text not null default '[]'"),
        "confirm_template": ("text", "text not null default "
                                     "'Olá {nome}! Sua conversa está confirmada para {data} às {hora}.'"),
        "reminder_24h_template": ("text", "text"), "reminder_2h_template": ("text", "text"),
        "owner_phone": ("text", "text"),
        "test_only": ("bool", "integer not null default 1"),
        "test_phones": ("json", "text not null default '[]'"),
        "ai_provider": ("text", "text not null default 'gemini' "
                        + _in("ai_provider", ("gemini", "openai", "anthropic"))),
        "paused": ("bool", "integer not null default 0"),
        "followup_window_start": ("time", "text default '08:00:00'"),
        "followup_window_end": ("time", "text default '20:00:00'"),
        "updated_at": ("ts", "text"),
    },
    "schedule_settings": {
        "id": ("int", "integer primary key check (id = 1)"),
        "call_minutes": ("int", "integer not null default 30 check (call_minutes > 0)"),
        "buffer_minutes": ("int", "integer not null default 10 check (buffer_minutes >= 0)"),
        "slot_step_minutes": ("int", "integer not null default 30 check (slot_step_minutes > 0)"),
        "min_notice_hours": ("int", "integer not null default 2 check (min_notice_hours >= 0)"),
        "days_ahead": ("int", "integer not null default 14 check (days_ahead >= 1)"),
        "timezone": ("text", "text not null default 'America/Sao_Paulo'"),
        "public_slug": ("text", "text"),
        "public_enabled": ("bool", "integer not null default 0"),
        "distribution": ("text", "text not null default 'rodizio' " + _in("distribution", ("rodizio", "peso"))),
        "public_max_per_hour": ("int", "integer not null default 20 check (public_max_per_hour >= 1)"),
        "public_max_per_ip_day": ("int", "integer not null default 3 check (public_max_per_ip_day >= 1)"),
        "public_max_per_phone_day": ("int", "integer not null default 3 check (public_max_per_phone_day >= 1)"),
        "updated_at": ("ts", "text"),
    },
    "closers": {
        "id": ("text", "text primary key"),
        "name": ("text", "text not null"), "whatsapp": ("text", "text"), "email": ("text", "text"),
        "active": ("bool", "integer not null default 1"),
        "weight": ("int", "integer not null default 1 check (weight between 1 and 10)"),
        "color": ("text", "text default '#D97706'"),
        "created_at": ("ts", "text"),
    },
    "availability_rules": {
        "id": ("text", "text primary key"),
        "closer_id": ("text", "text not null references closers (id) on delete cascade"),
        "weekday": ("int", "integer not null check (weekday between 0 and 6)"),   # 0 = domingo
        "start_time": ("time", "text not null"),
        "end_time": ("time", "text not null check (start_time < end_time)"),
    },
    "blocks": {
        "id": ("text", "text primary key"),
        "closer_id": ("text", "text references closers (id) on delete cascade"),
        "starts_at": ("ts", "text not null"),
        "ends_at": ("ts", "text not null check (starts_at < ends_at)"),
        "reason": ("text", "text"),
    },
    "leads": {
        "id": ("text", "text primary key"),
        "phone": ("text", "text not null unique"),
        "name": ("text", "text"), "email": ("text", "text"),
        "source": ("text", "text not null default 'whatsapp'"),
        "stage": ("text", "text not null default 'novo' " + _in("stage", _STAGES)),
        "profile": ("text", "text"),
        "qualification": ("json", "text not null default '{}'"),
        "score": ("int", "integer"),
        "disqualify_reason": ("text", "text"),
        "takeover_until": ("ts", "text"),
        "closer_id": ("text", "text references closers (id) on delete set null"),
        "opt_out": ("bool", "integer not null default 0"),
        "followup_step": ("int", "integer not null default 0"),
        "last_inbound_at": ("ts", "text"), "last_outbound_at": ("ts", "text"),
        "created_at": ("ts", "text"), "updated_at": ("ts", "text"),
    },
    "messages": {
        "id": ("int", "integer primary key autoincrement"),
        "lead_id": ("text", "text not null references leads (id) on delete cascade"),
        "direction": ("text", "text not null " + _in("direction", ("in", "out"))),
        "author": ("text", "text not null " + _in("author", ("agente", "dono", "lead", "sistema"))),
        "body": ("text", "text"), "media_type": ("text", "text"),
        "wa_id": ("text", "text unique"),
        "created_at": ("ts", "text"),
    },
    "funnel_events": {
        "id": ("int", "integer primary key autoincrement"),
        "lead_id": ("text", "text not null references leads (id) on delete cascade"),
        "stage": ("text", "text not null"),
        "created_at": ("ts", "text"),
    },
    "appointments": {
        "id": ("text", "text primary key"),
        "lead_id": ("text", "text not null references leads (id) on delete cascade"),
        "closer_id": ("text", "text not null references closers (id)"),
        "starts_at": ("ts", "text not null"),
        "ends_at": ("ts", "text not null check (starts_at < ends_at)"),
        "status": ("text", "text not null default 'agendado' " + _in("status", _STATUS)),
        "sale_value": ("real", "real"),
        "source": ("text", "text not null default 'agente' " + _in("source", ("agente", "pagina", "manual"))),
        "google_event_id": ("text", "text"), "notes": ("text", "text"),
        "reminder_24h_at": ("ts", "text"), "reminder_2h_at": ("ts", "text"),
        "handoff_sent_at": ("ts", "text"), "handoff_1h_sent_at": ("ts", "text"),
        "created_at": ("ts", "text"), "updated_at": ("ts", "text"),
    },
    "objections": {
        "id": ("int", "integer primary key autoincrement"),
        "lead_id": ("text", "text not null references leads (id) on delete cascade"),
        "category": ("text", "text not null"), "excerpt": ("text", "text"),
        "handled": ("bool", "integer not null default 0"),
        "created_at": ("ts", "text"),
    },
    "outbox": {
        "id": ("int", "integer primary key autoincrement"),
        "lead_id": ("text", "text references leads (id) on delete set null"),
        "phone": ("text", "text not null"), "body": ("text", "text not null"),
        "status": ("text", "text not null default 'pendente' "
                   + _in("status", ("pendente", "enviando", "enviado", "erro"))),
        "attempts": ("int", "integer not null default 0"),
        "last_error": ("text", "text"), "wa_key_id": ("text", "text"),
        "created_by": ("text", "text not null default 'painel'"),
        "client_key": ("text", "text unique"),
        "created_at": ("ts", "text"), "sent_at": ("ts", "text"),
    },
}
_UUID_TABLES = {t for t, cols in TABLES.items() if cols["id"][0] == "text"}
_INDEXES = (
    "create unique index if not exists appointments_one_active_per_lead on appointments (lead_id) "
    "where status in ('agendado', 'confirmado')",
    "create index if not exists messages_lead_created_idx on messages (lead_id, created_at)",
    "create index if not exists outbox_status_idx on outbox (status, created_at)",
    "create index if not exists outbox_wa_key_idx on outbox (wa_key_id)",
    "create index if not exists appointments_closer_starts_idx on appointments (closer_id, starts_at)",
)
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
_OPS = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


# ---------------------------------------------------------------- valores

def _ts_text(value) -> str | None:
    """Instante em UTC com largura fixa: comparar o texto é comparar o tempo."""
    if value in (None, ""):
        return None
    moment = parse_ts(value)
    if moment is None:
        raise HttpError(400, "data/hora inválida: %r" % (value,))
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _time_text(value) -> str | None:
    if value in (None, ""):
        return None
    parts = str(value).split(":")
    try:
        hour, minute = int(parts[0]), int(parts[1])
        second = int(float(parts[2])) if len(parts) > 2 else 0
        valid = 0 <= hour <= 24 and 0 <= minute < 60 and 0 <= second < 60 and hour * 60 + minute <= 1440
    except (ValueError, IndexError):
        valid = False
    if not valid:
        raise HttpError(400, "horário inválido: %r" % (value,))
    return "%02d:%02d:%02d" % (hour, minute, second)


def _bool_int(value) -> int:
    if isinstance(value, str):
        return 1 if value.strip().lower() in ("true", "t", "1") else 0
    return 1 if value else 0


def _encode(kind: str, value):
    if value is None:
        return None
    if kind == "json":
        return json.dumps(value, ensure_ascii=False)
    if kind == "bool":
        return _bool_int(value)
    if kind == "ts":
        return _ts_text(value)
    if kind == "time":
        return _time_text(value)
    try:
        if kind == "int":
            return int(value)
        if kind == "real":
            return float(value)
    except (TypeError, ValueError) as exc:
        raise HttpError(400, "número inválido: %r" % (value,)) from exc
    return value if isinstance(value, str) else str(value)


def _decode(kind: str, value):
    if value is None:
        return None
    if kind == "json":
        return json.loads(value)
    if kind == "bool":
        return bool(value)
    return value


def only_known(table: str, row: dict) -> dict:
    """A linha só com as colunas que o banco local conhece (o Supabase pode ter colunas a mais)."""
    return {c: v for c, v in row.items() if c in TABLES[table]}


def same_row(table: str, one: dict, other: dict, ignore=("updated_at",)) -> bool:
    """As duas linhas dizem a mesma coisa? (data em outro fuso, número inteiro ou decimal: mesmo valor)"""
    return all(_decode(kind, _encode(kind, one.get(c))) == _decode(kind, _encode(kind, other.get(c)))
               for c, (kind, _) in TABLES[table].items() if c not in ignore)


def _columns(table: str) -> dict:
    try:
        return TABLES[table]
    except KeyError:
        raise HttpError(404, "a tabela %s não existe no modo local" % table) from None


def _kind(table: str, column: str) -> str:
    cols = _columns(table)
    if column not in cols:
        raise HttpError(400, "a coluna %s não existe em %s" % (column, table))
    return cols[column][0]


# ---------------------------------------------------------------- filtros no formato do PostgREST

def _split_list(text: str) -> list:
    """'(a,"b,c")' -> ['a', 'b,c'], com barra invertida escapando dentro das aspas."""
    inner = text[1:-1] if text.startswith("(") and text.endswith(")") else text
    items, current, quoted, started = [], "", False, False
    i = 0
    while i < len(inner):
        ch = inner[i]
        if quoted and ch == "\\" and i + 1 < len(inner):
            current += inner[i + 1]
            i += 1
        elif ch == '"':
            quoted, started = not quoted, True
        elif ch == "," and not quoted:
            items.append(current)
            current, started = "", False
        else:
            current += ch
        i += 1
    if current or started or items:
        items.append(current)
    return items


def _condition(table: str, column: str, expr: str) -> tuple:
    kind = _kind(table, column)
    negate = expr.startswith("not.")
    op, _, value = (expr[4:] if negate else expr).partition(".")
    if op in _OPS:
        sql, params = "%s %s ?" % (column, _OPS[op]), [_encode(kind, value)]
    elif op == "in":
        values = [_encode(kind, v) for v in _split_list(value)]
        sql, params = "%s in (%s)" % (column, ", ".join("?" * len(values))), values
    elif op == "is" and value in ("null", "true", "false"):
        sql, params = ("%s is null" % column, []) if value == "null" else ("%s = ?" % column, [_bool_int(value)])
    else:
        raise HttpError(400, "filtro não suportado no modo local: %s=%s" % (column, expr))
    return ("not (%s)" % sql if negate else sql), params


def _parse(table: str, params) -> dict:
    items = list(params.items()) if isinstance(params, dict) else list(params or [])
    out = {"columns": list(_columns(table)), "where": [], "values": [], "order": "", "limit": "", "offset": ""}
    for key, value in items:
        value = str(value)
        if key == "select":
            if value.strip() not in ("", "*"):
                out["columns"] = [c.strip() for c in value.split(",") if c.strip()]
                for column in out["columns"]:
                    _kind(table, column)
        elif key == "order":
            parts = []
            for piece in value.split(","):
                column, _, direction = piece.strip().partition(".")
                _kind(table, column)
                # igual ao Postgres: crescente deixa os vazios no fim, decrescente no começo
                desc = direction.startswith("desc")
                parts.append("%s is null %s, %s %s" % (column, "desc" if desc else "asc", column,
                                                       "desc" if desc else "asc"))
            out["order"] = " order by " + ", ".join(parts)
        elif key == "limit":
            out["limit"] = " limit %d" % int(value)
        elif key == "offset":
            out["offset"] = " offset %d" % int(value)
        elif key == "on_conflict":
            continue
        else:
            sql, values = _condition(table, key, value)
            out["where"].append(sql)
            out["values"].extend(values)
    if out["offset"]:   # no SQLite o offset só existe junto do limit
        out["limit"] = (out["limit"] or " limit -1") + out["offset"]
    out["where"] = " where " + " and ".join(out["where"]) if out["where"] else ""
    return out


# ---------------------------------------------------------------- banco

class _Rollback(Exception):
    """Desfaz o trecho atual sem ser erro do banco (reagendamento que não achou vaga)."""

    def __init__(self, result: dict):
        super().__init__(result.get("error"))
        self.result = result


class _Tx:
    """Uma transação: as gravações com os mesmos efeitos dos gatilhos da migration."""

    def __init__(self, conn: sqlite3.Connection, now: datetime):
        self.conn, self.now = conn, now
        self.stamp = _ts_text(now)
        self.keep_lead = ""   # lead cujo estágio a reserva não pode mexer (setup18.keep_stage_lead)

    @contextlib.contextmanager
    def savepoint(self):
        self.conn.execute("savepoint trecho")
        try:
            yield
        except BaseException:
            self.conn.execute("rollback to trecho")
            self.conn.execute("release trecho")
            raise
        self.conn.execute("release trecho")

    def rows(self, table: str, params=None) -> list:
        query = _parse(table, params)
        sql = "select %s from %s%s%s%s" % (", ".join(query["columns"]), table, query["where"], query["order"],
                                           query["limit"])
        kinds = [_kind(table, c) for c in query["columns"]]
        return [{c: _decode(k, v) for c, k, v in zip(query["columns"], kinds, row)}
                for row in self.conn.execute(sql, query["values"])]

    def one(self, table: str, row_id) -> dict | None:
        found = self.rows(table, {"id": "eq.%s" % row_id})
        return found[0] if found else None

    def _check_overlap(self, row: dict) -> None:
        """O mesmo closer nunca tem duas calls ativas que se sobrepõem (exclude using gist na migration)."""
        if row.get("status") not in ACTIVE_STATUSES:
            return
        clash = self.conn.execute(
            "select 1 from appointments where closer_id = ? and id <> ? and status in ('agendado', 'confirmado') "
            "and starts_at < ? and ends_at > ?",
            (row["closer_id"], row["id"], _ts_text(row["ends_at"]), _ts_text(row["starts_at"]))).fetchone()
        if clash:
            raise HttpError(409, "o closer já tem outra call nesse horário")

    def _log_stage(self, lead_id: str, stage: str, moment: str) -> None:
        self.conn.execute("insert into funnel_events (lead_id, stage, created_at) values (?, ?, ?)",
                          (lead_id, stage, moment))

    def _sync_stage(self, appt: dict) -> None:
        """Resultado da call atualiza o estágio do lead (sync_lead_stage_from_appointment)."""
        lead_id, status = appt["lead_id"], appt["status"]
        if self.keep_lead == lead_id:
            return
        lead = self.one("leads", lead_id) or {}
        if status == "cancelado":
            others = [a for a in self.rows("appointments", {"lead_id": "eq.%s" % lead_id,
                                                            "status": "in.(agendado,confirmado)", "select": "id"})
                      if a["id"] != appt["id"]]
            if not others and lead.get("stage") in ("agendado", "confirmado", "reagendado", "horarios_ofertados"):
                self.update("leads", {"id": "eq.%s" % lead_id}, {"stage": "qualificado"})
            return
        if lead.get("stage") == "venda":
            return
        stage = _STAGE_BY_STATUS.get(status)
        if stage and lead.get("stage") != stage:
            self.update("leads", {"id": "eq.%s" % lead_id}, {"stage": stage})

    def insert(self, table: str, row: dict) -> dict:
        cols = _columns(table)
        data = {c: _encode(_kind(table, c), v) for c, v in row.items()}
        if table in _UUID_TABLES and not data.get("id"):
            data["id"] = str(uuid.uuid4())
        for column in ("created_at", "updated_at"):
            if column in cols and data.get(column) is None and column not in data:
                data[column] = self.stamp
        if table == "leads" and not _E164.match(str(data.get("phone") or "")):
            raise HttpError(400, "telefone fora do formato internacional (+DDI...)")
        names = list(data)
        cursor = self.conn.execute("insert into %s (%s) values (%s)" % (table, ", ".join(names),
                                                                         ", ".join("?" * len(names))),
                                   [data[n] for n in names])
        created = self.one(table, data.get("id") or cursor.lastrowid) or {}
        if table == "leads":
            self._log_stage(created["id"], created["stage"], created.get("created_at") or self.stamp)
        elif table == "appointments":
            self._check_overlap(created)
            self._sync_stage(created)
        return created

    def update(self, table: str, filters, fields: dict) -> list:
        cols = _columns(table)
        data = {c: _encode(_kind(table, c), v) for c, v in fields.items()}
        if not data:
            return []
        if table == "leads" and "phone" in data and not _E164.match(str(data["phone"] or "")):
            raise HttpError(400, "telefone fora do formato internacional (+DDI...)")
        if "updated_at" in cols:
            data["updated_at"] = self.stamp
        out = []
        for before in self.rows(table, filters):
            self.conn.execute("update %s set %s where id = ?" % (table, ", ".join("%s = ?" % c for c in data)),
                              list(data.values()) + [before["id"]])
            after = self.one(table, data.get("id", before["id"])) or {}
            if table == "leads" and after.get("stage") != before.get("stage"):
                self._log_stage(after["id"], after["stage"], self.stamp)
            elif table == "appointments":
                self._check_overlap(after)
                if after.get("status") != before.get("status"):
                    self._sync_stage(after)
            out.append(after)
        return out

    def delete(self, table: str, filters) -> list:
        gone = self.rows(table, filters)
        for row in gone:
            self.conn.execute("delete from %s where id = ?" % table, (row["id"],))
        return gone

    # ---- agenda (available_slots, _book_core, reschedule_slot da migration) ----
    def settings(self) -> dict | None:
        return self.one("schedule_settings", 1)

    def _grid(self, settings: dict, p_from: datetime, p_to: datetime, closer=None) -> list:
        """Horários da disponibilidade (dia da semana e faixa no fuso do negócio), sem descontar nada."""
        tz = get_tz(settings["timezone"])
        call, step = settings["call_minutes"], settings["slot_step_minutes"]
        active = {c["id"] for c in self.rows("closers", {"active": "eq.true", "select": "id"})}
        rules = [r for r in self.rows("availability_rules")
                 if r["closer_id"] in active and closer in (None, r["closer_id"])]
        day = p_from.astimezone(tz).date()
        last = min(p_to, p_from + timedelta(days=366)).astimezone(tz).date()
        found = set()
        while day <= last:
            for rule in rules:
                if rule["weekday"] != day.isoweekday() % 7:
                    continue
                start, end = _minutes(rule["start_time"]), _minutes(rule["end_time"])
                for i in range(math.floor((end - start - call) / step) + 1):
                    begin = _local_to_utc(day, start + i * step, tz)
                    if begin >= p_from and begin + timedelta(minutes=call) <= p_to:
                        found.add((begin, rule["closer_id"]))
            day += timedelta(days=1)
        return sorted(found)

    def available_slots(self, p_from: datetime, p_to: datetime, closer=None) -> list:
        settings = self.settings()
        if not settings:
            return []
        call = timedelta(minutes=settings["call_minutes"])
        horizon = self.now + timedelta(days=settings["days_ahead"])
        earliest = self.now + timedelta(hours=settings["min_notice_hours"])
        gap = timedelta(minutes=settings["buffer_minutes"])
        blocks = [(b["closer_id"], parse_ts(b["starts_at"]), parse_ts(b["ends_at"])) for b in self.rows("blocks")]
        busy = [(a["closer_id"], parse_ts(a["starts_at"]) - gap, parse_ts(a["ends_at"]) + gap)
                for a in self.rows("appointments", {"status": "in.(agendado,confirmado)"})]
        out = []
        for begin, closer_id in self._grid(settings, max(p_from, self.now), min(p_to, horizon + call), closer):
            end = begin + call
            if not earliest <= begin <= horizon:
                continue
            if any(who in (None, closer_id) and a < end and b > begin for who, a, b in blocks):
                continue
            if any(who == closer_id and a < end and b > begin for who, a, b in busy):
                continue
            out.append((begin, end, closer_id))
        return out

    def book(self, lead_id: str, starts_at: datetime | None, source: str, closer=None, notes=None) -> dict:
        lead = self.one("leads", lead_id)
        if not lead:
            return {"ok": False, "error": "lead_inexistente"}
        settings = self.settings()
        if not settings or starts_at is None:
            return {"ok": False, "error": "fora_da_agenda"}
        active = self.rows("appointments", {"lead_id": "eq.%s" % lead_id, "status": "in.(agendado,confirmado)"})
        if any(parse_ts(a["ends_at"]) > self.now for a in active):
            return {"ok": False, "error": "lead_ja_agendado"}
        end = starts_at + timedelta(minutes=settings["call_minutes"])
        if (starts_at < self.now + timedelta(hours=settings["min_notice_hours"])
                or starts_at > self.now + timedelta(days=settings["days_ahead"])
                or not any(begin == starts_at for begin, _ in self._grid(settings, starts_at, end, closer))):
            return {"ok": False, "error": "fora_da_agenda"}
        free = {c for begin, _, c in self.available_slots(starts_at, end, closer) if begin == starts_at}
        if not free:
            return {"ok": False, "error": "slot_indisponivel"}
        since = _ts_text(self.now - timedelta(days=30))
        by_weight = settings["distribution"] == "peso"

        def load(row: dict):
            count = self.conn.execute("select count(*) from appointments where closer_id = ? and created_at >= ?",
                                      (row["id"], since)).fetchone()[0]
            return count / (row["weight"] if by_weight else 1), row["name"], row["id"]

        chosen = min((c for c in self.rows("closers") if c["id"] in free), key=load)
        keep = lead["stage"] in _KEEP_STAGES or self.keep_lead == lead_id
        self.keep_lead = lead_id if keep else self.keep_lead
        try:
            with self.savepoint():
                for old in active:   # call ativa que já terminou e ninguém marcou: a nova a substitui
                    self.update("appointments", {"id": "eq.%s" % old["id"]},
                                {"status": "reagendado", **{f: None for f in _SEND_FLAGS}})
                appt = self.insert("appointments", {"lead_id": lead_id, "closer_id": chosen["id"],
                                                    "starts_at": starts_at, "ends_at": end, "source": source,
                                                    "notes": notes})
        except HttpError as exc:
            if exc.status != 409:
                raise
            return {"ok": False, "error": "slot_indisponivel"}
        except sqlite3.IntegrityError as exc:
            if "unique" not in str(exc).lower():
                raise
            return {"ok": False, "error": "lead_ja_agendado"}
        finally:
            self.keep_lead = ""
        fields = {"closer_id": chosen["id"]}
        if not keep:
            fields["stage"] = "agendado"
        self.update("leads", {"id": "eq.%s" % lead_id}, fields)
        return {"ok": True, "appointment_id": appt["id"], "closer_id": chosen["id"], "closer_name": chosen["name"],
                "starts_at": appt["starts_at"], "ends_at": appt["ends_at"]}

    def reschedule(self, appointment_id: str, starts_at: datetime | None, closer=None) -> dict:
        """Troca atômica: se o horário novo falhar, o antigo continua como estava."""
        old = self.one("appointments", appointment_id)
        if not old:
            return {"ok": False, "error": "agendamento_inexistente"}
        if old["status"] not in ACTIVE_STATUSES:
            return {"ok": False, "error": "agendamento_inativo"}
        lead = self.one("leads", old["lead_id"]) or {}
        if lead.get("stage") in _KEEP_STAGES:
            self.keep_lead = old["lead_id"]
        tz = get_tz((self.settings() or {}).get("timezone"))
        note = "reagendado de " + parse_ts(old["starts_at"]).astimezone(tz).strftime("%d/%m/%Y %H:%M")
        try:
            with self.savepoint():
                self.update("appointments", {"id": "eq.%s" % old["id"]}, {"status": "reagendado"})
                result = self.book(old["lead_id"], starts_at, old["source"], closer, note)
                if not result["ok"]:
                    raise _Rollback(result)
        except _Rollback as failed:
            error = failed.result["error"]
            return {"ok": False, "error": error if error == "fora_da_agenda" else "slot_indisponivel"}
        finally:
            self.keep_lead = ""
        for row_id in (old["id"], result["appointment_id"]):
            self.update("appointments", {"id": "eq.%s" % row_id}, {f: None for f in _SEND_FLAGS})
        return {**result, "old_appointment_id": old["id"]}


def _minutes(value: str) -> float:
    hour, minute, second = (int(p) for p in value.split(":"))
    return hour * 60 + minute + second / 60


def _local_to_utc(day: date, minutes: float, tz) -> datetime:
    """Horário local -> UTC como o Postgres faz na virada do horário de verão (vale o menor deslocamento)."""
    local = datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)
    offset = min(local.replace(tzinfo=tz, fold=0).utcoffset(), local.replace(tzinfo=tz, fold=1).utcoffset())
    return (local - offset).replace(tzinfo=timezone.utc)


class LocalDatabase(Database):
    """`Database` do motor sobre o arquivo SQLite deste computador."""

    local = True

    def __init__(self, path, now_fn=utcnow):   # noqa: D401 - não chama o PostgREST: não há URL nem chave
        self.path = Path(path)
        self.now_fn = now_fn
        self._ready = False

    # ---- conexão ----
    def _connect(self) -> sqlite3.Connection:
        new = not self.path.exists()
        if new:
            self._ready = False
            self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=BUSY_SECONDS, isolation_level=None)
        if new:
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)   # tem telefone e conversa de lead
        conn.execute("pragma foreign_keys = on")
        return conn

    def _prepare(self, conn: sqlite3.Connection) -> None:
        for table, cols in TABLES.items():
            conn.execute("create table if not exists %s (%s)" % (
                table, ", ".join("%s %s" % (name, ddl) for name, (_, ddl) in cols.items())))
        for ddl in _INDEXES:
            conn.execute(ddl)
        for table in ("agent_config", "schedule_settings"):
            conn.execute("insert or ignore into %s (id) values (1)" % table)

    @contextlib.contextmanager
    def _tx(self, write: bool = True):
        try:
            with contextlib.closing(self._connect()) as conn:
                write = write or not self._ready
                conn.execute("begin immediate" if write else "begin")
                try:
                    if not self._ready:
                        self._prepare(conn)
                    yield _Tx(conn, self.now_fn().astimezone(timezone.utc))
                except BaseException:
                    conn.execute("rollback")
                    raise
                conn.execute("commit")
                self._ready = True
        except sqlite3.IntegrityError as exc:
            conflict = any(word in str(exc).lower() for word in ("unique", "foreign key"))
            raise HttpError(409 if conflict else 400, str(exc)) from exc
        except sqlite3.OperationalError as exc:
            raise NetworkError("banco local ocupado ou inacessível (%s): %s" % (self.path.name, exc)) from exc
        except sqlite3.DatabaseError as exc:
            raise HttpError(500, "banco local ilegível (%s): %s" % (self.path.name, exc)) from exc

    # ---- as quatro operações que o Database usa ----
    def select(self, table: str, params=None) -> list:
        with self._tx(write=False) as tx:
            return tx.rows(table, params)

    def insert(self, table: str, row: dict, *, ignore_duplicates_on: str | None = None) -> list:
        with self._tx() as tx:
            if ignore_duplicates_on and row.get(ignore_duplicates_on) is not None:
                if tx.rows(table, {ignore_duplicates_on: "eq.%s" % row[ignore_duplicates_on], "select": "id"}):
                    return []
            return [tx.insert(table, row)]

    def update(self, table: str, filters, fields: dict) -> list:
        with self._tx() as tx:
            return tx.update(table, filters, fields)

    def rpc(self, name: str, args: dict):
        if name == "available_slots":
            with self._tx(write=False) as tx:
                found = tx.available_slots(_moment(args.get("p_from")), _moment(args.get("p_to")), args.get("p_closer"))
            return [{"starts_at": _ts_text(a), "ends_at": _ts_text(b), "closer_id": c} for a, b, c in found]
        if name == "book_slot":
            with self._tx() as tx:
                return tx.book(args.get("p_lead"), parse_ts(args.get("p_starts_at")), args.get("p_source") or "agente",
                               args.get("p_closer"), args.get("p_notes"))
        if name == "reschedule_slot":
            with self._tx() as tx:
                return tx.reschedule(args.get("p_appointment"), parse_ts(args.get("p_starts_at")), args.get("p_closer"))
        raise HttpError(404, "a função %s só existe no Supabase" % name)

    def get_whatsapp_connection(self) -> dict | None:
        return None   # reconexão pelo painel só existe com o Supabase

    def copy_setup_from(self, source) -> None:
        """Copia só a configuração (agente, agenda, closers, horários, bloqueios) de outro banco, sem os leads."""
        rows = {t: [only_known(t, r) for r in source.select(t, {})]
                for t in ("agent_config", "schedule_settings", "closers", "availability_rules", "blocks")}
        with self._tx() as tx:
            for table in ("agent_config", "schedule_settings", "closers"):
                for row in rows[table]:
                    if tx.one(table, row["id"]):
                        tx.update(table, {"id": "eq.%s" % row["id"]}, {c: v for c, v in row.items() if c != "id"})
                    else:
                        tx.insert(table, row)
            kept = {r["id"] for r in rows["closers"]}
            for closer in tx.rows("closers"):
                if closer["id"] not in kept:   # pode ter call de teste: desativa em vez de apagar
                    tx.update("closers", {"id": "eq.%s" % closer["id"]}, {"active": False})
            for table in ("availability_rules", "blocks"):
                tx.delete(table, {})
                for row in rows[table]:
                    tx.insert(table, row)

    def ping(self) -> str:
        return super().ping() + ", dados em data/%s" % self.path.name

    # ---- usado pelo instalador (mesmo formato de chamada do PostgREST) ----
    def rest(self, method: str, path: str, body=None, headers: dict | None = None) -> tuple:
        """(status, corpo) de uma chamada no formato do PostgREST, ex.: ('GET', '/closers?select=id')."""
        table, _, query = path.lstrip("/").partition("?")
        params = urllib.parse.parse_qsl(query, keep_blank_values=True)
        prefer = str((headers or {}).get("Prefer") or "return=representation")
        minimal = "return=minimal" in prefer
        try:
            if method == "GET":
                return 200, self.select(table, params)
            if method == "PATCH":
                changed = self.update(table, params, body or {})
                return (204, None) if minimal else (200, changed)
            if method == "DELETE":
                with self._tx() as tx:
                    gone = tx.delete(table, params)
                return (204, None) if minimal else (200, gone)
            if method == "POST":
                key = dict(params).get("on_conflict") if "resolution=merge-duplicates" in prefer else None
                with self._tx() as tx:
                    out = []
                    for row in body if isinstance(body, list) else [body]:
                        same = {key: "eq.%s" % row[key]} if key and row.get(key) is not None else None
                        if same and tx.rows(table, same):
                            fields = {k: v for k, v in row.items() if k != key}
                            out.extend(tx.update(table, same, fields) or tx.rows(table, same))
                        else:
                            out.append(tx.insert(table, row))
                return 201, None if minimal else out
        except HttpError as exc:
            return exc.status, {"message": exc.body}
        except NetworkError as exc:
            return 0, str(exc)
        return 405, {"message": "método não suportado: %s" % method}


def _moment(value) -> datetime:
    moment = parse_ts(value)
    if moment is None:
        raise HttpError(400, "data/hora inválida: %r" % (value,))
    return moment
