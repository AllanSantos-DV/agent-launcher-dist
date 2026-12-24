"""Computer Use local nas sessões do Codex: carrega o `node_repl.exe` do runtime oficial do provedor como servidor MCP
da própria sessão (só por `-c`; o config.toml do usuário nunca é escrito) e o mantém vivo pelo ciclo de vida da sessão.

O runtime vem, nesta ordem, de uma cópia que já está no disco (a que o aplicativo do provedor deixou ou uma obtida antes)
e, só se não houver, do canal oficial por leitura parcial (HTTP Range) do pacote MSIX. Nada do provedor é embalado no
produto. Os três executáveis de toda cópia só valem com assinatura Authenticode válida da OpenAI (o JavaScript do runtime
vem do pacote oficial por HTTPS e não tem assinatura própria). Sem runtime, sem área de trabalho interativa ou com o
ajudante bloqueado, a sessão abre sem Computer Use, com aviso, registro e notificação; a obtenção tem prazo."""
from __future__ import annotations

import ctypes
import http.client
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import threading
import zlib
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from agent_launcher.domain.downloads import restricted_redirects
from agent_launcher.platform import cursor
from agent_launcher.domain.files import LockBusy, atomic_json, file_lock, read_json_state, replace_retrying
from agent_launcher.platform import notify
from agent_launcher.platform.terminal import TerminalError, signature_ok

MSIX_URL = "https://persistent.oaistatic.com/codex-app-prod/ChatGPT-x64.msix"
SIGNER = 'CN="OpenAI OpCo, LLC"'
FOLDER = "computer-use"
LOG_NAME = "computer-use.log"
STATE_NAME = "state.json"
VERIFIED_NAME = "verified.json"
LOG_LIMIT = 256 * 1024
WANTED_PREFIXES = ("app/resources/cua_node/", "app/resources/plugins/openai-bundled/")
STRIP_PREFIX = "app/resources/"
RUNTIME_FOLDER = "cua_node"
REQUIRED = ("bin/node_repl.exe", "bin/node.exe", "bin/node_modules/@oai/sky/bin/windows/codex-computer-use.exe")
# Maiúsculas e minúsculas: o ambiente corporativo costuma definir só uma das formas, e o Codex só repassa ao
# servidor MCP o que está listado em `env_vars` — listar só as maiúsculas perdia o proxy de quem define `https_proxy`.
PROXY_VARIABLES = ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                   "http_proxy", "https_proxy", "all_proxy", "no_proxy"]
# CA corporativa: sem repassar, o `node_repl` (Node) recusa o certificado da inspeção TLS da empresa mesmo com o
# proxy certo. `CODEX_CA_CERTIFICATE` é a do próprio Codex; as outras são as que Node/OpenSSL leem.
CA_VARIABLES = ["CODEX_CA_CERTIFICATE", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS"]
BROWSER_USE_VARIABLE = "BROWSER_USE_BACKEND_API_URL"
FORWARDED_VARIABLES = [*PROXY_VARIABLES, *CA_VARIABLES, BROWSER_USE_VARIABLE]
TRUSTED_SERVICES = {"browser": "@oai/browser-desktop/service", "sky": "@oai/sky/service"}
STARTUP_TIMEOUT = 30
TOOL_TIMEOUT = 300  # uma ação de Computer Use (abrir app, esperar tela) passa fácil do padrão curto do Codex
SANDBOX_HOME_NAME = "codex-home"
FETCH_DEADLINE = 900.0
REQUEST_TIMEOUT = 60.0
RETRY_DELAYS = (2.0, 6.0)
READ_BUFFER = 1024 * 1024
EXTRACT_LIMIT = 1024 * 1024 * 1024
VERSION_PATTERN = re.compile(r"^\d+(?:\.\d+){1,3}$")
WSF_VISIBLE = 1
SM_CXVIRTUALSCREEN = 78


class FetchError(Exception):
    """A obtenção do runtime falhou; a mensagem diz o motivo."""


@dataclass(frozen=True)
class Runtime:
    """Uma cópia do runtime `cua_node`: `root` tem `bin/node_repl.exe`, `bin/node.exe` e `bin/node_modules`."""
    root: Path
    source: str
    version: str = ""

    @property
    def node_repl(self) -> Path:
        return self.root / "bin" / "node_repl.exe"

    @property
    def node(self) -> Path:
        return self.root / "bin" / "node.exe"

    @property
    def node_modules(self) -> Path:
        return self.root / "bin" / "node_modules"

    @property
    def helper(self) -> Path:
        return self.root / REQUIRED[2]


@dataclass
class Result:
    """O que o plano decidiu: `ready` (opções prontas), `pending` (falta obter o runtime na abertura) ou `degraded`
    (a sessão abre sem Computer Use; `reason` diz o que falhou e `action` o que fazer)."""
    status: str
    options: list[str] = field(default_factory=list)
    runtime: Runtime | None = None
    reason: str = ""
    action: str = ""
    home: Path | None = None

    @property
    def notice(self) -> str:
        return f"Computer Use desligado nesta sessão: {self.reason} {self.action}".strip()


def folder(home: Path) -> Path:
    return Path(home) / FOLDER


def app_runtimes_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "OpenAI" / "Codex" / "runtimes" / RUNTIME_FOLDER


def sandbox_home(home: Path) -> Path:
    """`CODEX_HOME` próprio do `codex app-server` que o `sky` inicia dentro do sandbox da sessão: o Codex dele grava um
    banco de estado e, no `CODEX_HOME` do usuário, o sandbox nega a escrita (e não pode ganhá-la: lá ficam a
    configuração e a credencial)."""
    return folder(home) / SANDBOX_HOME_NAME


def toml_value(value) -> str:
    """Valor TOML de um override `-c`: texto, lista e tabela inline (as chaves de tabela entre aspas)."""
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(key)}={toml_value(item)}" for key, item in value.items()) + "}"
    return json.dumps(value, ensure_ascii=True)


