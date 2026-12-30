#!/usr/bin/env python3
"""Parte 1 do Setup 18: o agente funcionando em 3 Etapas, sem Supabase, com os dados neste computador.

Subcomandos:
  entrevista   Etapa 1: grava data/entrevista.json só com o essencial (nicho, negócio, seu nome e WhatsApp)
  chaves       cria (ou confere) o bloco "entrada" em config/config.json, onde você cola a chave de IA
  agente       Etapa 2: grava o agente e a IA no banco local; já dá para conversar com ele no terminal
  whatsapp     Etapa 3: pede os dados da Evolution API no mesmo bloco e conecta o número do agente (QR code)

A situação de cada Etapa aparece em: python3 setup/estado.py status
Supabase, painel, página pública, serviço e liberação para leads são a Parte 2 (setup/parte2.py).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _comum  # noqa: E402
import etapa_config  # noqa: E402
from _comum import (  # noqa: E402
    aviso, cfg, entrada_externa, erro, gravar_json, info, ler_json, load_config, load_estado, normalizar_telefone, ok,
    python_cmd, salvar_estado, telefone_valido, titulo,
)

INSTANCIA_PADRAO = "sdr-agendamento"
HORARIO_PADRAO = [{"dias": ["seg", "ter", "qua", "qui", "sex"], "inicio": "09:00", "fim": "18:00"}]

# (variável, o que é, onde achar, caminho já gravado no config.json). Nenhum valor é impresso, só se está preenchido.
CAMPO_IA = ("SDR_AI_API_KEY", "chave de IA do provedor escolhido", "painel do provedor (Gemini, OpenAI ou Anthropic)",
            ("ai", "api_key"))
CAMPOS_WHATSAPP = [
    # O config de exemplo já traz evolution.url (localhost); a URL só conta como gravada junto com a chave.
    ("SDR_EVOLUTION_URL", "URL da sua Evolution API", "ex.: http://localhost:8080 ou https://evolution.seudominio.com",
     ("evolution", "api_key")),
    ("SDR_EVOLUTION_API_KEY", "chave (apikey) da Evolution", "a AUTHENTICATION_API_KEY da sua Evolution",
     ("evolution", "api_key")),
    ("SDR_EVOLUTION_INSTANCE", "nome da instância do WhatsApp do agente", "pode deixar o sugerido",
     ("evolution", "instance")),
]
SUGERIDOS = {"SDR_EVOLUTION_INSTANCE": INSTANCIA_PADRAO}


# ------------------------------------------------------------------ chaves num arquivo só

def _entrada(config):
    bloco = config.get("entrada") if isinstance(config, dict) else None
    return bloco if isinstance(bloco, dict) else {}


def faltando(config, campos):
    """Campos que não estão nem gravados no config.json nem preenchidos no bloco "entrada"."""
    entrada = _entrada(config)
    return [c for c in campos if not cfg(config, *c[3]) and not str(entrada.get(c[0]) or "").strip()]


def preparar_chaves(campos, cabecalho):
    """Cria os campos vazios no bloco "entrada" e mostra o que falta. Devolve a lista do que falta, ou None se o
    config.json está ilegível."""
    if _comum._arquivo_invalido(_comum.CONFIG_PATH):
        erro("O arquivo %s está com JSON inválido (vírgula sobrando ou aspas faltando?). Corrija e rode de novo."
             % _comum.CONFIG_PATH)
        return None
    config = load_config()
    entrada = _entrada(config)
    novos = {c[0]: SUGERIDOS.get(c[0], "") for c in campos if c[0] not in entrada and not cfg(config, *c[3])}
    if novos:
        _comum.atualizar_config({"entrada": novos})  # só acrescenta campos vazios: nunca apaga o que você já colou
        config = load_config()
    faltam = faltando(config, campos)
    titulo(cabecalho)
    for campo in campos:
        falta = campo in faltam
        print(" %s %-30s %s" % ("⬜" if falta else "✅", campo[0], campo[1]))
        if falta:
            print("      onde achar: %s" % campo[2])
    print()
    return faltam


def onde_colar(o_que):
    info("Abra o arquivo %s no seu editor (fora do chat), cole %s entre as aspas do bloco \"entrada\" e salve. "
         "Depois rode este comando de novo." % (_comum.CONFIG_PATH, o_que))
    info("O arquivo fica só no seu computador e não vai para o Git. Nunca cole as chaves no chat.")


def cmd_chaves(args):
    faltam = preparar_chaves([CAMPO_IA], "Chave de IA")   # as da Evolution só entram na Etapa 3
    if faltam is None:
        return 1
    if faltam:
        onde_colar("a chave de IA")
        return 3
    ok("Chave de IA preenchida. Próximo: %s setup/rapido.py agente" % python_cmd())
    return 0


# ------------------------------------------------------------------ Etapa 1

def montar_entrevista(nicho, empresa, oferta, nome, whatsapp, provider="gemini", agente="Ana", email=""):
    """Entrevista completa a partir de 4 respostas. Você é o dono, o closer e o número de teste; agenda seg a sex,
    9h às 18h, calls de 30 min. Para mudar algo na Parte 1, edite data/entrevista.json e rode 'agente' de novo; na
    Parte 2, use o painel."""
    fone = normalizar_telefone(whatsapp)
    return {
        "negocio": {"empresa": str(empresa or "").strip(), "oferta": str(oferta or "").strip(), "descricao": ""},
        "nicho": nicho,
        "agente": {"nome": str(agente or "Ana").strip(), "tom_extra": ""},
        "dono": {"whatsapp": fone, "email": str(email or "").strip()},
        "conhecimento_extra": "",
        "qualificacao": {"perguntas": None, "desqualificar": None},
        "closers": [{"nome": str(nome or "").strip(), "whatsapp": fone, "email": str(email or "").strip(), "peso": 1,
                     "horarios": [dict(h) for h in HORARIO_PADRAO]}],
        "agenda": {"duracao_min": 30, "intervalo_min": 10, "passo_min": 30, "antecedencia_h": 2, "dias_a_frente": 14,
                   "fuso": "America/Sao_Paulo", "distribuicao": "rodizio", "pagina_publica": True, "slug": "agendar"},
        "telefones_teste": [fone],
        "ia": {"provider": provider},
    }


def cmd_entrevista(args):
    destino = Path(_comum.ENTREVISTA_PATH)
    if destino.exists() and not args.sobrescrever:
        erro("%s já existe. Para recomeçar a entrevista, rode de novo com --sobrescrever." % destino)
        return 1
    if not telefone_valido(normalizar_telefone(args.whatsapp)):
        erro("WhatsApp precisa estar no formato internacional com +, por exemplo +5511999990000.")
        return 2
    dados = montar_entrevista(args.nicho, args.empresa, args.oferta, args.nome, args.whatsapp,
                              provider=args.provider, agente=args.agente, email=args.email)
    problemas = etapa_config.validar_entrevista(dados)
    if problemas:
        erro("Faltou ajustar %d resposta(s):" % len(problemas))
        for p in problemas:
            print("      - %s" % p)
        return 1
    gravar_json(destino, dados)
    ok("Entrevista gravada: %s (%s), agente %s, provedor de IA %s" % (
        dados["negocio"]["empresa"], args.nicho, dados["agente"]["nome"], args.provider))
    info("Você é o closer e o número de teste. Agenda padrão: seg a sex, 9h às 18h, calls de 30 min (ajustável depois).")
    info("Próximo: %s setup/rapido.py chaves" % python_cmd())
    return 0


# ------------------------------------------------------------------ Etapa 2

def entrevista_pronta():
    """A entrevista válida da Etapa 1, ou None (já com o aviso na tela)."""
    entrevista = ler_json(_comum.ENTREVISTA_PATH)
    if isinstance(entrevista, dict) and entrevista and not etapa_config.validar_entrevista(entrevista):
        return entrevista
    erro("Faça a Etapa 1 primeiro: %s setup/rapido.py entrevista ..." % python_cmd())
    return None


def igualar_provedor(config):
    """O motor lê o provedor no banco, e um banco novo nasce com 'gemini': grava lá o provedor da chave do config.json."""
    provedor = cfg(config, "ai", "provider")
    st, lido = _comum.banco_rest(config, "GET", "/agent_config?select=ai_provider&id=eq.1")
    if st == 200 and lido and lido[0].get("ai_provider") == provedor:
        return 0
    st, corpo = _comum.banco_rest(config, "PATCH", "/agent_config?id=eq.1", {"ai_provider": provedor})
    if st == 200 and corpo:
        return 0
    erro("Não consegui gravar o provedor de IA no banco (HTTP %s). Rode este comando de novo." % st)
    return 1


def configurar_ia(entrevista):
    """Grava provedor e chave de IA quando faltam ou mudaram (na entrevista ou no bloco "entrada")."""
    config = load_config()
    provedor = (entrevista.get("ia") or {}).get("provider") or "gemini"
    gravada, colada = cfg(config, "ai", "api_key", default=""), entrada_externa("SDR_AI_API_KEY")
    if gravada and colada in ("", gravada) and cfg(config, "ai", "provider") == provedor:
        return igualar_provedor(config)
    return etapa_config.main(["ia", "--provider", provedor])


def cmd_agente(args):
    entrevista = entrevista_pronta()
    if entrevista is None:
        return 1
    config = load_config()
    if not _comum.banco_local(config) and _comum.banco_pronto(config):
        erro("Esta instalação já usa o Supabase. Veja o próximo passo com: %s setup/estado.py status" % python_cmd())
        return 1
    if faltando(config, [CAMPO_IA]):
        erro("Falta a chave de IA. Rode: %s setup/rapido.py chaves" % python_cmd())
        return 3
    _comum.atualizar_config({"banco": {"modo": "local"}})
    # Na Parte 1 só a entrevista configura o agente: rodar de novo aplica o que mudou nela.
    codigo = etapa_config.main(["banco", "--sobrescrever", "--desativar-fora"]) or configurar_ia(entrevista)
    if codigo != 0:
        return codigo
    salvar_estado({"agente_gravado": True})
    titulo("Converse com o seu agente agora (ainda sem WhatsApp)")
    print("  %s -m motor conversa" % python_cmd())
    print("  Escreva como se você fosse o cliente e tente marcar uma call. Nada sai para o WhatsApp.")
    print("  Gostou? Conecte o número do agente: %s setup/rapido.py whatsapp" % python_cmd())
    return 0


# ------------------------------------------------------------------ Etapa 3

def como_ligar():
    dados = ler_json(_comum.ENTREVISTA_PATH)
    fone = ((dados.get("dono") or {}).get("whatsapp") if isinstance(dados, dict) else "") or "seu número"
    print("  1. Ligue o motor e deixe rodando: %s -m motor run" % python_cmd())
    print("  2. Do seu WhatsApp (%s), mande \"oi\" para o número do agente." % fone)
    print("     O agente só responde os números de teste até você liberar a produção.")


def cmd_whatsapp(args):
    if not load_estado().get("agente_gravado"):
        aviso("A Etapa 2 (IA e conversa de teste) ainda não terminou; o motor só responde depois dela.")
    faltam = preparar_chaves(CAMPOS_WHATSAPP, "Chaves da Evolution (WhatsApp)")
    if faltam is None:
        return 1
    if faltam:
        onde_colar("os dados da Evolution")
        return 3
    config = load_config()
    entrada = _entrada(config)
    argv = ["evolution", "--criar"] + (["--permitir-http"] if args.permitir_http else [])
    url = str(entrada.get("SDR_EVOLUTION_URL") or "").strip()
    instancia = str(entrada.get("SDR_EVOLUTION_INSTANCE") or "").strip()
    if url and not cfg(config, "evolution", "api_key"):
        argv += ["--url", url]   # o config de exemplo já traz uma URL padrão; a que você colou vale mais
    if instancia and not cfg(config, "evolution", "instance"):
        argv += ["--instance", instancia]
    codigo = etapa_config.main(argv)
    if codigo != 0:
        return codigo
    titulo("Pronto para o primeiro \"oi\"")
    como_ligar()
    print("  O número do agente precisa ser diferente do seu: é por ele que você testa.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("entrevista", help="grava a entrevista com 4 respostas e padrões para o resto")
    s.add_argument("--nicho", required=True, help="imobiliaria, veiculos, seguros, saude-clinica ou servicos-consultoria")
    s.add_argument("--empresa", required=True, help="nome do negócio")
    s.add_argument("--oferta", required=True, help="o que você vende, em uma frase")
    s.add_argument("--nome", required=True, help="seu nome (você atende as calls)")
    s.add_argument("--whatsapp", required=True, help="seu WhatsApp com DDI, ex.: +5511999990000")
    s.add_argument("--provider", default="gemini", choices=etapa_config.PROVIDERS)
    s.add_argument("--agente", default="Ana", help="nome do agente no WhatsApp (padrão: Ana)")
    s.add_argument("--email", default="", help="seu e-mail (opcional; vira o login do painel depois)")
    s.add_argument("--sobrescrever", action="store_true")
    s.set_defaults(fn=cmd_entrevista)
    s = sub.add_parser("chaves")
    s.set_defaults(fn=cmd_chaves)
    s = sub.add_parser("agente")
    s.set_defaults(fn=cmd_agente)
    s = sub.add_parser("whatsapp")
    s.add_argument("--permitir-http", action="store_true", help="Evolution em http:// fora deste computador (rede privada sua)")
    s.set_defaults(fn=cmd_whatsapp)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
