# Changelog

Todas as mudanças relevantes do Setup 18 (Agente SDR de Agendamento) ficam aqui.
O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões seguem o [SemVer](https://semver.org/lang/pt-BR/).

## [1.1.0] - 2026-12-30

### Adicionado
- Instalação em duas partes. **Parte 1** (Etapas 1 a 3): o agente funcionando sem Supabase, com os dados em `data/sdr-local.db`, só com a chave de IA e a Evolution. **Parte 2** (Etapas 4 a 8): Supabase, painel, serviço, teste guiado e produção.
- `python3 -m motor conversa`: conversa de teste com o agente no terminal, sem WhatsApp e sem mexer na agenda de verdade.
- `setup/parte2.py`: pede as chaves do Supabase, prepara um SQL único para o SQL Editor (sem Supabase CLI) e leva a configuração, as conversas e as calls da Parte 1. Só troca de banco depois de conferir tudo; se falhar no meio, o agente continua com os dados do computador.
- `setup/rapido.py`: entrevista com 4 perguntas e padrões para o resto, chave de IA e WhatsApp.
- `check_prerequisites.py --rapido`, que confere só o que a Parte 1 usa.

### Alterado
- `setup/estado.py status` mostra as 8 Etapas nas duas partes. Quem já instalou não precisa refazer nada.
- A Supabase CLI virou opcional.
- Reconfigurar o agente antes de qualquer teste aprovado não mostra mais o aviso de que o teste precisa ser refeito.

### Corrigido
- Em projetos novos, o Supabase não dá mais acesso automático ao que é criado no banco, e a conferência acusava a função `set_appointment_status` como ausente. A migration agora dá esse acesso. Quem já instalou não precisa rodar nada.

## [1.0.0] - 2026-11-18

### Adicionado
- Agente SDR no WhatsApp que qualifica o lead, trata objeções, oferece horários livres e agenda a call com o closer.
- Banco no Supabase do próprio aluno (migration em `supabase/migrations/`): leads, conversas, funil, agendamentos, closers, horários, bloqueios, fila de envio e usuários do painel, com RLS.
- Painel web (login com e-mail e senha) e página pública de agendamento no Cloudflare Pages, com modo demonstração sem banco.
- Motor em Python que roda no computador do aluno (`python -m motor run|once|check|simulate`).
- 5 modelos de nicho: imobiliária, veículos, seguros, saúde e clínicas, serviços e consultoria.
- Instalador guiado em 7 Etapas (`setup/`) e skills `/sdr-instalar` e `/sdr-agendamento`.
- Serviço que liga o motor junto com o computador (launchd, systemd --user e Agendador de Tarefas do Windows).
- Teste guiado antes de liberar a produção e modo teste (só números cadastrados recebem resposta).
- Integração opcional com Google Calendar via Apps Script.