def session_options(runtime: Runtime, codex_cli: str, home: Path, cwd: Path | None = None) -> list[str]:
    """Pares `-c` que declaram o `node_repl` como servidor MCP da sessão. O pipe nativo é do aplicativo do
    provedor, que grava `SKY_CUA_NATIVE_PIPE` no `config.toml` do usuário e o Codex mescla essa tabela com a nossa:
    desligá-lo aqui evita o `os error 2` do cliente na sessão do Launcher. As variáveis de proxy e a base da
    verificação de URL do Browser Use vão por `env_vars`: o Codex só repassa ao servidor MCP o que está listado, e o
    `node_repl` ignora o proxy da sessão se não o receber.

    O `node_repl` roda o código da sessão sob o sandbox do Codex. No sandbox legado do Windows (`unelevated`, o que
    vale sem configuração) o Node filho não abre processo com pipe (`spawn EPERM` ao iniciar o ajudante), e o MXC não
    tem esse limite: `features.prefer_mxc` o usa onde o computador o tem e cai no legado onde não. O `app-server` que o
    `sky` inicia ali precisa de um `CODEX_HOME` gravável, e só essa pasta ganha escrita; o resto do sandbox fica como
    o perfil da sessão o definiu."""
    # Caminhos absolutos sempre: o `node_repl` sobe com o cwd do Codex, e um caminho relativo do runtime (pasta de
    # dados relativa, por exemplo) apontaria para outro lugar ou para lugar nenhum, sem dizer qual.
    state_home = str(sandbox_home(Path(home).absolute()))
    node_repl = {
        "command": str(runtime.node_repl.absolute()),
        "args": [],
        "startup_timeout_sec": STARTUP_TIMEOUT,
        "tool_timeout_sec": TOOL_TIMEOUT,
        "env_vars": FORWARDED_VARIABLES,
        "env": {
            "NODE_REPL_NODE_MODULE_DIRS": str(runtime.node_modules.absolute()),
            "NODE_REPL_NODE_PATH": str(runtime.node.absolute()),
            "NODE_REPL_TRUSTED_CODE_PATHS": str(runtime.node_modules.absolute()),
            "NODE_REPL_TRUSTED_SERVICES": json.dumps(TRUSTED_SERVICES, separators=(",", ":")),
            "CODEX_CLI_PATH": str(Path(codex_cli).absolute()),
            "CODEX_HOME": state_home,
            "SKY_CUA_NATIVE_PIPE": "0",
        },
    }
    if cwd is not None:
        node_repl["cwd"] = str(Path(cwd).absolute())
    options = ["-c", "features.prefer_mxc=true", "-c", f"sandbox_workspace_write.writable_roots={toml_value([state_home])}"]
    for key, value in node_repl.items():
        options += ["-c", f"mcp_servers.node_repl.{key}={toml_value(value)}"]
    return options


