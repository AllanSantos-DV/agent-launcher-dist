# Agent Launcher 1.3.30

- **Antigravity com mais de 32 modelos:** o `agy` descarta tudo depois do 32º modelo da lista do gateway. Pelo endpoint local, o plano manda o cabeçalho `X-Agent-Launcher-Model` e o endpoint (Python e nativo) põe o modelo da sessão no início de `/v1/models`. Sem o cabeçalho a lista não muda. Direto ao host, o limite de 32 continua.
- **Antigravity: modelos que o host recusa:** GPT que só funciona em Responses e Claude (que exige `/v1/messages`) deixam de ser oferecidos ao `agy`; se escolhidos, a sessão falha com o motivo.
- **Browser Use local, provas isoladas:** o respondedor local foi exercitado com o plugin e o Codex reais em perfil isolado (consulta de `site_status` e recusa de host negado). O tráfego de fundo do Codex que não é `/aura/*` continua saindo.
