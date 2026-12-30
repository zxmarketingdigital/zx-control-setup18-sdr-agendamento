"""Parte 1: entrevista com 4 respostas, chave de IA fora do chat, agente no banco local e WhatsApp, tudo sem Supabase."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "setup"))

import _comum  # noqa: E402
import etapa_config  # noqa: E402
import rapido  # noqa: E402


def setUpModule():
    from tests.setup import _isolamento
    _isolamento.ligar()


def tearDownModule():
    from tests.setup import _isolamento
    _isolamento.desligar()


class _Pasta(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        base = Path(self.d.name)
        self.entrevista = base / "entrevista.json"
        for nome, valor in (("CONFIG_PATH", base / "config.json"), ("ESTADO_PATH", base / "estado.json"),
                            ("ENTREVISTA_PATH", self.entrevista), ("DATA_DIR", base)):
            for modulo in (_comum, etapa_config):   # etapa_config importa os caminhos pelo nome
                if hasattr(modulo, nome):
                    p = mock.patch.object(modulo, nome, valor)
                    p.start()
                    self.addCleanup(p.stop)
        self.base = base

    def config(self):
        return json.loads((self.base / "config.json").read_text(encoding="utf-8"))

    def gravar_entrevista(self):
        dados = rapido.montar_entrevista("servicos-consultoria", "Clínica Sorriso", "Implante dentário", "Marina",
                                         "+55 11 98888-7777")
        self.entrevista.write_text(json.dumps(dados), encoding="utf-8")
        return dados


class Entrevista(_Pasta):
    def test_quatro_respostas_viram_entrevista_valida(self):
        dados = rapido.montar_entrevista("imobiliaria", "Casa Nova", "Venda de apartamentos na planta", "Marina",
                                         "+55 (11) 98888-7777", provider="openai")
        self.assertEqual(etapa_config.validar_entrevista(dados), [])
        self.assertEqual(dados["dono"]["whatsapp"], "+5511988887777")
        self.assertEqual(dados["closers"][0]["whatsapp"], "+5511988887777")
        self.assertEqual(dados["telefones_teste"], ["+5511988887777"])
        self.assertEqual(dados["ia"]["provider"], "openai")

    def test_horario_padrao_nao_e_compartilhado(self):
        dados = rapido.montar_entrevista("seguros", "X", "Y", "Z", "+5511988887777")
        dados["closers"][0]["horarios"][0]["inicio"] = "10:00"
        self.assertEqual(rapido.HORARIO_PADRAO[0]["inicio"], "09:00")

    def test_payload_do_banco_sai_em_modo_teste_com_o_dono(self):
        payload = etapa_config.montar(self.gravar_entrevista())
        self.assertEqual(payload["agent_config"]["test_phones"], ["+5511988887777"])
        self.assertEqual(payload["closers"][0]["name"], "Marina")
        self.assertNotIn("test_only", payload["agent_config"])

    def test_comando_grava_e_nao_sobrescreve(self):
        argv = ["entrevista", "--nicho", "veiculos", "--empresa", "Auto Sul", "--oferta", "Seminovos revisados",
                "--nome", "Rui", "--whatsapp", "+5511988887777"]
        self.assertEqual(rapido.main(argv), 0)
        self.assertEqual(json.loads(self.entrevista.read_text(encoding="utf-8"))["nicho"], "veiculos")
        self.assertEqual(rapido.main(argv), 1)
        self.assertEqual(rapido.main(argv + ["--sobrescrever"]), 0)

    def test_telefone_sem_ddi_e_recusado_sem_gravar(self):
        argv = ["entrevista", "--nicho", "veiculos", "--empresa", "Auto Sul", "--oferta", "Seminovos",
                "--nome", "Rui", "--whatsapp", "11988887777"]
        self.assertEqual(rapido.main(argv), 2)
        self.assertFalse(self.entrevista.exists())

    def test_nicho_invalido_e_valor_de_exemplo_nao_gravam(self):
        base = ["--empresa", "Auto Sul", "--oferta", "Seminovos", "--nome", "Rui"]
        self.assertEqual(rapido.main(["entrevista", "--nicho", "padaria", "--whatsapp", "+5511988887777"] + base), 1)
        self.assertEqual(rapido.main(["entrevista", "--nicho", "veiculos", "--whatsapp", "+5511999990000"] + base), 1)
        self.assertFalse(self.entrevista.exists())


class Chaves(_Pasta):
    def test_pede_so_a_chave_de_ia(self):
        with mock.patch("sys.stdout") as saida:
            self.assertEqual(rapido.main(["chaves"]), 3)
        self.assertEqual(self.config()["entrada"], {"SDR_AI_API_KEY": ""})
        impresso = "".join(str(c.args[0]) for c in saida.write.call_args_list if c.args)
        for palavra in ("SUPABASE", "Supabase", "EVOLUTION"):
            self.assertNotIn(palavra, impresso)

    def test_nunca_apaga_o_que_o_aluno_colou_nem_imprime(self):
        rapido.main(["chaves"])
        cfg = self.config()
        cfg["entrada"]["SDR_AI_API_KEY"] = "segredo-de-teste-123456"
        (self.base / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        with mock.patch("sys.stdout") as saida:
            rapido.main(["chaves"])
        impresso = "".join(str(c.args[0]) for c in saida.write.call_args_list if c.args)
        self.assertNotIn("segredo-de-teste", impresso)
        self.assertEqual(self.config()["entrada"]["SDR_AI_API_KEY"], "segredo-de-teste-123456")

    def test_tudo_preenchido_sai_zero(self):
        rapido.main(["chaves"])
        cfg = self.config()
        for var in cfg["entrada"]:
            cfg["entrada"][var] = cfg["entrada"][var] or "valor-%s" % var
        (self.base / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(rapido.main(["chaves"]), 0)

    def test_chave_ja_gravada_no_config_nao_volta_para_entrada(self):
        _comum.atualizar_config({"ai": {"api_key": "ja-gravada"}})
        self.assertEqual(rapido.main(["chaves"]), 0)
        self.assertNotIn("SDR_AI_API_KEY", self.config().get("entrada") or {})

    def test_url_de_exemplo_da_evolution_nao_conta_como_configurada(self):
        _comum.atualizar_config({"supabase": {"url": ""}})   # parte do exemplo, que já traz evolution.url
        self.assertTrue(_comum.load_config()["evolution"]["url"])
        self.assertIn("SDR_EVOLUTION_URL", [c[0] for c in rapido.faltando(_comum.load_config(), rapido.CAMPOS_WHATSAPP)])

    def test_json_invalido_nao_e_sobrescrito(self):
        (self.base / "config.json").write_text("{quebrado", encoding="utf-8")
        self.assertEqual(rapido.main(["chaves"]), 1)
        self.assertEqual((self.base / "config.json").read_text(encoding="utf-8"), "{quebrado")


class Agente(_Pasta):
    """Etapa 2: tudo no arquivo deste computador, sem uma chamada de rede."""

    def setUp(self):
        super().setUp()
        rede = mock.patch.object(_comum, "http_json", side_effect=AssertionError("a Parte 1 não usa a rede aqui"))
        rede.start()
        self.addCleanup(rede.stop)

    def preparar(self, provider="openai", chave="chave-de-teste-123"):
        dados = rapido.montar_entrevista("seguros", "Casa Nova", "Seguro residencial", "Marina", "+5511988887777",
                                         provider=provider)
        self.entrevista.write_text(json.dumps(dados), encoding="utf-8")
        _comum.atualizar_config({"entrada": {"SDR_AI_API_KEY": chave}})
        return dados

    def banco(self):
        return _comum.abrir_banco_local()

    def test_sem_entrevista_para(self):
        self.assertEqual(rapido.main(["agente"]), 1)
        self.assertFalse(self.banco().path.exists())

    def test_sem_chave_de_ia_para(self):
        self.gravar_entrevista()
        self.assertEqual(rapido.main(["agente"]), 3)
        self.assertFalse(self.banco().path.exists())

    def test_grava_agente_agenda_e_provedor_escolhido(self):
        self.preparar()
        self.assertEqual(rapido.main(["agente"]), 0)
        self.assertEqual(self.config()["banco"], {"modo": "local"})
        agente = self.banco().get_agent_config()
        self.assertEqual((agente["company"], agente["ai_provider"], agente["test_only"], agente["test_phones"]),
                         ("Casa Nova", "openai", True, ["+5511988887777"]))
        self.assertEqual([c["name"] for c in self.banco().list_closers()], ["Marina"])
        self.assertEqual(self.config()["ai"]["provider"], "openai")
        self.assertTrue(_comum.load_estado()["agente_gravado"])

    def test_rodar_de_novo_aplica_a_entrevista_editada(self):
        dados = self.preparar()
        rapido.main(["agente"])
        dados["negocio"]["empresa"] = "Casa Velha"
        dados["closers"][0]["nome"] = "Rui"
        dados["ia"]["provider"] = "anthropic"
        self.entrevista.write_text(json.dumps(dados), encoding="utf-8")
        self.assertEqual(rapido.main(["agente"]), 0)
        agente = self.banco().get_agent_config()
        self.assertEqual((agente["company"], agente["ai_provider"]), ("Casa Velha", "anthropic"))
        self.assertEqual([c["name"] for c in self.banco().list_closers()], ["Rui"])

    def test_banco_apagado_recebe_de_novo_o_provedor_da_chave(self):
        self.preparar()
        rapido.main(["agente"])
        self.banco().path.unlink()
        self.assertEqual(rapido.main(["agente"]), 0)
        self.assertEqual(self.banco().get_agent_config()["ai_provider"], "openai")

    def test_instalacao_no_supabase_nao_volta_para_o_banco_local(self):
        self.preparar()
        _comum.atualizar_config({"supabase": {"url": "https://abcdefghijklmnopqrst.supabase.co", "service_role_key": "s"}})
        self.assertEqual(rapido.main(["agente"]), 1)
        self.assertNotEqual((self.config().get("banco") or {}).get("modo"), "local")

    def test_o_que_e_da_parte_2_recusa_com_o_proximo_passo(self):
        import liberar_producao
        import teste_guiado
        self.preparar()
        rapido.main(["agente"])
        self.assertNotEqual(liberar_producao.main([]), 0)
        self.assertNotEqual(teste_guiado.main([]), 0)
        self.assertNotEqual(etapa_config.main(["web-js"]), 0)
        self.assertTrue(self.banco().get_agent_config()["test_only"])


class WhatsApp(_Pasta):
    CHAVES = {"SDR_EVOLUTION_URL": "https://evo.exemplo.com", "SDR_EVOLUTION_API_KEY": "k", "SDR_EVOLUTION_INSTANCE": "loja"}

    def test_sem_os_dados_cria_os_campos_e_para(self):
        with mock.patch.object(etapa_config, "main") as cfg_main:
            self.assertEqual(rapido.main(["whatsapp"]), 3)
        cfg_main.assert_not_called()
        self.assertEqual(self.config()["entrada"], {"SDR_EVOLUTION_URL": "", "SDR_EVOLUTION_API_KEY": "",
                                                    "SDR_EVOLUTION_INSTANCE": rapido.INSTANCIA_PADRAO})

    def test_usa_url_e_instancia_do_bloco_entrada(self):
        _comum.atualizar_config({"entrada": self.CHAVES})
        with mock.patch.object(etapa_config, "main", return_value=0) as cfg_main:
            self.assertEqual(rapido.main(["whatsapp"]), 0)
        self.assertEqual(cfg_main.call_args.args[0],
                         ["evolution", "--criar", "--url", "https://evo.exemplo.com", "--instance", "loja"])

    def test_ja_configurado_nao_troca_url_nem_instancia(self):
        _comum.atualizar_config({"evolution": {"url": "https://a.com", "api_key": "k", "instance": "x"},
                                 "entrada": {"SDR_EVOLUTION_URL": "https://b.com", "SDR_EVOLUTION_INSTANCE": "y"}})
        with mock.patch.object(etapa_config, "main", return_value=0) as cfg_main:
            rapido.main(["whatsapp", "--permitir-http"])
        self.assertEqual(cfg_main.call_args.args[0], ["evolution", "--criar", "--permitir-http"])

    def test_falha_devolve_codigo(self):
        _comum.atualizar_config({"entrada": self.CHAVES})
        with mock.patch.object(etapa_config, "main", return_value=2):
            self.assertEqual(rapido.main(["whatsapp"]), 2)


class AvisoDoTeste(_Pasta):
    def _avisos(self, estado):
        _comum.salvar_estado(estado)
        with mock.patch.object(etapa_config, "aviso") as aviso:
            etapa_config._invalidar_teste("A IA")
        self.assertFalse(_comum.load_estado().get("teste_ok"))
        return [c.args[0] for c in aviso.call_args_list]

    def test_primeira_instalacao_nao_pede_refazer_teste(self):
        self.assertEqual(self._avisos({}), [])

    def test_com_teste_aprovado_avisa(self):
        avisos = self._avisos({"teste_ok": True})
        self.assertTrue(any("teste guiado precisa rodar de novo" in a for a in avisos))


if __name__ == "__main__":
    unittest.main()