def plan_problem(runtime: Runtime, codex_cli: str, cwd: Path | None = None, environ=None) -> str:
    """Validação prévia do plano completo, antes de entregar qualquer `-c` ao Codex: vazio se está tudo no disco;
    senão nomeia cada caminho ausente (executáveis do runtime, `node_modules`, os serviços confiáveis, o Codex da
    sessão, a pasta do projeto e o arquivo de CA que o ambiente aponta). Sem isto, arquivo apagado entre o plano e
    a abertura virava falha genérica do servidor MCP dentro da sessão, sem dizer o que faltava."""
    environ = os.environ if environ is None else environ
    missing = []
    for label, path in (("node_repl", runtime.node_repl), ("node", runtime.node), ("ajudante", runtime.helper)):
        if not path.is_file():
            missing.append(f"{label} ausente: {path.absolute()}")
    if not runtime.node_modules.is_dir():
        missing.append(f"node_modules ausente: {runtime.node_modules.absolute()}")
    # Os serviços confiáveis não são conferidos por pasta: quem os resolve é o `node_repl` (o `browser` pode vir
    # dos plugins, fora do `cua_node`), e recusar por uma pasta presumida desligaria runtime bom.
    if not Path(codex_cli).is_file():
        missing.append(f"Codex da sessão ausente: {Path(codex_cli).absolute()}")
    if cwd is not None and not Path(cwd).is_dir():
        missing.append(f"pasta do projeto ausente: {Path(cwd).absolute()}")
    for variable in ("CODEX_CA_CERTIFICATE", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"):
        value = environ.get(variable)
        if value and not Path(value).is_file():
            missing.append(f"{variable} aponta para arquivo ausente: {value}")
    return "; ".join(missing)


def _ca_context(environ=None):
    """Contexto TLS da obtenção do runtime honrando a CA corporativa (`CODEX_CA_CERTIFICATE`, senão
    `SSL_CERT_FILE`); arquivo apontado e ausente é FetchError nomeando o caminho, nunca queda silenciosa para a
    CA pública (que a inspeção TLS da empresa recusaria sem dizer por quê). None = padrão do sistema."""
    environ = os.environ if environ is None else environ
    for variable in ("CODEX_CA_CERTIFICATE", "SSL_CERT_FILE"):
        value = environ.get(variable)
        if value:
            if not Path(value).is_file():
                raise FetchError(f"{variable} aponta para arquivo ausente: {value}; corrija a variável ou remova-a.")
            return ssl.create_default_context(cafile=value)
    return None


def _opener(url: str, environ=None):
    """Opener da obtenção: proxy do ambiente (maiúsculas e minúsculas, `NO_PROXY` incluído — é o
    `ProxyHandler` padrão do urllib), CA corporativa e redirecionamento restrito ao canal oficial."""
    handlers = [restricted_redirects(url, FetchError, hosts=())]
    context = _ca_context(environ)
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


class Lifecycle:
    """Ciclo de vida visível da obtenção e do uso do runtime: cada evento vira uma linha de registro, uma linha no
    console da sessão e uma notificação do Windows, e o estado atual fica em `state.json` (o que quebrou e o que fazer).
    Outros recursos de sessão do Launcher o reaproveitam trocando `LABEL`, `FOLDER` e `LOG`."""

    LABEL = "Computer Use"
    FOLDER = FOLDER
    LOG = LOG_NAME

    def __init__(self, home: Path, notifier=notify.toast, out=print, clock=time.time):
        self.home, self.notifier, self.out, self.clock = Path(home), notifier, out, clock
        self.threads: list[threading.Thread] = []
        self._write = threading.Lock()

    @property
    def folder(self) -> Path:
        return self.home / self.FOLDER

    def event(self, kind: str, message: str, action: str = "", state: str | None = None, notify_user: bool = True) -> None:
        text = f"{message} {action}".strip()
        self.record(f"{kind}: {text}")
        self.out(f"  {self.LABEL}: {text}")
        if state:
            self._state(state, message, action)
        if notify_user:
            thread = threading.Thread(target=self._notify, args=(f"Agent Launcher: {self.LABEL}", text), daemon=True)
            thread.start()
            self.threads.append(thread)

    def flush(self, timeout: float = 5.0) -> None:
        """Espera as notificações em curso (no máximo `timeout` no total)."""
        end = time.monotonic() + timeout
        for thread in self.threads:
            thread.join(max(0.0, end - time.monotonic()))
        self.threads.clear()

    def _notify(self, title: str, text: str) -> None:
        try:
            self.notifier(title, text)
        except notify.NotifyError as error:
            self.record(f"aviso: a notificação do Windows falhou: {error}")

    def record(self, line: str) -> None:
        """Acrescenta uma linha ao registro (sem console nem notificação); registro que não grava avisa no console."""
        path = self.folder / self.LOG
        try:
            with self._write:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.is_file() and path.stat().st_size > LOG_LIMIT:
                    replace_retrying(path, path.with_name(self.LOG + ".1"))
                with open(path, "a", encoding="utf-8") as stream:
                    stream.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.clock()))} {line}\n")
        except OSError as error:
            self.out(f"  {self.LABEL}: não consegui gravar o registro em {path}: {error}")

    def _state(self, state: str, message: str, action: str) -> None:
        try:
            atomic_json(self.folder / STATE_NAME,
                        {"state": state, "message": message, "action": action, "updated": self.clock()})
        except OSError as error:
            self.out(f"  {self.LABEL}: não consegui gravar o estado: {error}")


