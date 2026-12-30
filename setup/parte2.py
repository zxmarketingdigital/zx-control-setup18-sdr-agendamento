#!/usr/bin/env python3
"""Parte 2 do Setup 18, Etapa 4: leva o agente deste computador para o seu Supabase.

Subcomandos:
  chaves   cria (ou confere) os 3 campos do Supabase no bloco "entrada" de config/config.json
  banco    guarda as chaves, prepara o SQL para colar no SQL Editor, confere as tabelas e leva a configuração e as
           conversas da Parte 1; só no fim o agente passa a usar o Supabase

Pode rodar 'banco' quantas vezes precisar: ele continua de onde parou. Até a última conferência o agente segue no
banco local, e o arquivo local nunca é apagado. Não precisa de Supabase CLI.
Depois vêm: usuário dono, painel, serviço, teste guiado e produção (python3 setup/estado.py status).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _comum  # noqa: E402
import etapa_banco  # noqa: E402
import etapa_config  # noqa: E402
import rapido  # noqa: E402
from _comum import (  # noqa: E402
    aviso, cfg, erro, gravar_atomico, info, load_config, load_estado, ok, python_cmd, q, salvar_estado, supabase_rest,
    titulo,
)

CAMPOS = [
    ("SDR_SUPABASE_URL", "URL do projeto Supabase", "Supabase > Project Settings > API > Project URL", ("supabase", "url")),
    ("SDR_SUPABASE_ANON_KEY", "chave anon (pública)", "Supabase > Project Settings > API Keys > anon / publishable",
     ("supabase", "anon_key")),
    ("SDR_SUPABASE_SERVICE_ROLE_KEY", "chave service_role (secreta)",
     "Supabase > Project Settings > API Keys > service_role / secret", ("supabase", "service_role_key")),
]
LOTE = 200          # linhas por gravação
LOTE_LEADS = 40     # ids de lead por endereço (a URL tem tamanho máximo)
PAGINA = 1000       # o Supabase devolve no máximo 1000 linhas por leitura


class Parou(Exception):
    """A passagem parou antes de trocar de banco; a mensagem vai para o aluno."""


def cmd_chaves(args):
    faltam = rapido.preparar_chaves(CAMPOS, "Chaves do Supabase")
    if faltam is None:
        return 1
    if not faltam:
        ok("Chaves do Supabase preenchidas. Próximo: %s setup/parte2.py banco" % python_cmd())
        return 0
    info("Use um projeto Supabase NOVO, só para este setup. O plano gratuito aceita um número limitado de projetos ativos: "
         "se você já chegou no limite, pause um que não usa (supabase.com/pricing mostra o limite atual).")
    rapido.onde_colar("cada valor")
    return 3


# ------------------------------------------------------------------ SQL único para o SQL Editor

def escrever_sql():
    """Junta as migrations, em ordem, num arquivo só para colar no SQL Editor (uma Run). Devolve o caminho ou None."""
    arquivos = etapa_banco.migracoes()
    if not arquivos:
        erro("Não encontrei supabase/migrations/*.sql. Atualize o repositório com 'git pull'.")
        return None
    perigos = etapa_banco.perigos_das(arquivos)
    if perigos:
        etapa_banco.recusar_destrutivas(perigos)
        return None
    partes = ["-- ===== %s =====\n%s\n" % (a.name, Path(a).read_text(encoding="utf-8").rstrip()) for a in arquivos]
    destino = _comum.DATA_DIR / "banco-setup18.sql"
    gravar_atomico(destino, "\n".join(partes) + "\n", 0o644)
    return destino


def _instrucoes_sql(destino):
    titulo("Falta criar as tabelas no Supabase (1 minuto)")
    print("  1. No Supabase, abra o seu projeto > SQL Editor > New query.")
    print("  2. Abra o arquivo %s no seu editor, copie TODO o conteúdo, cole no SQL Editor e clique em Run." % destino)
    print("  3. Deve aparecer \"Success. No rows returned\". Se aparecer que o projeto já tem tabela de outro sistema,")
    print("     crie um projeto Supabase novo, troque URL e chaves no bloco \"entrada\" e rode de novo com --trocar-chaves.")
    print("  4. Volte aqui e rode de novo: %s setup/parte2.py banco" % python_cmd())


# ------------------------------------------------------------------ passagem dos dados

def _chamar(config, metodo, caminho, corpo=None, prefer=None):
    st, resposta = supabase_rest(config, metodo, caminho, corpo, extra_headers={"Prefer": prefer} if prefer else None)
    if st == 0:
        raise Parou("A conexão com o Supabase caiu no meio da passagem: %s" % resposta)
    if st not in (200, 201, 204):
        tabela = caminho.lstrip("/").split("?")[0]
        raise Parou("O Supabase não aceitou a tabela %s (HTTP %s): %s" % (tabela, st, str(resposta)[:200]))
    return resposta


def _ler_tudo(config, tabela, filtro="", ordem="id"):
    linhas = []
    while True:
        pagina = _chamar(config, "GET", "/%s?select=*%s&order=%s&limit=%d&offset=%d"
                         % (tabela, filtro, ordem, PAGINA, len(linhas))) or []
        linhas.extend(pagina)
        if len(pagina) < PAGINA:
            return linhas


def _lotes(linhas, tamanho):
    return [linhas[i:i + tamanho] for i in range(0, len(linhas), tamanho)]


def _gravar(config, tabela, linhas, chave="id"):
    """Grava pela chave: linha que já foi numa tentativa anterior é atualizada, nunca duplicada."""
    for lote in _lotes(linhas, LOTE):
        _chamar(config, "POST", "/%s?on_conflict=%s" % (tabela, chave), lote, "resolution=merge-duplicates,return=minimal")


def _filtro_leads(ids):
    return "&lead_id=in.(%s)" % ",".join(q(i) for i in ids)


def _conferir_destino(config):
    """Só leva para um projeto vazio deste setup, ou para o que uma tentativa anterior começou a encher."""
    url = cfg(config, "supabase", "url")
    if load_estado().get("levando_para") == url:
        return
    agente = _chamar(config, "GET", "/agent_config?select=company&id=eq.1")
    if (agente and agente[0].get("company")) or any(
            _chamar(config, "GET", "/%s?select=id&limit=1" % t) for t in ("closers", "leads")):
        raise Parou("Este projeto Supabase já tem um agente configurado. Para não misturar os dados, use um projeto novo: "
                    "troque URL e chaves no bloco \"entrada\" e rode de novo com --trocar-chaves.")
    salvar_estado({"levando_para": url})


def _sem_id(linhas):
    """Tabelas numeradas pelo banco: o número é do Supabase."""
    return [{k: v for k, v in linha.items() if k != "id"} for linha in linhas]


def levar_dados(config, local):
    """Copia o banco local para o Supabase e confere linha a linha. Devolve {tabela: quantidade}."""
    from motor.db_local import only_known, same_row

    _conferir_destino(config)
    dados = {t: local.select(t, {"order": "id"}) for t in (
        "agent_config", "schedule_settings", "closers", "availability_rules", "blocks", "leads", "appointments",
        "messages", "objections", "funnel_events", "outbox")}
    # Encerradas antes das ativas: o banco recusa duas calls ativas do mesmo lead, mesmo por um instante.
    dados["appointments"].sort(key=lambda a: a["status"] in ("agendado", "confirmado"))
    for linha in dados["outbox"]:
        linha["client_key"] = linha.get("client_key") or "parte1-%s" % linha["id"]

    com_id = ("agent_config", "schedule_settings", "closers", "availability_rules", "blocks", "leads", "appointments")
    for tabela in com_id:
        _gravar(config, tabela, dados[tabela])
    # Horário ou bloqueio tirado depois de uma tentativa que parou no meio não pode continuar valendo no Supabase.
    for tabela in ("availability_rules", "blocks"):
        ids = {linha["id"] for linha in dados[tabela]}
        for sobra in [r["id"] for r in _ler_tudo(config, tabela) if r["id"] not in ids]:
            _chamar(config, "DELETE", "/%s?id=eq.%s" % (tabela, q(sobra)), prefer="return=minimal")
    # Gravar a call muda o estágio do lead lá (gatilho do banco): devolve o estágio que ele tinha aqui.
    for lead in dados["leads"]:
        _chamar(config, "PATCH", "/leads?id=eq.%s" % q(lead["id"]),
                {"stage": lead["stage"], "closer_id": lead["closer_id"]}, "return=minimal")
    _gravar(config, "outbox", _sem_id(dados["outbox"]), "client_key")
    # Sem chave própria: apaga o que uma tentativa anterior deixou DESTES leads e grava tudo de novo, na ordem.
    leads = [lead["id"] for lead in dados["leads"]]
    for tabela in ("messages", "objections", "funnel_events"):
        for lote in _lotes(leads, LOTE_LEADS):
            _chamar(config, "DELETE", "/%s?%s" % (tabela, _filtro_leads(lote)[1:]), prefer="return=minimal")
        for lote in _lotes(_sem_id(dados[tabela]), LOTE):
            _chamar(config, "POST", "/%s" % tabela, lote, "return=minimal")

    # Conferência: relê tudo do Supabase antes de trocar de banco.
    for tabela in com_id:
        la = {linha["id"]: linha for linha in _ler_tudo(config, tabela)}
        if not all(linha["id"] in la and same_row(tabela, linha, only_known(tabela, la[linha["id"]]))
                   for linha in dados[tabela]):
            raise Parou("A conferência da tabela %s não bateu com os dados deste computador." % tabela)
    chaves = {linha["client_key"] for linha in _ler_tudo(config, "outbox")}
    if not all(linha["client_key"] in chaves for linha in dados["outbox"]):
        raise Parou("A conferência da fila de mensagens não bateu com os dados deste computador.")
    for tabela in ("messages", "objections", "funnel_events"):
        total = sum(len(_ler_tudo(config, tabela, _filtro_leads(lote))) for lote in _lotes(leads, LOTE_LEADS))
        if total != len(dados[tabela]):
            raise Parou("A conferência da tabela %s não bateu: %d aqui, %d no Supabase." % (tabela, len(dados[tabela]), total))
    return {tabela: len(linhas) for tabela, linhas in dados.items()}


def _levar_e_trocar():
    local = _comum.abrir_banco_local()   # também deixa a pasta motor/ importável
    from motor.http import HttpError, NetworkError
    from motor.lock import InstanceLock, LockError

    if not local.path.exists():
        erro("Não encontrei os dados da Parte 1 (%s). Rode: %s setup/rapido.py agente" % (local.path, python_cmd()))
        return 1
    try:
        with InstanceLock(_comum.DATA_DIR / "motor.lock"):   # motor parado: nada muda aqui enquanto os dados vão
            info("Levando os dados deste computador para o Supabase...")
            total = levar_dados(load_config(), local)
            salvar_estado({"teste_ok": False, "agente_gravado": True})
            _comum.atualizar_config({"banco": {"modo": "supabase"}})   # último passo: a partir daqui o motor usa o Supabase
    except LockError:
        erro("O motor está ligado. Pare-o (Ctrl+C no terminal dele, ou %s setup/servico.py stop) e rode este comando de novo."
             % python_cmd())
        return 1
    except (Parou, HttpError, NetworkError) as exc:
        erro(str(exc))
        info("O agente continua funcionando com os dados deste computador. Resolva e rode de novo: %s setup/parte2.py banco"
             % python_cmd())
        return 1
    ok("Dados no Supabase: %d closer(s), %d lead(s), %d mensagem(ns), %d call(s)" % (
        total["closers"], total["leads"], total["messages"], total["appointments"]))
    info("A cópia deste computador ficou guardada em %s." % local.path)
    return 0


def _gravar_agente_direto():
    """Instalação que não passou pela Parte 1: grava a entrevista direto no Supabase."""
    entrevista = rapido.entrevista_pronta()
    if entrevista is None:
        return 1
    config = load_config()
    st, corpo = supabase_rest(config, "GET", "/agent_config?select=company&id=eq.1")
    if st != 200 or not isinstance(corpo, list):
        erro("Não consegui ler agent_config (HTTP %s). Tente de novo em instantes." % st)
        return 1
    if corpo and corpo[0].get("company"):
        ok("Agente já configurado no banco (empresa: %s)" % corpo[0]["company"])
    else:
        codigo = etapa_config.main(["banco"])
        if codigo == 0 and cfg(config, "ai", "api_key"):
            codigo = rapido.igualar_provedor(config)
        if codigo != 0:
            return codigo
    if not cfg(config, "ai", "api_key"):
        codigo = rapido.configurar_ia(entrevista)
        if codigo != 0:
            return codigo
    salvar_estado({"agente_gravado": True})
    return 0


def cmd_banco(args):
    config = load_config()
    if args.trocar_chaves or not all(cfg(config, "supabase", c) for c in ("url", "service_role_key", "anon_key")):
        if not args.trocar_chaves and rapido.faltando(config, CAMPOS):
            erro("Faltam chaves do Supabase. Rode: %s setup/parte2.py chaves" % python_cmd())
            return 3
        codigo = etapa_banco.main(["credenciais"] + (["--trocar-chaves"] if args.trocar_chaves else [])
                                  + _url_colada(config))
        if codigo != 0:
            return codigo
        config = load_config()

    if not load_estado().get("banco_migrado"):
        st, corpo = supabase_rest(config, "GET", "/agent_config?select=id&limit=1")
        if st == 200:
            codigo = etapa_banco.main(["verificar"])
            if codigo != 0:
                return codigo
        elif etapa_banco._tabela_ausente(st, corpo):
            destino = escrever_sql()
            if not destino:
                return 1
            _instrucoes_sql(destino)
            return 3
        else:
            erro("Não consegui ler o banco (HTTP %s). Confira se o projeto não está pausado e tente de novo." % st)
            return 1

    codigo = _levar_e_trocar() if _comum.banco_local(config) else _gravar_agente_direto()
    if codigo != 0:
        return codigo
    ok("Etapa 4 concluída: o agente usa o seu Supabase.")
    info("Ligue o motor de novo quando quiser testar: %s -m motor run" % python_cmd())
    info("Próximo: usuário dono e painel (Etapa 5). Veja: %s setup/estado.py status" % python_cmd())
    return 0


def _url_colada(config):
    url = str(rapido._entrada(config).get("SDR_SUPABASE_URL") or "").strip()
    return ["--url", url] if url else []


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("chaves")
    s.set_defaults(fn=cmd_chaves)
    s = sub.add_parser("banco")
    s.add_argument("--trocar-chaves", action="store_true", help="relê URL e chaves do Supabase do bloco entrada")
    s.set_defaults(fn=cmd_banco)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
