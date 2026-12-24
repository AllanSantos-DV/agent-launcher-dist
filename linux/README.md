# Agent Launcher no Linux

Pacote do modo texto (biblioteca padrão do Python 3.12+; sem PySide6, sem admin, sem sudo).

## Instalar

```sh
tar -xzf agent-launcher-<versão>-linux.tar.gz
cd agent-launcher-<versão>-linux
sh linux/install.sh
agent-launcher --help   # atalho em ~/.local/bin/agent-launcher
```

O instalador é idempotente: rodar de novo troca o app pela cópia nova e mantém os dados
(`~/.agent-launcher`). Desinstalar: `sh linux/install.sh --uninstall` (os dados ficam).

## O que funciona e o que não

- Funciona: modo texto inteiro — perfis, conexões (cofre em arquivo 0600; no Linux não há DPAPI, veja
  `agent_launcher/platform/secret_store.py`), projetos, modelos, `status`, `contract`, sessões Claude/Codex
  no terminal atual (`launch`), verificação de URL do Browser Use local (`local-permissivo`).
- Não existe no Linux: interface gráfica PySide6/Windows Terminal, Computer Use local (o runtime
  `cua_node` e o ajudante são do Windows; a sessão abre sem ele, com aviso), tarefa elevada, DPAPI.
- Montar o pacote: `python3 linux/pack.py` — falha se entrar arquivo de Windows ou faltar obrigatório.
