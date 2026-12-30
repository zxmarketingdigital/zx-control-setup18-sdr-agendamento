#!/usr/bin/env python3
"""Mostra em que etapa do Setup 18 você está, sem precisar de rede nem de configuração pronta.

Uso:
  python3 setup/estado.py status [--json]    situação das 8 Etapas, em 2 partes, e a próxima ação
  python3 setup/estado.py proxima            só a próxima etapa pendente
  python3 setup/estado.py marcar <chave>     grava uma marca manual (ex.: teste_ok, producao_liberada)
  python3 setup/estado.py limpar <chave>     remove uma marca

Funciona mesmo antes da Etapa 1: sem config/config.json e sem data/entrevista.json, tudo aparece como pendente.
Não depende de PyYAML.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _comum import (  # noqa: E402
    ENTREVISTA_PATH, ESTADO_PATH, ETAPAS, ETAPAS_PARTE_1, WEB_CONFIG_JS, aviso, banco_local, banco_pronto, cfg, erro, gravar_json, ler_json, load_config,
    load_estado, ok, salvar_estado, titulo,
)

MARCAS_VALIDAS = ("banco_migrado", "dono_email", "pages_url", "servico_instalado", "teste_ok", "producao_liberada")

PROXIMO_PASSO = {
    "1": 'Diga "INICIAR SETUP" no Claude Code ou no Codex e responda 4 perguntas (ou rode: python3 setup/rapido.py entrevista --help)',
    "2": "python3 setup/rapido.py chaves\n     depois: python3 setup/rapido.py agente",
    "3": "python3 setup/rapido.py whatsapp",
    "4": "python3 setup/parte2.py chaves\n     depois: python3 setup/parte2.py banco",
    "5": "python3 setup/etapa_banco.py dono\n     depois: python3 setup/etapa_web.py config\n     depois: python3 setup/etapa_web.py deploy",
    "6": "python3 setup/servico.py install",
    "7": "python3 setup/teste_guiado.py",
    "8": "python3 setup/liberar_producao.py",
}
# Quem já tem as chaves do Supabase não volta para o banco local: tabelas, agente e IA são gravados direto nele.
PASSO_2_SUPABASE = "python3 setup/rapido.py chaves\n     depois: python3 setup/parte2.py banco"


def proximo_passo(etapa):
    if etapa == "2" and not banco_local(load_config()) and banco_pronto(load_config()):
        return PASSO_2_SUPABASE
    return PROXIMO_PASSO[etapa]


def _entrevista_ok():
    dados = ler_json(ENTREVISTA_PATH)
    if not isinstance(dados, dict) or not dados:
        return False, "ainda não há data/entrevista.json"
    faltam = [c for c in ("negocio", "nicho", "agente", "dono", "closers") if not dados.get(c)]
    if faltam:
        return False, "entrevista incompleta (falta: %s)" % ", ".join(faltam)
    return True, "%s, nicho %s" % ((dados.get("negocio") or {}).get("empresa", "?"), dados.get("nicho"))


def avaliar():
    """Devolve lista de (id, nome, concluida, detalhe). Só lê arquivos locais."""
    config = load_config()
    estado = load_estado()
    local = banco_local(config)
    resultado = []

    feito, det = _entrevista_ok()
    resultado.append(("1", feito, det))

    no_supabase = not local and banco_pronto(config) and bool(estado.get("banco_migrado"))
    if not cfg(config, "ai", "api_key"):
        resultado.append(("2", False, "falta a chave de IA"))
    elif not (estado.get("agente_gravado") or no_supabase):
        resultado.append(("2", False, "chave de IA ok; falta gravar o agente"))
    else:
        resultado.append(("2", True, "IA (%s) configurada; converse com: python3 -m motor conversa"
                          % cfg(config, "ai", "provider", default="?")))

    evo = all(cfg(config, "evolution", c) for c in ("url", "api_key", "instance"))
    resultado.append(("3", evo, "instância %s" % cfg(config, "evolution", "instance") if evo else "falta ler o QR code"))

    tem_chaves = all(cfg(config, "supabase", c) for c in ("url", "service_role_key", "anon_key"))
    if not tem_chaves:
        det = "dados neste computador; falta criar o projeto Supabase" if local else "faltam as chaves do Supabase"
        resultado.append(("4", False, det))
    elif not estado.get("banco_migrado"):
        resultado.append(("4", False, "chaves ok; falta criar as tabelas"))
    elif local:
        resultado.append(("4", False, "tabelas prontas; falta levar os dados deste computador"))
    else:
        resultado.append(("4", True, "o agente usa o seu Supabase"))

    if not estado.get("dono_email"):
        resultado.append(("5", False, "falta criar o usuário dono"))
    elif not WEB_CONFIG_JS.exists():
        resultado.append(("5", False, "dono %s; falta gerar web/config.js" % estado["dono_email"]))
    elif not estado.get("pages_url"):
        resultado.append(("5", False, "web/config.js gerado; falta publicar no Cloudflare Pages"))
    else:
        resultado.append(("5", True, "%s, dono %s" % (estado["pages_url"], estado["dono_email"])))

    resultado.append(("6", bool(estado.get("servico_instalado")), "serviço instalado" if estado.get("servico_instalado") else "o motor ainda não roda sozinho"))
    resultado.append(("7", bool(estado.get("teste_ok")), "teste guiado aprovado" if estado.get("teste_ok") else "teste guiado ainda não aprovado"))
    resultado.append(("8", bool(estado.get("producao_liberada")), "produção liberada" if estado.get("producao_liberada") else "agente ainda em modo teste"))

    nomes = dict(ETAPAS)
    return [(i, nomes[i], c, d) for i, c, d in resultado]


def cmd_status(args):
    etapas = avaliar()
    proxima = next((e for e in etapas if not e[2]), None)
    if args.json:
        print(json.dumps({
            "etapas": [{"id": i, "parte": 1 if i in ETAPAS_PARTE_1 else 2, "nome": n, "concluida": c, "detalhe": d} for i, n, c, d in etapas],
            "proxima": proxima[0] if proxima else None,
        }, ensure_ascii=False, indent=2))
        return 0
    titulo("Setup 18 — Agente SDR de Agendamento")
    for i, nome, concluida, detalhe in etapas:
        if i == "1":
            print("Parte 1: o agente funcionando neste computador")
        elif i == "4":
            print("\nParte 2: tudo no Supabase, para atender leads de verdade")
        marca = "✅" if concluida else ("👉" if proxima and proxima[0] == i else "⬜")
        print(" %s Etapa %s — %s" % (marca, i, nome))
        print("      %s" % detalhe)
    print()
    if proxima:
        print("Próxima etapa: %s — %s" % (proxima[0], proxima[1]))
        print("Comando: %s" % proximo_passo(proxima[0]))
        if proxima[0] == "4" and banco_local(load_config()):
            print("\nA Parte 1 está pronta: ligue o agente com 'python3 -m motor run' e mande \"oi\" do seu número de teste.\n"
                  "Faça a Parte 2 quando quiser.")
    else:
        ok("Todas as etapas concluídas. O agente está no ar.")
    return 0


def cmd_proxima(args):
    proxima = next((e for e in avaliar() if not e[2]), None)
    if not proxima:
        print("nenhuma")
        return 0
    print("%s\t%s\t%s" % (proxima[0], proxima[1], proximo_passo(proxima[0])))
    return 0


def cmd_marcar(args):
    if args.chave not in MARCAS_VALIDAS:
        erro("Marca desconhecida. Use uma destas: %s" % ", ".join(MARCAS_VALIDAS))
        return 2
    salvar_estado({args.chave: args.valor if args.valor else True})
    ok("Marca '%s' gravada em %s" % (args.chave, ESTADO_PATH))
    return 0


def cmd_limpar(args):
    estado = load_estado()
    if args.chave not in estado:
        aviso("A marca '%s' não existe." % args.chave)
        return 0
    estado.pop(args.chave)
    gravar_json(ESTADO_PATH, estado, 0o600)
    ok("Marca '%s' removida" % args.chave)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("proxima")
    s.set_defaults(fn=cmd_proxima)
    s = sub.add_parser("marcar")
    s.add_argument("chave")
    s.add_argument("valor", nargs="?")
    s.set_defaults(fn=cmd_marcar)
    s = sub.add_parser("limpar")
    s.add_argument("chave")
    s.set_defaults(fn=cmd_limpar)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
