# Agent Launcher 1.3.32

- **Computer Use local com o aplicativo do provedor instalado:** o aplicativo de desktop do provedor grava `SKY_CUA_NATIVE_PIPE` no `config.toml` do usuário, e o Codex mescla essa tabela com a do Launcher. O ajudante tentava então um pipe que só existe no aplicativo e a sessão falhava com `native pipe is unavailable (os error 2)`. A sessão do Launcher agora desliga o pipe nativo, sem tocar no `config.toml` do usuário.
