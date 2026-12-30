"""Banco local da Parte 1: as mesmas regras da migration (agenda, funil, duplicidade) e o ciclo do motor em cima dele."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from motor import conversa_teste, engine
from motor.db_local import LocalDatabase
from motor.http import HttpError
from motor.outbox import Messenger
from motor.ratelimit import RateLimiter
from motor.util import iso, parse_ts
from tests.motor.support import LEAD_PHONE, NOW, Clock, default_agent, make_ctx, sp


def novo_banco(caminho: Path, clock) -> LocalDatabase:
    db = LocalDatabase(caminho, clock)
    agente = {k: v for k, v in default_agent().items() if k != "id"}
    db.update("agent_config", {"id": "eq.1"}, agente)
    closer = db.insert("closers", {"name": "Marcos", "whatsapp": "+5511999990088", "active": True})[0]
    for dia in range(1, 6):
        db.insert("availability_rules", {"closer_id": closer["id"], "weekday": dia, "start_time": "09:00",
                                         "end_time": "18:00"})
    return db


class _Banco(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta, self.clock = Path(pasta.name), Clock()
        self.db = novo_banco(self.pasta / "sdr-local.db", self.clock)
        self.closer = self.db.list_closers()[0]

    def livres(self):
        return [parse_ts(s["starts_at"]) for s in self.db.available_slots(NOW, NOW + timedelta(days=14))]

    def estagio(self, lead):
        return self.db.get_lead(lead["id"])["stage"]


class Agenda(_Banco):
    def test_horarios_respeitam_o_expediente_no_fuso_do_negocio(self):
        locais = [(s - timedelta(hours=3)) for s in self.livres()]
        self.assertTrue(locais)
        self.assertTrue(all(9 <= h.hour < 18 and h.weekday() < 5 for h in locais))
        self.assertTrue(all(s > NOW for s in self.livres()))

    def test_reserva_ocupa_o_horario_e_promove_o_lead(self):
        lead, outro = self.db.create_lead(LEAD_PHONE), self.db.create_lead("+5511999990002")
        self.assertTrue(self.db.book_slot(lead["id"], sp(19, 14))["ok"])
        self.assertNotIn(sp(19, 14), self.livres())
        self.assertEqual(self.estagio(lead), "agendado")
        self.assertEqual(self.db.book_slot(outro["id"], sp(19, 14))["error"], "slot_indisponivel")
        self.assertEqual(self.db.book_slot(lead["id"], sp(19, 15))["error"], "lead_ja_agendado")
        self.assertEqual(self.db.book_slot(outro["id"], sp(22, 14))["error"], "fora_da_agenda")   # domingo

    def test_reagendar_troca_e_se_falhar_mantem_a_call_antiga(self):
        lead, outro = self.db.create_lead(LEAD_PHONE), self.db.create_lead("+5511999990002")
        call = self.db.book_slot(lead["id"], sp(19, 14))["appointment_id"]
        self.db.book_slot(outro["id"], sp(19, 15))
        self.assertFalse(self.db.reschedule_slot(call, sp(19, 15))["ok"])
        self.assertEqual(self.db.active_appointment(lead["id"], NOW)["id"], call)
        nova = self.db.reschedule_slot(call, sp(20, 10))
        self.assertTrue(nova["ok"])
        self.assertEqual(self.db.active_appointment(lead["id"], NOW)["id"], nova["appointment_id"])
        self.assertIn(sp(19, 14), self.livres())

    def test_bloqueio_tira_o_horario(self):
        self.db.insert("blocks", {"closer_id": self.closer["id"], "starts_at": iso(sp(19, 14)), "ends_at": iso(sp(19, 16))})
        self.assertNotIn(sp(19, 15), self.livres())
        self.assertIn(sp(19, 16), self.livres())


class Regras(_Banco):
    def test_lead_e_mensagem_repetidos_nao_duplicam(self):
        lead = self.db.create_lead(LEAD_PHONE)
        self.assertEqual(self.db.create_lead(LEAD_PHONE)["id"], lead["id"])
        self.assertTrue(self.db.add_message(lead["id"], "in", "lead", "oi", wa_id="W1"))
        self.assertFalse(self.db.add_message(lead["id"], "in", "lead", "oi", wa_id="W1"))
        self.assertEqual(self.db.known_wa_ids(["W1", "W2"]), {"W1"})

    def test_mudanca_de_estagio_vira_evento_do_funil(self):
        lead = self.db.create_lead(LEAD_PHONE)
        self.db.update_lead(lead["id"], {"stage": "respondeu"})
        self.db.update_lead(lead["id"], {"stage": "respondeu"})
        self.assertEqual([e["stage"] for e in self.db.select("funnel_events", {"order": "id"})], ["novo", "respondeu"])

    def test_valor_invalido_e_recusado_e_nada_fica_gravado(self):
        lead = self.db.create_lead(LEAD_PHONE)
        with self.assertRaises(HttpError):
            self.db.update_lead(lead["id"], {"stage": "inventado", "name": "Outro"})
        self.assertNotEqual(self.db.get_lead(lead["id"])["name"], "Outro")

    def test_dados_continuam_ao_reabrir_o_arquivo(self):
        lead = self.db.create_lead(LEAD_PHONE, name="José \"Zé\"")
        self.db.update_lead(lead["id"], {"qualification": {"interesse": "é, sim"}})
        lido = LocalDatabase(self.db.path, self.clock).get_lead(lead["id"])
        self.assertEqual((lido["name"], lido["qualification"]), ("José \"Zé\"", {"interesse": "é, sim"}))


class Motor(_Banco):
    """O mesmo motor, com o WhatsApp e a IA falsos, em cima do banco local."""

    def setUp(self):
        super().setUp()
        self.ctx = make_ctx(tmp=self.pasta)
        ctx = self.ctx
        ctx.now_fn = ctx.clock = ctx.evo.clock = self.clock
        ctx.db = self.db
        ctx.messenger = Messenger(ctx.evo, RateLimiter(self.pasta / "r.db", max_per_minute=100, now_fn=self.clock,
                                                       min_interval_seconds=0),
                                  self.db, ctx.log, self.clock, ctx.sleep_fn, lambda: ctx.state.get("agent"))
        engine.refresh(ctx)

    def test_ciclo_responde_o_whatsapp_uma_vez_so(self):
        self.ctx.evo.add(LEAD_PHONE, "Oi, quero saber mais")
        self.ctx.ai.push({"reply": "Oi! O que você procura?", "action": "responder"})
        self.assertEqual(engine.cycle(self.ctx)["respostas"], 1)
        self.assertEqual(engine.cycle(self.ctx)["respostas"], 0)
        self.assertEqual(self.ctx.evo.texts_to(LEAD_PHONE), ["Oi! O que você procura?"])
        lead = self.db.get_lead_by_phone(LEAD_PHONE)
        self.assertEqual([m["direction"] for m in self.db.recent_messages(lead["id"])], ["in", "out"])

    def test_motor_nao_manda_rodar_migration_do_supabase(self):
        with self.assertNoLogs(self.ctx.log, "WARNING"):
            engine.cycle(self.ctx)

    def conversar(self, *textos, **kw):
        linhas = []
        codigos = [conversa_teste.run(self.ctx, t, out=linhas.append, **kw) for t in textos]
        return codigos, "\n".join(linhas)

    def test_conversa_de_teste_nao_toca_no_banco_nem_no_whatsapp(self):
        evo, banco = self.ctx.evo, self.db
        self.ctx.ai.push({"reply": "Oi! Sou a Ana.", "action": "responder"})
        codigos, texto = self.conversar("Oi")
        self.assertEqual(codigos, [0])
        self.assertIn("Ana: Oi! Sou a Ana.", texto)
        self.assertEqual((evo.sent, banco.select("leads")), ([], []))
        self.assertTrue((self.ctx.cfg.data_dir / conversa_teste.ARQUIVO).exists())

    def test_conversa_de_teste_continua_e_recomeca(self):
        self.ctx.ai.push({"reply": "Um", "action": "responder"}, {"reply": "Dois", "action": "responder"},
                         {"reply": "Tres", "action": "responder"})
        banco = self.db
        self.conversar("Oi")
        self.ctx.db = banco
        self.conversar("Quero marcar")
        self.assertIn("Oi", str(self.ctx.ai.calls[-1]["messages"]))
        self.ctx.db = banco
        self.conversar("Outra pessoa", restart=True)
        self.assertNotIn("Quero marcar", str(self.ctx.ai.calls[-1]["messages"]))

    def test_conversa_de_teste_avisa_quando_a_ia_falha(self):
        from motor.ai import AIError
        self.ctx.ai.push(*[AIError("401")] * 5)
        codigos, texto = self.conversar("Oi")
        self.assertEqual(codigos, [1])
        self.assertIn("A IA não respondeu", texto)

    def test_sem_agente_configurado_diz_o_proximo_passo(self):
        self.db.update("agent_config", {"id": "eq.1"}, {"company": None})
        codigos, texto = self.conversar("Oi")
        self.assertEqual(codigos, [2])
        self.assertIn("estado.py status", texto)


if __name__ == "__main__":
    unittest.main()
