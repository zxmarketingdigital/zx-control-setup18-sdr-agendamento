"""Parte 2, Etapa 4: chaves do Supabase, SQL único e a passagem dos dados deste computador, com troca só no fim."""
import json
import unittest
from datetime import timedelta
from unittest import mock

from tests.setup import test_rapido as base

import _comum
import etapa_banco
import parte2
import rapido

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
SUPABASE = {"url": "https://abcdefghijklmnopqrst.supabase.co", "service_role_key": "srv", "anon_key": "anon"}
LIMITE_SUPABASE = 1000


class _Parte2(base._Pasta):
    """Parte 1 pronta neste computador e um segundo banco local no papel do Supabase."""

    def setUp(self):
        super().setUp()
        dados = rapido.montar_entrevista("seguros", "Casa Nova", "Seguro residencial", "Marina", "+5511988887777",
                                         provider="openai")
        self.entrevista.write_text(json.dumps(dados), encoding="utf-8")
        _comum.atualizar_config({"entrada": {"SDR_AI_API_KEY": "chave-de-teste-123"}})
        with mock.patch.object(_comum, "http_json", side_effect=AssertionError("sem rede")):
            self.assertEqual(rapido.main(["agente"]), 0)
        from motor.db_local import LocalDatabase
        self.local = _comum.abrir_banco_local()
        self.nuvem = LocalDatabase(self.base / "nuvem.db")
        self.chamadas = 0
        self.cai_depois_de = None
        p = mock.patch.object(parte2, "supabase_rest", self.supabase)
        p.start()
        self.addCleanup(p.stop)
        _comum.atualizar_config({"supabase": SUPABASE})
        _comum.salvar_estado({"banco_migrado": True})

    def supabase(self, config, metodo, caminho, corpo=None, extra_headers=None, **_):
        self.chamadas += 1
        if self.cai_depois_de is not None and self.chamadas > self.cai_depois_de:
            return 0, "sem conexão"
        st, resposta = self.nuvem.rest(metodo, caminho, corpo, extra_headers)
        if metodo == "GET" and isinstance(resposta, list):
            resposta = resposta[:LIMITE_SUPABASE]
        return st, resposta

    def popular(self, leads=3, mensagens=10):
        from motor.util import iso, parse_ts, utcnow
        criados = [self.local.create_lead("+55119%08d" % i, "Lead %d" % i) for i in range(leads)]
        agora = utcnow()
        livres = self.local.rpc("available_slots", {"p_from": iso(agora), "p_to": iso(agora + timedelta(days=14))})
        reserva = self.local.book_slot(criados[0]["id"], parse_ts(livres[0]["starts_at"]))
        self.assertTrue(reserva["ok"])
        self.assertTrue(self.local.reschedule_slot(reserva["appointment_id"], parse_ts(livres[-1]["starts_at"]))["ok"])
        self.local.update_lead(criados[1]["id"], {"stage": "perdido"})
        with self.local._tx() as tx:
            for i in range(mensagens):
                tx.insert("messages", {"lead_id": criados[i % leads]["id"], "direction": "in", "author": "lead",
                                       "body": "msg %d" % i, "wa_id": "WA%d" % i})
        self.local.add_objection(criados[0]["id"], "preco", "caro")
        self.local.enqueue_outbox("+5511900000001", "aviso", criados[1]["id"])
        return criados

    def modo(self):
        return self.config()["banco"]["modo"]

    def assertIguais(self):
        from motor.db_local import TABLES, same_row
        for tabela in TABLES:
            aqui, la = (d.select(tabela, {"order": "id"}) for d in (self.local, self.nuvem))
            self.assertEqual(len(aqui), len(la), tabela)
            if tabela in ("messages", "objections", "funnel_events", "outbox"):
                pares = zip(aqui, la)
            else:
                por_id = {linha["id"]: linha for linha in la}
                pares = [(linha, por_id[linha["id"]]) for linha in aqui]
            for um, outro in pares:
                self.assertTrue(same_row(tabela, um, outro, ("id", "client_key", "updated_at")), (tabela, um, outro))


