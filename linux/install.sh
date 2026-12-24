#!/bin/sh
# Instalador Linux do Agent Launcher (modo texto): sem sudo, por usuário, idempotente.
# Uso: sh linux/install.sh [--uninstall]
# Instala em ${XDG_DATA_HOME:-~/.local/share}/agent-launcher/app e um atalho em ~/.local/bin/agent-launcher.
# Os dados do usuário (~/.agent-launcher) nunca são tocados, nem na desinstalação.
set -eu

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/agent-launcher/app"
BIN_DIR="$HOME/.local/bin"
SHIM="$BIN_DIR/agent-launcher"
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SOURCE_DIR=$(dirname -- "$SCRIPT_DIR")
# No pacote montado pelo pack.py, o app fica ao lado de linux/; no checkout, a raiz do repo é a fonte.
[ -f "$SOURCE_DIR/launcher.py" ] || { echo "install.sh: não achei launcher.py em $SOURCE_DIR" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "install.sh: python3 não encontrado no PATH" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "install.sh: precisa do Python 3.12 ou mais novo (o python3 do PATH é mais antigo)" >&2; exit 1; }

if [ "${1:-}" = "--uninstall" ]; then
  rm -rf "$APP_DIR"
  rm -f "$SHIM"
  echo "Agent Launcher removido de $APP_DIR (dados em ~/.agent-launcher mantidos)."
  exit 0
fi

mkdir -p "$DATA_HOME/agent-launcher" "$BIN_DIR"
TMP_DIR="$DATA_HOME/agent-launcher/.app-novo.$$"
trap 'rm -rf "$TMP_DIR"' EXIT
mkdir -p "$TMP_DIR"
# Cópia só do runtime (o mesmo conjunto do pack.py): nada de .exe/.dll/Windows no pacote Linux.
cp -a "$SOURCE_DIR/agent_launcher" "$TMP_DIR/"
for file in launcher.py version.py core.py catalog.py clis.py endpoint.py keys.py focus.py terminal.py updater.py desktop.py gui.py elevated.py LICENSE; do
  [ -f "$SOURCE_DIR/$file" ] && cp -a "$SOURCE_DIR/$file" "$TMP_DIR/"
done
find "$TMP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
if find "$TMP_DIR" \( -name '*.exe' -o -name '*.dll' -o -name '*.msix' -o -name '*.ps1' -o -name '*.cmd' -o -name '*.bat' \) | grep -q .; then
  echo "install.sh: arquivo de Windows na fonte Linux; instalação recusada." >&2
  exit 1
fi
rm -rf "$APP_DIR.antigo"
[ -d "$APP_DIR" ] && mv "$APP_DIR" "$APP_DIR.antigo"
trap '[ -d "$APP_DIR" ] || { [ -d "$APP_DIR.antigo" ] && mv "$APP_DIR.antigo" "$APP_DIR"; }; rm -rf "$TMP_DIR"' EXIT
mv "$TMP_DIR" "$APP_DIR"
trap - EXIT
rm -rf "$APP_DIR.antigo"
cat > "$SHIM" <<SHIM_EOF
#!/bin/sh
exec python3 "$APP_DIR/launcher.py" "\$@"
SHIM_EOF
chmod +x "$SHIM"
echo "Agent Launcher instalado em $APP_DIR"
echo "Comando: $SHIM (garanta $BIN_DIR no PATH)"
"$SHIM" --version
