# Agent Launcher 1.3.36

- **Computer Use e Browser Use locais:** plano completo do `node_repl`/`cua_node` (caminhos absolutos, proxy e CA corporativa encaminhados, validação prévia nomeando o que falta) e diagnóstico do Browser Use só com o host da URL; `NO_PROXY` e `no_proxy` se somam e o loopback nunca passa pelo proxy.
- **Linux (modo texto):** pacote com `install.sh` sem sudo e idempotente (exige Python 3.12 e restaura a versão anterior se a troca falhar), cofre de chaves em arquivo 0600 (sem cifragem; o `doctor` avisa) e suíte importável fora do Windows.
- **Contrato para orquestradores:** `launcher contract` (versão 1) e `contract_version` no `status`, sem segredos nem usuário e senha de URL.
- **Modo texto:** `conversations --preview`, `models --tsv`, `novidades`; o `doctor` lista os conectores do usuário que não carregaram; `connections add` e `duplicate` dizem o motivo da falha de carga.
- **Atualização em segundo plano:** toast do Windows quando uma versão é aplicada e quando o gasto do mês chega a 80% e 100% do limite de `usage --limit`, sem mexer no aviso da janela.
- **Correções:** URL com IPv6 malformado devolve 400 no Browser Use; o endpoint nativo preserva as outras chaves de `extra_content` ao gravar a assinatura; `kill_tree` encerra cada descendente conferido pela data de criação (o de criação ilegível fica de fora), sem `taskkill /T`; o Antigravity mantém a entrada declarada na linha de contexto e põe o veredito da matriz na nota.