class Passagem(_Parte2):
    def test_leva_tudo_e_so_entao_troca_de_banco(self):
        self.popular()
        self.assertEqual(parte2.main(["banco"]), 0)
        self.assertEqual(self.modo(), "supabase")
        self.assertIguais()
        self.assertEqual(self.nuvem.get_agent_config()["ai_provider"], "openai")
        self.assertTrue(self.nuvem.get_agent_config()["test_only"])
        self.assertTrue(self.local.path.exists())

    def test_mais_de_mil_mensagens(self):
        self.popular(leads=2, mensagens=2410)   # 1205 de cada lead
        self.assertEqual(parte2.main(["banco"]), 0)
        self.assertIguais()

    def test_queda_em_qualquer_ponto_mantem_o_banco_local_e_a_proxima_tentativa_completa(self):
        self.popular()
        self.assertEqual(parte2.main(["banco"]), 0)
        total, self.chamadas = self.chamadas, 0
        for corte in range(total):
            with self.subTest(corte=corte):
                self.nuvem.path.unlink()
                _comum.atualizar_config({"banco": {"modo": "local"}})
                _comum.salvar_estado({"levando_para": ""})
                self.chamadas, self.cai_depois_de = 0, corte
                self.assertEqual(parte2.main(["banco"]), 1)
                self.assertEqual(self.modo(), "local")
                self.cai_depois_de = None
                self.assertEqual(parte2.main(["banco"]), 0)
                self.assertEqual(self.modo(), "supabase")
                self.assertIguais()

    def test_mudanca_entre_tentativas_vale_a_de_agora(self):
        leads = self.popular()
        self.cai_depois_de = 20
        self.assertEqual(parte2.main(["banco"]), 1)
        self.local.update_lead(leads[2]["id"], {"stage": "qualificado"})
        with self.local._tx() as tx:
            self.assertTrue(tx.delete("availability_rules", {"weekday": "eq.2"}))
        self.cai_depois_de = None
        self.assertEqual(parte2.main(["banco"]), 0)
        self.assertIguais()

    def test_projeto_com_outro_agente_e_recusado_sem_tocar_nele(self):
        self.popular()
        self.nuvem.update("agent_config", {"id": "eq.1"}, {"company": "Outra empresa"})
        self.assertEqual(parte2.main(["banco"]), 1)
        self.assertEqual(self.modo(), "local")
        self.assertEqual(self.nuvem.get_agent_config()["company"], "Outra empresa")
        self.assertEqual(self.nuvem.select("closers"), [])

    def test_motor_ligado_nao_leva(self):
        from motor.lock import InstanceLock
        with InstanceLock(self.base / "motor.lock"):
            self.assertEqual(parte2.main(["banco"]), 1)
        self.assertEqual((self.modo(), self.chamadas), ("local", 0))

    def test_depois_da_troca_a_parte_1_nao_mexe_mais(self):
        self.assertEqual(parte2.main(["banco"]), 0)
        self.assertEqual(rapido.main(["agente"]), 1)
        self.assertEqual(self.modo(), "supabase")

    def test_teste_guiado_volta_a_ser_pedido(self):
        _comum.salvar_estado({"teste_ok": True})
        self.assertEqual(parte2.main(["banco"]), 0)
        self.assertFalse(_comum.load_estado()["teste_ok"])


class ChavesETabelas(base._Pasta):
    def test_chaves_cria_os_tres_campos_sem_apagar_o_que_ja_esta(self):
        self.assertEqual(parte2.main(["chaves"]), 3)
        entrada = self.config()["entrada"]
        self.assertEqual(set(entrada), {c[0] for c in parte2.CAMPOS})
        entrada["SDR_SUPABASE_URL"] = SUPABASE["url"]
        _comum.atualizar_config({"entrada": entrada})
        self.assertEqual(parte2.main(["chaves"]), 3)
        self.assertEqual(self.config()["entrada"]["SDR_SUPABASE_URL"], SUPABASE["url"])

    def test_banco_sem_chaves_para_antes_da_rede(self):
        with mock.patch.object(parte2, "supabase_rest", side_effect=AssertionError("sem rede")):
            self.assertEqual(parte2.main(["banco"]), 3)

    def test_sql_junta_as_migrations_em_ordem(self):
        destino = parte2.escrever_sql()
        texto = destino.read_text(encoding="utf-8")
        posicoes = [texto.index("-- ===== %s =====" % m.name) for m in etapa_banco.migracoes()]
        self.assertTrue(posicoes)
        self.assertEqual(posicoes, sorted(posicoes))
        for m in etapa_banco.migracoes():
            self.assertIn(m.read_text(encoding="utf-8").rstrip(), texto)

    def test_sem_tabelas_entrega_o_sql_e_nao_troca(self):
        _comum.atualizar_config({"supabase": SUPABASE, "banco": {"modo": "local"}})
        with mock.patch.object(parte2, "supabase_rest", return_value=(404, {"code": "PGRST205", "message": "x"})):
            self.assertEqual(parte2.main(["banco"]), 3)
        self.assertTrue((self.base / "banco-setup18.sql").exists())
        self.assertEqual(self.config()["banco"]["modo"], "local")

    def test_projeto_pausado_nao_e_confundido_com_tabela_faltando(self):
        _comum.atualizar_config({"supabase": SUPABASE})
        with mock.patch.object(parte2, "supabase_rest", return_value=(540, "paused")):
            self.assertEqual(parte2.main(["banco"]), 1)
        self.assertFalse((self.base / "banco-setup18.sql").exists())

    def test_trocar_chaves_usa_a_url_colada(self):
        _comum.atualizar_config({"supabase": SUPABASE, "entrada": {"SDR_SUPABASE_URL": "https://outro.supabase.co"}})
        with mock.patch.object(etapa_banco, "main", return_value=2) as credenciais:
            self.assertEqual(parte2.main(["banco", "--trocar-chaves"]), 2)
        self.assertEqual(credenciais.call_args.args[0],
                         ["credenciais", "--trocar-chaves", "--url", "https://outro.supabase.co"])


if __name__ == "__main__":
    unittest.main()
