"""Antigravity CLI (`agy`): o agente nativo do Google, para os modelos Gemini, com a conta Google do usuário.

Não vai pelo gateway: o `agy` só usa endereço próprio com `modelProvider: "gemini"`, `GEMINI_API_KEY` e
`GOOGLE_GEMINI_BASE_URL`, e fala a API nativa do Gemini (`/v1beta/models/<modelo>:generateContent`), que os hosts de
Messages, Responses e Chat Completions não servem. O login é o do próprio `agy` (`agy login`, no chaveiro do Windows); o
launcher confere `agy login --status` na verificação da conexão e nunca lê nem grava a credencial.

Conversas: o `agy` grava uma base SQLite por conversa em `<dados>/conversations/<id>.db`, sem pasta de trabalho nem título
em coluna legível (os passos são blobs binários), e a pasta de cada uma só aparece em `<dados>/cache/last_conversations.json`
(pasta -> id da última conversa dela). Por isso o histórico por pasta lista uma conversa por pasta, a última, e retomar vai
sempre pelo id dessa conversa (`--conversation`): a ajuda do `agy` descreve o `--continue` só como "a conversa mais
recente", sem dizer se é a da pasta.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from agent_launcher.domain import cache
from agent_launcher.domain.catalog import Catalog, ModelInfo
from agent_launcher.domain.errors import LauncherError
from agent_launcher.harnesses import installers
from agent_launcher.harnesses.base import Conversation, Harness, HistoryItem, same_folder
from agent_launcher.platform import terminal
from agent_launcher.session.plan import LaunchPlan

INSTALL_URL = "https://antigravity.google/cli/install.ps1"
INSTALL_HOSTS = ("antigravity.google",)
SCRIPT_LIMIT = 1024 * 1024
DOWNLOAD_TIMEOUT = 30
INSTALL_TIMEOUT = 900
STATUS_TIMEOUT = 30
MODELS_TIMEOUT = 60
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CONVERSATION_TITLE = "Última conversa desta pasta"
NOT_INSTALLED = ("O Antigravity CLI (agy) não está instalado. Use 'Instalar' na interface ou "
                 "'launcher.py cli --install antigravity'.")
NOT_SIGNED_IN = ("A conta Google não está conectada ao Antigravity CLI: entre com `agy login` (ou `agy login --no-browser`) "
                 "e tente de novo.")


def data_folder() -> Path:
    """Pasta de dados do `agy` (`~/.gemini/antigravity-cli`): configuração, conversas e cache."""
    return Path.home() / ".gemini" / "antigravity-cli"


def _agy(executable: str, arguments: list[str], timeout: int) -> subprocess.CompletedProcess:
    """Roda `agy <arguments>` sem janela; LauncherError se não inicia ou passa de `timeout` segundos."""
    shown = f"agy {' '.join(arguments)}"
    try:
        return installers._run([executable, *arguments], timeout=timeout)
    except subprocess.TimeoutExpired:
        raise LauncherError(f"`{shown}` não respondeu em {timeout} s.") from None
    except OSError as error:
        raise LauncherError(f"Não foi possível executar `{shown}` ({executable}): {error.strerror or error}") from None


def login_state(executable: str) -> bool:
    """O `agy` está com a conta conectada? `agy login --status` sai com 0 logado e 1 não logado; qualquer outro código é
    falha do comando e levanta LauncherError em vez de virar um dos dois estados."""
    result = _agy(executable, ["login", "--status"], STATUS_TIMEOUT)
    if result.returncode in (0, 1):
        return result.returncode == 0
    raise LauncherError(f"`agy login --status` terminou de forma inesperada: {installers._tail(result)}")


def list_models(executable: str) -> str:
    """Saída de `agy models` (o aviso de progresso vai para o stderr); LauncherError se o comando falha."""
    result = _agy(executable, ["models"], MODELS_TIMEOUT)
    if result.returncode:
        raise LauncherError(f"`agy models` falhou: {installers._tail(result)}")
    return result.stdout


def _last_conversations() -> dict[str, str]:
    """{pasta: id da última conversa nela} do `cache/last_conversations.json`; vazio quando o arquivo não existe, não é
    legível ou não tem esse formato."""
    try:
        found = json.loads((data_folder() / "cache" / "last_conversations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {folder: identifier for folder, identifier in found.items()
            if isinstance(identifier, str) and ID_PATTERN.fullmatch(identifier)}


def _conversation(identifier: str, detail: bool) -> Conversation | None:
    """A conversa `identifier` pela base dela; None se a base não existe (o `agy` não a retomaria). A base fica em modo WAL:
    a última alteração está no `-wal`, então a data de atualização vem do mais novo dos dois."""
    database = data_folder() / "conversations" / f"{identifier}.db"
    try:
        started = database.stat().st_ctime
    except OSError:
        return None
    moments = [started]
    for path in (database, database.with_name(database.name + "-wal")):
        try:
            moments.append(path.stat().st_mtime)
        except OSError:
            continue
    return Conversation(identifier, "antigravity", started, max(moments), CONVERSATION_TITLE if detail else "", None)


class Antigravity(Harness):
    ID = "antigravity"
    LABEL = "Antigravity"
    KIND = "terminal"
    CONSUMES = ("native",)
    CAPABILITIES = frozenset({"resume", "bypass"})
    SUBTITLE = "Gemini no agente do Google"
    SYMBOL = "terminal"
    TAB_COLOR = "#1A73E8"
    BYPASS_RISK = "Aprova sozinho toda permissão de ferramenta que o agy pede (--dangerously-skip-permissions)."
    EXECUTABLE = "agy"
    RESUME_BY_ID = True
    SCRUB = frozenset({"GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL", "AGY_ADC_AUTH"})
    MISSING_HINT = f"baixe {INSTALL_URL} e rode: powershell -ExecutionPolicy Bypass -File install.ps1 --skip-path"

    def native_paths(self) -> list[Path]:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return [local / "agy" / "bin" / "agy.exe"]

    def install_steps(self) -> list:
        return [("instalador oficial", install_agy)]

    def describe_model(self, record: ModelInfo, catalog: Catalog) -> tuple[str, str]:
        return "", "Modelo do Google no agente nativo do Google, com a sua conta Google (sem gateway)."

    def command_for(self, path: Path, repair: bool = True) -> list[str]:
        if path.suffix.lower() != ".exe":
            raise LauncherError(f"{path} não é o executável do Antigravity CLI (agy.exe).")
        return [str(path)]

    def require_login(self) -> str:
        """Executável do `agy` com a conta conectada; LauncherError, dizendo o que fazer, se ele falta ou não há login."""
        executable = self.find_executable()
        if not executable:
            raise LauncherError(NOT_INSTALLED)
        if not login_state(executable):
            raise LauncherError(NOT_SIGNED_IN)
        return executable

    def ensure_resumable(self, plan) -> None:
        """Antes de abrir a aba: sem login a sessão nem começa, e o erro chega a quem pediu a abertura, não a uma aba que
        abriria só para mostrá-lo. É o mesmo `agy login --status` que a verificação da conexão faz dentro da aba."""
        self.require_login()

    def account_state(self) -> tuple[bool, str] | None:
        executable = self.find_executable()
        if not executable:
            return None
        try:
            signed_in = login_state(executable)
        except LauncherError as error:
            return False, f"estado da conta indisponível: {error}"
        return (True, "logado") if signed_in else (False, "não logado: entre com `agy login`")

    def plan(self, context) -> LaunchPlan:
        command = [*context.command, "--model", context.model]
        if context.bypass_permissions:
            command.append("--dangerously-skip-permissions")
        if context.resume:
            command += ["--conversation", context.conversation] if context.conversation else ["--continue"]
        return LaunchPlan(self.ID, context.model, context.directory, command, context.environment, {}, context.input_limit,
                          None, None, {}, context.warnings, False, context.gateway.name, ())

    def has_previous_conversation(self, directory: Path) -> bool:
        return bool(self.conversations(directory, detail=False))

    def conversations(self, directory: Path, detail: bool = True) -> list[Conversation]:
        found = [conversation for folder, identifier in _last_conversations().items() if same_folder(folder, directory)
                 for conversation in [_conversation(identifier, detail)] if conversation]
        return sorted(found, key=lambda item: item.updated, reverse=True)

    def history(self) -> list[HistoryItem]:
        return [HistoryItem(folder, folder, conversation) for folder, identifier in _last_conversations().items()
                for conversation in [_conversation(identifier, False)] if conversation]


def install_agy(progress) -> None:
    """Baixa o install.ps1 oficial do Google (HTTPS, só o host dele), roda com `--skip-path` (o PATH do usuário não muda) e
    confere o que ficou: a assinatura Authenticode do Google no executável e a resposta de `agy --version`. O script
    confere o SHA-512 do binário contra o manifesto do próprio fabricante; a assinatura é a conferência independente."""
    progress(None, "Baixando o instalador oficial")
    try:
        with installers._open(INSTALL_URL, INSTALL_HOSTS, timeout=DOWNLOAD_TIMEOUT) as response:
            script = response.read(SCRIPT_LIMIT + 1)
    except OSError as error:
        installers._fail(Antigravity.ID, "download", f"não foi possível baixar o instalador oficial ({INSTALL_URL}): {error}")
    if not script:
        installers._fail(Antigravity.ID, "download", f"o instalador oficial ({INSTALL_URL}) veio vazio; recusado.")
    if len(script) > SCRIPT_LIMIT:
        installers._fail(Antigravity.ID, "download", f"o instalador oficial ({INSTALL_URL}) passou de "
                                                     f"{SCRIPT_LIMIT // 1024} KB; recusado.")
    with cache.scratch_folder("instalador", Antigravity.ID, busy=installers.CliInstallError) as work:
        installer = work / "install.ps1"
        installer.write_bytes(script)
        progress(None, "Instalando")
        result = installers._run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                  str(installer), "--skip-path"], timeout=INSTALL_TIMEOUT,
                                 environment={"PSModulePath": terminal.powershell_env()["PSModulePath"]})
    if result.returncode:
        installers._fail(Antigravity.ID, "instalador oficial",
                         f"o instalador oficial ({INSTALL_URL}) terminou com erro: {installers._tail(result)}")
    installed = [path for path in HARNESS.native_paths() if path.is_file()]
    if not installed:
        installers._fail(Antigravity.ID, "instalador oficial",
                         f"o instalador oficial ({INSTALL_URL}) não deixou o executável: {installers._tail(result)}")
    installers.reject_unsigned(Antigravity.ID, installed, "instalador oficial", "instalação")
    version = installers._run([str(installed[0]), "--version"], timeout=120)
    if version.returncode or not re.search(r"\d+\.\d+\.\d+", version.stdout):
        installers._fail(Antigravity.ID, "instalador oficial",
                         f"o agy instalado não respondeu `--version`: {installers._tail(version)}")


HARNESS = Antigravity()
