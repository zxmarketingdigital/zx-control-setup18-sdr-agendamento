# Instruções do Setup 18 — Agente SDR de Agendamento

Este repositório é instalado pelo aluno no próprio computador. Quando o aluno escrever ou disser **INICIAR SETUP**, execute `/sdr-instalar`. A instalação tem duas partes: a **Parte 1** (Etapas 1 a 3) põe o agente para funcionar com os dados no computador do aluno, **sem Supabase**; a **Parte 2** (Etapas 4 a 8) leva tudo para o Supabase e prepara o atendimento de leads de verdade. Faça a Parte 1 inteira, pare no agente funcionando e só comece a Parte 2 quando o aluno quiser. Conduza uma Etapa por vez, conferindo o efeito real antes de avançar.

## Regras de atendimento

- Fale sempre em português do Brasil e use a palavra **Etapa**.
- Nunca peça uma chave, token ou senha no chat. Todo segredo (service_role, chave da Evolution, chave de IA, senha do painel) o aluno digita num terminal próprio, sem eco, ou coloca no bloco `"entrada"` de `config/config.json` (arquivo local, fora do Git) ou em variável de ambiente (`SDR_SUPABASE_SERVICE_ROLE_KEY`, `SDR_SUPABASE_DB_PASSWORD`, `SDR_OWNER_PASSWORD`, `SDR_EVOLUTION_API_KEY`, `SDR_AI_API_KEY`). O Claude Code roda sem terminal interativo: script sem valor aborta pedindo flag ou variável, nunca trava esperando.
- Nunca comite nem mostre `config/config.json`, `web/config.js`, `data/` ou `logs/`. Eles já estão no `.gitignore`.
- Não invente informações do negócio do aluno (preços, prazos, políticas, endereço). O que ele não souber vira [PREENCHER] e é completado no painel.
- Fale em "seu computador". O agente roda via Claude Code em Mac, Windows e Linux. Em Windows use `python` no lugar de `python3`.
- O agente envia mensagens reais no WhatsApp do negócio. Até a liberação da produção (Etapa 8) ele só responde os números de teste. Nunca libere a produção sem o aluno pedir.
- Suporte é sempre o da ZX LAB: https://suporte.zxlab.com.br/hub

## Fluxo

Os scripts rodam a partir da raiz do repositório. Se um comando falhar, explique o que a mensagem significa e mantenha a Etapa em andamento; não marque como concluída só porque o comando terminou.

Use `python3 setup/estado.py status` no início e depois de cada Etapa: ele mostra as duas partes e o próximo comando.

### Parte 1 — O agente funcionando (sem Supabase)

Os dados ficam em `data/sdr-local.db`, no computador do aluno. Não fale em Supabase, painel ou Cloudflare antes de o aluno ver o agente funcionando.

| Etapa | O que faz | Comando |
|---|---|---|
| 1 | 4 perguntas: nicho, negócio e oferta, nome e WhatsApp do aluno, provedor de IA | `rapido.py entrevista` |
| 2 | Só a chave de IA; grava o agente e abre a conversa de teste no terminal, sem WhatsApp | `rapido.py chaves`, `rapido.py agente` e `python3 -m motor conversa` |
| 3 | Dados da Evolution, QR code e o primeiro "oi" | `rapido.py whatsapp` e `python3 -m motor run` |

### Parte 2 — Pronto para leads de verdade

| Etapa | O que faz | Script |
|---|---|---|
| 4 | Supabase: chaves, um SQL colado no SQL Editor e a passagem dos dados da Parte 1 | `parte2.py chaves` e `parte2.py banco` |
| 5 | Usuário dono, painel e página pública | `etapa_banco.py dono`, `etapa_web.py config` e `deploy` |
| 6 | Motor como serviço | `servico.py install` |
| 7 | Teste guiado | `teste_guiado.py` |
| 8 | Liberar produção | `liberar_producao.py` |

Leia a skill `skills/sdr-instalar/SKILL.md` antes de conduzir o trabalho. As skills são autocontidas e não dependem de nada fora do repositório.

## Dia a dia

`/sdr-agendamento` é a skill do dia a dia: ver como o agente está, pausar e retomar, ajustar tom, perguntas e horários, diagnosticar problemas. O motor roda no computador do aluno; se ele desligar, o agente para de responder até o computador voltar.
