"""Antigravity CLI (`agy`): o agente do Google, com os modelos da conexão do Launcher, sem login de conta.

O acesso vem da mesma conexão dos outros destinos, pelo gateway de LLM do próprio `agy` (documentado pelo Google em
docs.cloud.google.com/gemini/enterprise/docs/ai-developer-tools/connect-enterprise-gateway): `AGY_LLM_GATEWAY_URL` (a origem,
sem `/v1`: o `agy` acrescenta `/v1/chat/completions`), `AGY_LLM_GATEWAY_API_KEY` (enviada como Bearer) e
`AGY_LLM_GATEWAY_WIRE_PROTOCOL=openai` (Chat Completions). Com elas o `agy` não pede nem usa login Google e descobre os modelos
em `GET /v1/models` da própria conexão (pelo endpoint local, o catálogo do Launcher). O `--model` precisa ser um id dessa lista.
O login do `agy` (`agy login`) não é consultado nem tocado.

O `agy` só aceita os 32 primeiros modelos dessa lista e ignora o resto (`AGY_LLM_GATEWAY_MODELS` contorna, mas derruba
`max_completion_tokens` de 65535 para 4096). Pelo endpoint local, o plano manda o modelo da sessão no cabeçalho
`X-Agent-Launcher-Model` (`AGY_LLM_GATEWAY_HEADERS`) e o `/v1/models` o devolve no início da lista.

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
from pathlib import Path

from agent_launcher.domain import cache
from agent_launcher.domain.catalog import Catalog, ModelInfo, prefers_responses, protocol_for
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
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CONVERSATION_TITLE = "Última conversa desta pasta"
KEY_VARIABLE = "AGY_LLM_GATEWAY_API_KEY"


def data_folder() -> Path:
    """Pasta de dados do `agy` (`~/.gemini/antigravity-cli`): configuração, conversas e cache."""
    return Path.home() / ".gemini" / "antigravity-cli"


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
    CONSUMES = ("chat_completions",)
    CAPABILITIES = frozenset({"resume", "bypass"})
    SUBTITLE = "Agente do Google"
    SYMBOL = "terminal"
    TAB_COLOR = "#1A73E8"
    BYPASS_RISK = "Aprova sozinho toda permissão de ferramenta que o agy pede (--dangerously-skip-permissions)."
    EXECUTABLE = "agy"
    RESUME_BY_ID = True
    ENDPOINT_SESSIONS = True
    ENDPOINT_REQUIRED = True  # sem endpoint: >32 modelos some e Gemini perde a assinatura; nunca alternar em silêncio
    SCRUB = frozenset({"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL", "AGY_ADC_AUTH"})
    SCRUB_PREFIXES = ("AGY_LLM_GATEWAY_",)
    MISSING_HINT = f"baixe {INSTALL_URL} e rode: powershell -ExecutionPolicy Bypass -File install.ps1 --skip-path"

    def native_paths(self) -> list[Path]:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return [local / "agy" / "bin" / "agy.exe"]

    def install_steps(self) -> list:
        return [("instalador oficial", install_agy)]

    def eligible(self, record: ModelInfo, catalog: Catalog) -> bool:
        """Modelo de conversa com ferramentas (o `agy` é um agente) que o host serve por Chat Completions."""
        return (record.chat and protocol_for(record, catalog.protocols, catalog.any_model, self.CONSUMES) is not None
                and not self.refusal(record, catalog))

    def refusal(self, record: ModelInfo, catalog: Catalog) -> str:
        """Por que o host não serve o modelo por Chat Completions, o único protocolo do `agy` (`WIRE_PROTOCOL` só aceita
        `genai` e `openai`); vazio quando serve. Um host que não traduz qualquer modelo (`any_model`) serve o Claude só por
        Messages e, no GPT que confirma Responses, recusa a chamada de ferramenta por Chat Completions (400 medido:
        "To use function tools, use /v1/responses"); sem a confirmação (`responses` desconhecido), o host decide."""
        if catalog.any_model:
            return ""
        if record.native_cli == "claude":
            return "é Claude e o host o serve só por Messages (API da Anthropic), que o agy não fala"
        if prefers_responses(record) and record.responses is True:
            return "o host o serve com ferramentas por Responses, não por Chat Completions, o único protocolo que o agy fala"
        return ""

    def describe_model(self, record: ModelInfo, catalog: Catalog) -> tuple[str, str]:
        from agent_launcher.domain.catalog import token_label
        from agent_launcher.domain.compatibility import verdict
        found, reason = verdict(record, catalog, self)
        budget = token_label(record.max_input_tokens).replace(".", ",")
        note = ("Modelo da conexão do Launcher por Chat Completions, no agente do Google (sem login de conta)."
                if found == "compativel" else f"{found}: {reason}")
        return f"Entrada declarada: {budget} tokens", note

    def command_for(self, path: Path, repair: bool = True) -> list[str]:
        if path.suffix.lower() != ".exe":
            raise LauncherError(f"{path} não é o executável do Antigravity CLI (agy.exe).")
        return [str(path)]

    def plan(self, context) -> LaunchPlan:
        gateway = context.gateway
        if not context.endpoint:
            raise LauncherError("O Antigravity só abre pelo endpoint local do Launcher (gateway de LLM do agy com o "
                                "cabeçalho dos 32 modelos e a assinatura de pensamento do Gemini); direto ao host o "
                                "modelo pode sumir da lista e a IDE alterna para outro sem avisar.")
        if context.endpoint:
            from agent_launcher.endpoint.registry import PLACEHOLDER_KEY
            origin, key = context.endpoint.url, PLACEHOLDER_KEY
        else:
            url = gateway.protocols["chat_completions"].rstrip("/")
            if not url.endswith("/v1"):
                raise LauncherError(f"O agy acrescenta /v1/chat/completions à base e o host de {gateway.name} serve Chat "
                                    f"Completions em {url}: ligue as sessões pelo endpoint local nesta conexão.")
            origin, key = url.removesuffix("/v1"), gateway.token
        overrides = {"AGY_LLM_GATEWAY_URL": origin, KEY_VARIABLE: key, "AGY_LLM_GATEWAY_WIRE_PROTOCOL": "openai"}
        if context.endpoint:
            from agent_launcher.endpoint.server import MODEL_HEADER
            overrides["AGY_LLM_GATEWAY_HEADERS"] = f"{MODEL_HEADER}: {context.model}"
        command = [*context.command, "--model", context.model]
        if context.bypass_permissions:
            command.append("--dangerously-skip-permissions")
        if context.resume:
            command += ["--conversation", context.conversation] if context.conversation else ["--continue"]
        return LaunchPlan(self.ID, context.model, context.directory, command, context.environment, overrides, context.input_limit,
                          None, None, {}, context.warnings, False, gateway.name, () if context.endpoint else (KEY_VARIABLE,))

    def prepare(self, plan) -> None:
        self.ensure_endpoint(plan)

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