def read_state(home: Path) -> dict | None:
    """Último estado gravado (`ready`, `fetching` ou `degraded`, com mensagem e ação); None se nunca houve."""
    return read_json_state(folder(home) / STATE_NAME, accept=lambda data: isinstance(data, dict) and "state" in data)


def describe_state(home: Path) -> str:
    state = read_state(home)
    if not state:
        return "Computer Use local: ainda não foi usado."
    action = f" {state['action']}" if state.get("action") else ""
    return f"Computer Use local ({state['state']}): {state.get('message', '')}{action}"


def _identity(path: Path) -> list[int]:
    info = path.stat()
    return [info.st_size, info.st_mtime_ns]


def check_runtime(home: Path, root: Path, verify=None) -> str:
    """Vazio se o runtime em `root` está completo e os três executáveis têm assinatura válida da OpenAI; senão o motivo.
    A conferência só repete quando o arquivo muda de tamanho ou de data (o resultado fica em `verified.json`)."""
    verify = verify or (lambda path: signature_ok(path, SIGNER))
    cache_path = folder(home) / VERIFIED_NAME
    known = read_json_state(cache_path) or {}
    changed = False
    for relative in REQUIRED:
        path = root / relative
        if not path.is_file():
            return f"falta {relative} em {root}"
        try:
            identity = _identity(path)
        except OSError as error:
            return f"não consegui ler {path}: {error}"
        if known.get(str(path)) == identity:
            continue
        try:
            valid = verify(path)
        except (TerminalError, OSError, subprocess.SubprocessError) as error:
            return f"não consegui conferir a assinatura de {path.name}: {error}"
        if not valid:
            return f"{path.name} não tem assinatura válida da OpenAI"
        known[str(path)] = identity
        changed = True
    if changed:
        atomic_json(cache_path, known)
    return ""


