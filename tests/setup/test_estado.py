"""Situação das 8 Etapas: Parte 1 sem Supabase, Parte 2 e quem já estava instalado antes da divisão."""
import json
import unittest
from unittest import mock

from tests.setup import test_rapido as base

import _comum
import estado

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
EVOLUTION = {"url": "https://evo.exemplo.com", "api_key": "k", "instance": "loja"}
SUPABASE = {"url": "https://abcdefghijklmnopqrst.supabase.co", "service_role_key": "s", "anon_key": "a"}


class Estado(base._Pasta):
    def setUp(self):
        super().setUp()
        for nome in ("CONFIG_PATH", "ESTADO_PATH", "ENTREVISTA_PATH", "WEB_CONFIG_JS"):
            if hasattr(estado, nome):
                p = mock.patch.object(estado, nome, getattr(_comum, nome) if nome != "WEB_CONFIG_JS" else self.base / "config.js")
                p.start()
                self.addCleanup(p.stop)

    def feitas(self):
        return "".join(e[0] for e in estado.avaliar() if e[2])

    def saida(self, *argv):
        with mock.patch("builtins.print") as imprimir:
            estado.main(list(argv))
        return "\n".join(" ".join(map(str, c.args)) for c in imprimir.call_args_list)

    def test_do_zero_comeca_pela_etapa_1_sem_falar_de_supabase_no_proximo_passo(self):
        self.assertEqual(self.feitas(), "")
        self.assertIn("INICIAR SETUP", self.saida("proxima"))

    def test_parte_1_pronta_mostra_como_ligar_e_deixa_a_parte_2_para_depois(self):
        self.gravar_entrevista()
        _comum.atualizar_config({"banco": {"modo": "local"}, "ai": {"provider": "gemini", "api_key": "k"}})
        self.assertEqual(self.feitas(), "1")
        self.assertIn("rapido.py agente", estado.proximo_passo("2"))
        _comum.salvar_estado({"agente_gravado": True})
        self.assertEqual(self.feitas(), "12")
        _comum.atualizar_config({"evolution": EVOLUTION})
        self.assertEqual(self.feitas(), "123")
        texto = self.saida("status")
        self.assertIn("A Parte 1 está pronta", texto)
        self.assertIn("Faça a Parte 2 quando quiser", texto)

    def test_tabelas_criadas_com_dados_ainda_aqui_nao_concluem_a_etapa_4(self):
        self.gravar_entrevista()
        _comum.atualizar_config({"banco": {"modo": "local"}, "ai": {"api_key": "k"}, "evolution": EVOLUTION, "supabase": SUPABASE})
        _comum.salvar_estado({"agente_gravado": True, "banco_migrado": True})
        self.assertEqual(self.feitas(), "123")
        _comum.atualizar_config({"banco": {"modo": "supabase"}})
        self.assertEqual(self.feitas(), "1234")

    def test_instalacao_anterior_continua_concluida(self):
        self.gravar_entrevista()
        _comum.atualizar_config({"ai": {"api_key": "k"}, "evolution": EVOLUTION, "supabase": SUPABASE})
        (self.base / "config.js").write_text("x", encoding="utf-8")
        _comum.salvar_estado({"banco_migrado": True, "dono_email": "a@b.co", "pages_url": "https://x.pages.dev",
                              "servico_instalado": True, "teste_ok": True, "producao_liberada": True})
        self.assertEqual(self.feitas(), "12345678")

    def test_instalacao_anterior_sem_ia_nao_volta_para_o_banco_local(self):
        self.gravar_entrevista()
        _comum.atualizar_config({"supabase": SUPABASE})
        self.assertIn("parte2.py banco", estado.proximo_passo("2"))
        self.assertNotIn("rapido.py agente", estado.proximo_passo("2"))

    def test_json_diz_a_parte(self):
        dados = json.loads(self.saida("status", "--json"))
        etapas = dados["etapas"] if isinstance(dados, dict) else dados
        self.assertEqual([e["parte"] for e in etapas], [1, 1, 1, 2, 2, 2, 2, 2])


if __name__ == "__main__":
    unittest.main()
