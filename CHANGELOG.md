# Changelog

## Não publicado

- Computer Use local: plano completo do `node_repl`/`cua_node` — comando e caminhos absolutos, `cwd` do
  projeto, timeout de ferramenta (300 s), proxy nos dois casos (maiúsculas e minúsculas) e CA corporativa
  (`CODEX_CA_CERTIFICATE`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `NODE_EXTRA_CA_CERTS`) encaminhados ao servidor
  MCP; validação prévia no plano e na abertura nomeando cada caminho ausente; degradação na abertura tira os
  `-c` do comando (a sessão nunca abre declarando um `node_repl` recusado). Obtenção do runtime respeita
  proxy do ambiente e CA corporativa, sem baixar binário fora do canal oficial.
- Browser Use: diagnóstico e registro só com o host (caminho, query e credencial da URL não vazam);
  `local-permissivo` garante loopback em `NO_PROXY`/`no_proxy` sem contornar proxy/CA corporativos.
- Linux: pacote do modo texto (`linux/install.sh` sem sudo e idempotente, `linux/pack.py` que falha com
  arquivo de Windows), cofre POSIX em arquivo 0600 (sem DPAPI; não é cifragem) e suíte importável fora do
  Windows.
- Contrato público versionado para orquestradores: `launcher.py contract` (v1) e `contract_version` no
  `status` — perfis, projetos, modelos, sessões e status em JSON, sem segredos, sem importar API privada.
- Modo texto: `conversations --preview ID_OU_POSIÇÃO` (a prévia do fim da conversa da janela "Escolher conversa";
  Claude Code, Codex e Copilot CLI), `models --tsv` (a tabela do "Copiar lista") e `novidades` (a nota "O que mudou",
  sem marcá-la como vista); `doctor` lista os conectores do usuário que não carregaram e avisa quando o cofre de
  chaves não cifra (arquivo 0600 fora do Windows); `connections add` e `duplicate` dizem o motivo da falha de carga.
- Atualização em segundo plano (sem a interface aberta): toast do Windows quando aplica uma versão e quando o gasto
  do mês chega a 80% e 100% do `usage --limit`, com estado próprio, sem tocar no aviso da janela.
- Antigravity: a linha de contexto da tela continua sendo a entrada declarada; o veredito da matriz vai na nota.
- Correções: `NO_PROXY` e `no_proxy` do Browser Use se somam; URL com IPv6 malformado devolve 400; o endpoint
  nativo preserva as outras chaves de `extra_content` ao gravar a assinatura (paridade com o Python); `kill_tree`
  encerra cada descendente conferido pela data de criação (o de criação ilegível fica de fora), sem `taskkill /T`; `status` não devolve usuário e senha
  da URL da conexão; o instalador Linux exige Python 3.12 e restaura a versão anterior se a troca falhar.