def _trust(home: Path, root: Path) -> None:
    """Guarda a identidade dos executáveis de `root` já conferidos (a pasta mudou de nome depois da conferência)."""
    cache_path = folder(home) / VERIFIED_NAME
    known = read_json_state(cache_path) or {}
    known.update({str(root / relative): _identity(root / relative) for relative in REQUIRED})
    atomic_json(cache_path, known)


def _version_key(name: str) -> tuple[int, ...]:
    return tuple(int(part) for part in name.split(".")) if VERSION_PATTERN.match(name) else ()


def local_runtime(home: Path, app_root: Path | None = None, verify=None) -> tuple[Runtime | None, list[str]]:
    """O runtime já no disco: o do aplicativo do provedor (o mais recente) e depois as cópias obtidas antes (a versão
    maior primeiro). Devolve (runtime, motivos das cópias recusadas)."""
    app_root = app_root if app_root is not None else app_runtimes_root()
    candidates: list[Runtime] = []
    if app_root.is_dir():
        found = [item for item in app_root.iterdir() if (item / REQUIRED[0]).is_file()]
        candidates += [Runtime(item, "app") for item in sorted(found, key=lambda item: item.stat().st_mtime, reverse=True)]
    own = folder(home)
    if own.is_dir():
        versions = [item for item in own.iterdir() if item.is_dir() and (item / RUNTIME_FOLDER).is_dir() and _version_key(item.name)]
        candidates += [Runtime(item / RUNTIME_FOLDER, "download", item.name)
                       for item in sorted(versions, key=lambda item: _version_key(item.name), reverse=True)]
    rejected: list[str] = []
    for candidate in candidates:
        problem = check_runtime(home, candidate.root, verify)
        if not problem:
            return candidate, rejected
        rejected.append(problem)
    return None, rejected


def interactive_desktop_problem() -> str:
    """Vazio se o processo roda numa estação de janelas interativa com tela; senão o motivo. Sonda a máquina, nunca presume."""
    if os.name != "nt":
        return "o Computer Use local só existe no Windows."
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class UserObjectFlags(ctypes.Structure):
        _fields_ = [("fInherit", ctypes.c_int), ("fReserve", ctypes.c_int), ("dwFlags", ctypes.c_uint32)]

    user32.GetProcessWindowStation.restype = ctypes.c_void_p
    user32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
                                                 ctypes.POINTER(ctypes.c_uint32)]
    station, flags, needed = user32.GetProcessWindowStation(), UserObjectFlags(), ctypes.c_uint32()
    if not station or not user32.GetUserObjectInformationW(station, 1, ctypes.byref(flags), ctypes.sizeof(flags), ctypes.byref(needed)):
        return f"não consegui consultar a estação de janelas (erro {ctypes.get_last_error()})."
    if not flags.dwFlags & WSF_VISIBLE:
        return "esta sessão não tem área de trabalho interativa (a estação de janelas não é visível)."
    if user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) <= 0:
        return "esta sessão não tem tela para capturar."
    return ""


def helper_problem(runtime: Runtime) -> str:
    """Vazio se o Windows deixa o ajudante nativo executar; senão o motivo. O ajudante recusa o argumento de teste e
    sai na hora: basta ele ter iniciado (política de bloqueio, antivírus e arquivo corrompido falham ao iniciar)."""
    try:
        process = subprocess.Popen([str(runtime.helper), "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as error:
        return f"o ajudante {runtime.helper.name} não inicia neste computador ({error.strerror or error})."
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    return ""


def codex_cli_problem(codex_cli: str) -> str:
    """Vazio se o Codex da sessão é um executável nativo (o `CODEX_CLI_PATH` do runtime precisa de um)."""
    if os.path.basename(codex_cli).lower().startswith("codex") and codex_cli.lower().endswith(".exe") and os.path.isfile(codex_cli):
        return ""
    return f"o Codex desta sessão ({codex_cli}) não é um executável nativo."


def evaluate(home: Path, codex_cli: str, desktop=interactive_desktop_problem, app_root: Path | None = None,
             verify=None, cwd: Path | None = None) -> Result:
    """Decisão do plano, sem rede, sem executar o ajudante e sem escrever nada além do cache de assinaturas: pronto,
    falta obter o runtime ou desligado com o motivo. A área de trabalho é sondada, não presumida; o ajudante é sondado
    na abertura (`finish`)."""
    result = _decide(home, codex_cli, desktop, app_root, verify, cwd)
    result.home = Path(home)
    return result


def _decide(home: Path, codex_cli: str, desktop, app_root: Path | None, verify, cwd: Path | None = None) -> Result:
    problem = desktop()
    if problem:
        return Result("degraded", reason=problem, action="Abra a sessão numa sessão do Windows com tela.")
    problem = codex_cli_problem(codex_cli)
    if problem:
        return Result("degraded", reason=problem, action="Instale o Codex nativo pelo launcher.")
    runtime, rejected = local_runtime(home, app_root, verify)
    if runtime is None:
        return Result("pending", reason="; ".join(rejected))
    problem = plan_problem(runtime, codex_cli, cwd)
    if problem:
        return Result("degraded", runtime=runtime, reason=f"o plano do Computer Use está incompleto: {problem}.",
                      action="Reinstale o runtime pelo canal oficial (apague a cópia incompleta) e abra a sessão de novo.")
    return Result("ready", session_options(runtime, codex_cli, home, cwd), runtime)


class RangeFile(io.RawIOBase):
    """Arquivo remoto só de leitura por requisições HTTP Range, com prazo total e tentativas limitadas por requisição."""

    def __init__(self, url: str, opener, deadline: float, clock=time.monotonic, sleep=time.sleep,
                 timeout: float = REQUEST_TIMEOUT, delays: tuple[float, ...] = RETRY_DELAYS):
        self.url, self.opener, self.deadline, self.clock, self.sleep = url, opener, deadline, clock, sleep
        self.timeout, self.delays = timeout, delays
        self.position = 0
        self.size = int(self._get(0, 0, True)[1])

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.position = {io.SEEK_SET: offset, io.SEEK_CUR: self.position + offset, io.SEEK_END: self.size + offset}[whence]
        return self.position

    def readinto(self, buffer) -> int:
        want = min(len(buffer), self.size - self.position)
        if want <= 0:
            return 0
        data = self._get(self.position, self.position + want - 1, False)[0]
        buffer[:len(data)] = data
        self.position += len(data)
        return len(data)

    def _get(self, start: int, end: int, want_total: bool) -> tuple[bytes, str]:
        last: Exception | None = None
        for attempt, delay in enumerate((0.0, *self.delays), 1):
            if delay:
                self.sleep(delay)
            remaining = self.deadline - self.clock()
            if remaining <= 0:
                raise FetchError(f"o prazo de {FETCH_DEADLINE:g} s para obter o runtime acabou.")
            try:
                request = urllib.request.Request(self.url, headers={"Range": f"bytes={start}-{end}", "User-Agent": "agent-launcher"})
                with self.opener.open(request, timeout=min(self.timeout, remaining)) as response:
                    if response.status != 206:
                        raise FetchError("o servidor do pacote oficial não aceita leitura parcial (HTTP Range).")
                    data = response.read()
                    total = response.headers.get("Content-Range", "").rpartition("/")[2]
                if len(data) != end - start + 1 or (want_total and not total.isdigit()):
                    raise OSError("resposta incompleta do servidor")
                return data, total
            except urllib.error.HTTPError as error:
                if error.code < 500:
                    raise FetchError(f"o servidor respondeu HTTP {error.code} em {self.url}.") from error
                last = error
            except (OSError, http.client.HTTPException) as error:
                last = error
        raise FetchError(f"sem resposta de {urllib.parse.urlsplit(self.url).hostname} depois de {len(self.delays) + 1} "
                         f"tentativas: {last}.")


def fetch(home: Path, lifecycle: Lifecycle, url: str = MSIX_URL, verify=None, deadline_seconds: float = FETCH_DEADLINE,
          clock=time.monotonic, sleep=time.sleep) -> Runtime:
    """Obtém só `cua_node` e os plugins do pacote oficial (cerca de 78 MB de 781 MB), confere a assinatura dos três
    executáveis e guarda por versão em `<dados>/computer-use/<versão>/`. A pasta só ganha o nome final depois da
    conferência; levanta FetchError com o motivo."""
    host = urllib.parse.urlsplit(url).hostname
    opener = _opener(url)
    lifecycle.event("início", f"obtendo o runtime do canal oficial ({host}), cerca de 78 MB; passados 15 minutos a "
                    "sessão abre sem Computer Use.", state="fetching")
    try:
        folder(home).mkdir(parents=True, exist_ok=True)
        with file_lock(folder(home) / "obter", timeout=deadline_seconds):
            remote = RangeFile(url, opener, clock() + deadline_seconds, clock, sleep)
            with zipfile.ZipFile(io.BufferedReader(remote, buffer_size=READ_BUFFER)) as archive:
                version = _package_version(archive)
                final = folder(home) / version
                runtime = Runtime(final / RUNTIME_FOLDER, "download", version)
                if not check_runtime(home, runtime.root, verify):
                    lifecycle.event("pronto", f"o runtime {version} já estava no disco.", state="ready", notify_user=False)
                    return runtime
                _extract(home, archive, final, lifecycle, verify)
    except LockBusy as error:
        raise FetchError(f"outra sessão obtendo o runtime não terminou no prazo: {error}") from error
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError) as error:
        raise FetchError(f"o pacote oficial veio corrompido ou num formato que não sei ler: {error}.") from error
    except OSError as error:
        raise FetchError(f"não consegui obter o runtime: {error}.") from error
    lifecycle.event("fim", f"runtime {version} obtido e verificado (assinatura da OpenAI), em {final}.", state="ready")
    return runtime


def _package_version(archive: zipfile.ZipFile) -> str:
    try:
        manifest = archive.read("AppxManifest.xml").decode("utf-8", "replace")
    except KeyError as error:
        raise FetchError("o pacote oficial não tem AppxManifest.xml.") from error
    found = re.search(r"<Identity\b[^>]*\bVersion=\"([^\"]+)\"", manifest)
    if not found or not VERSION_PATTERN.match(found.group(1)):
        raise FetchError("não consegui ler a versão do pacote oficial.")
    return found.group(1)


def _extract(home: Path, archive: zipfile.ZipFile, final: Path, lifecycle: Lifecycle, verify) -> None:
    members = [info for info in archive.infolist()
               if not info.is_dir() and info.filename.startswith(WANTED_PREFIXES) and "/swift/" not in info.filename]
    if not members:
        raise FetchError("o pacote oficial não traz o runtime do Computer Use.")
    if sum(info.file_size for info in members) > EXTRACT_LIMIT:
        raise FetchError("o runtime do pacote oficial passa do tamanho esperado; obtenção recusada.")
    partial = final.with_name(final.name + ".parte")
    shutil.rmtree(partial, ignore_errors=True)
    total, done, announced = sum(info.compress_size for info in members), 0, 0
    try:
        for info in members:
            relative = urllib.parse.unquote(info.filename)[len(STRIP_PREFIX):]
            target = (partial / relative).resolve()
            if partial.resolve() not in target.parents:
                raise FetchError(f"o pacote oficial traz um caminho inseguro ({info.filename}); obtenção recusada.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as stream:
                shutil.copyfileobj(source, stream, 1024 * 1024)
            done += info.compress_size
            while announced < 3 and done * 4 >= total * (announced + 1):
                announced += 1
                lifecycle.event("progresso", f"{announced * 25}% do runtime obtido.", state="fetching",
                                notify_user=announced == 2)
        problem = check_runtime(home, partial / RUNTIME_FOLDER, verify)
        if problem:
            raise FetchError(f"o runtime obtido foi recusado: {problem}.")
        shutil.rmtree(final, ignore_errors=True)
        replace_retrying(partial, final)
        _trust(home, final / RUNTIME_FOLDER)
    except OSError as error:
        raise FetchError(f"não consegui gravar o runtime em {final}: {error}.") from error
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def _sandbox_home_problem(home: Path) -> str:
    """Vazio se o `CODEX_HOME` gravável do `node_repl` existe (o sandbox só libera pasta que já existe); senão o motivo."""
    target = sandbox_home(home)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return f"não consegui criar a pasta {target} do Codex do Computer Use ({error.strerror or error})."
    return ""


HELPER_ACTION = "Libere o ajudante no antivírus ou na política de aplicativos e abra a sessão de novo."


def _restore_cursor(lifecycle: Lifecycle, restorer) -> None:
    """Desfaz o cursor em branco que uma sessão anterior do Computer Use pode ter deixado; falha é avisada, não fatal."""
    try:
        if restorer():
            lifecycle.event("cursor", "esquema de cursores recarregado: nenhuma sessão de Computer Use estava ativa.",
                            notify_user=False)
    except OSError as error:
        lifecycle.event("cursor", f"não consegui conferir o cursor do sistema: {error}.", notify_user=False)


_SESSION_OPTION_PREFIXES = ("mcp_servers.node_repl.", "features.prefer_mxc=",
                            "sandbox_workspace_write.writable_roots=")


def _without_session_options(command: list[str]) -> list[str]:
    """Comando sem os pares `-c` que `session_options` injeta; o resto, na ordem, fica."""
    kept, index = [], 0
    while index < len(command):
        if command[index] == "-c" and index + 1 < len(command) and \
                command[index + 1].startswith(_SESSION_OPTION_PREFIXES):
            index += 2
            continue
        kept.append(command[index])
        index += 1
    return kept


def finish(plan, lifecycle: Lifecycle | None = None, fetcher=fetch, helper=helper_problem, verify=None,
           cursor_restorer=None) -> None:
    """Abertura da sessão (`Harness.prepare`): conclui o que o plano deixou pendente e registra o resultado. Com o
    runtime no disco usa-o sem rede; sem ele, obtém do canal oficial (com prazo); sondado o ajudante, se nada disso serve
    a sessão segue sem Computer Use."""
    result = getattr(plan, "computer_use", None)
    if result is None:
        return
    home = result.home
    lifecycle = lifecycle or Lifecycle(home)
    try:
        if result.status == "pending":
            try:
                runtime = fetcher(home, lifecycle, verify=verify)
            except FetchError as error:
                result = Result("degraded", reason=f"não consegui obter o runtime: {error}",
                                action="Verifique a rede (o canal oficial é persistent.oaistatic.com) e abra a sessão de novo.")
            else:
                result = Result("ready", session_options(runtime, plan.command[0], home,
                                                         getattr(plan, "directory", None)), runtime)
        if result.status == "ready":
            _restore_cursor(lifecycle, cursor_restorer or cursor.restore_if_orphaned)
            # Validação prévia na abertura (o disco pode ter mudado desde o plano): nomeia o caminho ausente e a
            # sessão abre sem Computer Use, em vez de o servidor MCP falhar genérico dentro dela.
            incomplete = plan_problem(result.runtime, plan.command[0], getattr(plan, "directory", None))
            problem = (f"o plano do Computer Use está incompleto: {incomplete}." if incomplete else
                       _sandbox_home_problem(home) or helper(result.runtime))
            if problem:
                action = ("Reinstale o runtime pelo canal oficial (apague a cópia incompleta) e abra a sessão de novo."
                          if incomplete else HELPER_ACTION)
                result = Result("degraded", runtime=result.runtime, reason=problem, action=action)
        if result.status == "degraded":
            # As opções já podem estar no comando (plano pronto, abertura degradou): sem tirar, a sessão abriria
            # declarando um `node_repl` que o Launcher acabou de recusar — o contrário do aviso dado ao usuário.
            plan.command = _without_session_options(plan.command)
            lifecycle.event("desligado", result.reason, result.action, state="degraded")
            if result.notice not in plan.warnings:
                plan.warnings.append(result.notice)
        else:
            if not any(part.startswith("mcp_servers.node_repl.command=") for part in plan.command):
                plan.command += result.options
            lifecycle.event("pronto", f"usando o runtime {result.runtime.version or result.runtime.source} em "
                            f"{result.runtime.root}.", state="ready", notify_user=False)
    finally:
        lifecycle.flush()
        plan.computer_use = result
