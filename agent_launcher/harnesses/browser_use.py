"""Verificação de URL do Browser Use feita no próprio Launcher, nas sessões do Codex.

Antes de navegar ou ler uma página, o plugin Browser Use consulta `GET {base}/aura/site_status?site_url=<URL completa>`.
A base vem da variável `BROWSER_USE_BACKEND_API_URL`; com `local-permissivo` o Launcher a aponta para um respondedor
que ele mesmo sobe em 127.0.0.1, numa porta aleatória, e a URL visitada não sai da máquina. O respondedor liberta toda
URL, menos as que a lista de hosts do Launcher nega, e responde com erro limpo a qualquer outra rota (identidade e
autenticação do provedor não são atendidas). Nunca encaminha nada para fora.

O respondedor vive no processo Python que hospeda a sessão (`Codex.hosts_itself`): sobe na abertura, cai quando o Codex
termina, e o laço de aceitar bloqueia no `accept`, sem sondagem. Falha ao subir recusa a sessão com o motivo e a próxima
ação; queda no meio dela tenta subir de novo na mesma porta, um número limitado de vezes, e depois avisa."""
from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import os
import socket
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from agent_launcher.domain.errors import LauncherError
from agent_launcher.domain.files import read_json_state
from agent_launcher.harnesses import computer_use

VARIABLE = computer_use.BROWSER_USE_VARIABLE
SITE_STATUS_ROUTE = "/aura/site_status"
PERMISSIVE = {"feature_status": {"agent": False, "page_content": False}}
DENIED = {"feature_status": {"agent": True, "page_content": True}}
FOLDER = "browser-use"
LOG_NAME = "browser-use.log"
LOOPBACK = "127.0.0.1"
START_ATTEMPTS = 3
RETRY_DELAYS = (0.5, 2.0, 5.0)
READY_TIMEOUT = 5.0
REQUEST_TIMEOUT = 10.0
BACKLOG = 16
SELFCHECK_AGENT = "agent-launcher-selfcheck"
PROVIDER_ACTION = ("Para voltar ao comportamento anterior: `launcher.py preferences --browser-use-url-check provedor` "
                   "(ou só neste projeto: `launcher.py projects edit PROJETO --browser-use-url-check provedor`).")
CRASH_ACTION = ("Nesta sessão o Browser Use não consegue consultar o Launcher: nada vai ao provedor, mas a regra de hosts "
                "do Launcher deixou de valer (segundo a investigação, a navegação segue e a leitura de páginas é "
                "recusada). Feche e abra a sessão de novo.")


class ResponderError(Exception):
    """O respondedor não subiu ou não respondeu; a mensagem diz o motivo."""


class BadSiteUrl(ValueError):
    """O pedido não traz uma URL http(s) com host em `site_url`."""


class Policy:
    """Regra de hosts do Launcher: `deny` nega o host e seus subdomínios; `allow`, se não vazia, nega todo host que não é
    ela nem subdomínio dela. Negado vence permitido."""

    def __init__(self, allow: tuple[str, ...] = (), deny: tuple[str, ...] = ()):
        self.allow, self.deny = tuple(allow), tuple(deny)

    @staticmethod
    def host_of(url: str) -> str:
        """Host em minúsculas de uma URL http(s); BadSiteUrl se não há."""
        try:
            parts = urllib.parse.urlsplit(url)
            host = parts.hostname if parts.scheme in ("http", "https") else None
        except ValueError:
            host = None
        if not host:
            # Sem ecoar a URL: ela pode trazer caminho, query e credencial, e esta mensagem vai para o registro,
            # para a resposta ao plugin e para o diagnóstico — nenhum dos três precisa da URL, só do motivo.
            raise BadSiteUrl("site_url precisa ser uma URL http(s) com host.")
        return host.lower()

    @staticmethod
    def _matches(host: str, entries: tuple[str, ...]) -> str:
        return next((entry for entry in entries if host == entry or host.endswith("." + entry)), "")

    def denial(self, url: str) -> str:
        """Vazio se a URL é permitida; senão o motivo da negação."""
        host = self.host_of(url)
        if denied := self._matches(host, self.deny):
            return f"{host} está na lista de hosts negados do Launcher ({denied})."
        if self.allow and not self._matches(host, self.allow):
            return f"{host} não está na lista de permitidos do Launcher."
        return ""


class Lifecycle(computer_use.Lifecycle):
    """Registro, console, notificação e estado da verificação de URL, na mesma forma do Computer Use."""

    LABEL = "Verificação de URL do Browser Use"
    FOLDER = FOLDER
    LOG = LOG_NAME


def listen(port: int = 0) -> socket.socket:
    """Soquete de escuta só em loopback. Sem `SO_REUSEADDR` no Windows (ele deixaria outro processo ocupar a mesma
    porta); no POSIX ele é preciso para o respondedor voltar à mesma porta depois de uma queda, com a conexão
    anterior em TIME_WAIT — sem ele o rebind falha e a regra de hosts morre no meio da sessão."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((LOOPBACK, port))
        listener.listen(BACKLOG)
    except OSError:
        listener.close()
        raise
    return listener


def _json(status: int, body: dict) -> tuple[int, bytes]:
    return status, json.dumps(body, ensure_ascii=False).encode("utf-8")


def _error(status: int, code: str, message: str) -> tuple[int, bytes]:
    return _json(status, {"error": {"code": code, "message": message}})


class Handler(http.server.BaseHTTPRequestHandler):
    """Atende `GET /aura/site_status`; toda outra rota ou método recebe erro JSON limpo. `server` é o `Responder`."""

    timeout = REQUEST_TIMEOUT

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        if parts.path != SITE_STATUS_ROUTE:
            status, body = _error(404, "not_served_locally",
                                  f"O respondedor local do Launcher só atende {SITE_STATUS_ROUTE}; {parts.path} não é "
                                  "atendida aqui (identidade e autenticação do provedor ficam de fora).")
            return self._reply(status, body, f"GET {parts.path} -> 404 rota não atendida")
        site_url = (urllib.parse.parse_qs(parts.query).get("site_url") or [""])[0]
        try:
            reason = self.server.policy.denial(site_url)
        except BadSiteUrl as error:
            status, body = _error(400, "bad_site_url", str(error))
            return self._reply(status, body, f"GET {parts.path} -> 400 {error}")
        # Registro só com o host: caminho e query da página visitada não vão para o log (podem trazer token e
        # dado corporativo), e a decisão de hosts só depende do host.
        host = urllib.parse.urlsplit(site_url).hostname or ""
        status, body = _json(200, DENIED if reason else PERMISSIVE)
        self._reply(status, body, f"GET {parts.path} host={host} -> {'negado: ' + reason if reason else 'permitido'}")

    def _refuse(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        status, body = _error(405, "method_not_allowed",
                              f"O respondedor local do Launcher só atende GET {SITE_STATUS_ROUTE}.")
        self._reply(status, body, f"{self.command} {path} -> 405 método não atendido")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse

    def send_error(self, code, message=None, explain=None) -> None:
        """Pedido malformado ou método desconhecido: JSON limpo no lugar da página HTML da biblioteca."""
        status, body = _error(code, "bad_request", message or "pedido não atendido pelo respondedor local do Launcher.")
        self._reply(status, body, f"pedido malformado -> {code}")

    def _reply(self, status: int, body: bytes, line: str) -> None:
        if self.headers.get("User-Agent") != SELFCHECK_AGENT:
            self.server.record(line)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        """O registro do Launcher é o de `_reply` (URL sem query); o da biblioteca levaria o pedido inteiro ao stderr."""


class Responder:
    """O respondedor local: laço de aceitar numa thread, um pedido por thread de atendimento, tudo em 127.0.0.1.

    `make_listener(port)` cria o soquete (a porta 0 sorteia uma; depois de uma queda a mesma porta volta, porque a URL já
    foi entregue à sessão). `serving` marca que o laço está de pé. `on_failure(motivo)` é chamado quando a queda não se
    recupera em `delays` tentativas, e `on_recovered(tentativa, motivo)` quando se recupera."""

    def __init__(self, policy: Policy, record, make_listener=listen, delays: tuple[float, ...] = RETRY_DELAYS,
                 on_failure=None, on_recovered=None):
        self.policy, self.record, self.make_listener, self.delays = policy, record, make_listener, tuple(delays)
        self.on_failure, self.on_recovered = on_failure, on_recovered
        self.listener = None
        self.port = 0
        self.thread: threading.Thread | None = None
        self.serving = threading.Event()
        self._stopping = threading.Event()

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK}:{self.port}"

    def start(self, ready_timeout: float = READY_TIMEOUT) -> None:
        """Sobe o respondedor e confere que ele responde ao pedido real; ResponderError com o motivo se não."""
        self._stopping = threading.Event()
        self.listener = self.make_listener(0)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, name="browser-use-responder", daemon=True)
        self.thread.start()
        try:
            self._selfcheck(ready_timeout)
        except ResponderError:
            self.stop()
            raise

    def _selfcheck(self, timeout: float) -> None:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=timeout)
        try:
            connection.request("GET", SITE_STATUS_ROUTE + "?" + urllib.parse.urlencode({"site_url": "http://localhost/"}),
                               headers={"User-Agent": SELFCHECK_AGENT})
            response = connection.getresponse()
            if response.status != 200 or json.loads(response.read()) != PERMISSIVE:
                raise ResponderError(f"o respondedor em {self.url} deu uma resposta inesperada (HTTP {response.status}).")
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise ResponderError(f"o respondedor em {self.url} não respondeu em {timeout:g} s: {error}") from error
        finally:
            connection.close()

    def _serve(self) -> None:
        recovered = True
        while recovered:
            self.serving.set()
            try:
                self._accept_loop()
                recovered = False
            except OSError as error:
                self.serving.clear()
                recovered = self._recover(error)

    def _accept_loop(self) -> None:
        listener = self.listener
        accepting = True
        while accepting:
            try:
                connection, _address = listener.accept()
            except OSError:
                if not self._stopping.is_set():
                    raise
                accepting = False
            else:
                threading.Thread(target=self._handle, args=(connection,), daemon=True).start()

    def _handle(self, connection: socket.socket) -> None:
        try:
            Handler(connection, connection.getpeername(), self)
        except OSError:
            pass
        except Exception as error:
            self.record(f"erro no atendimento de um pedido: {type(error).__name__}: {error}")
        finally:
            connection.close()

    def _recover(self, error: OSError) -> bool:
        """Queda do laço de aceitar: fecha o soquete e tenta subir de novo na mesma porta, uma vez por espera de
        `delays`. True se voltou; False se a sessão acabou ou se esgotou as tentativas (e avisou a falha)."""
        reason = str(error)
        self.record(f"caiu: {reason}")
        with contextlib.suppress(OSError):
            self.listener.close()
        for number, delay in enumerate(self.delays, 1):
            if self._stopping.wait(delay):
                return False
            try:
                self.listener = self.make_listener(self.port)
            except OSError as again:
                reason = str(again)
                self.record(f"tentativa {number} de {len(self.delays)} de subir de novo falhou: {reason}")
                continue
            self.record(f"voltou a servir na tentativa {number}")
            if self.on_recovered:
                self.on_recovered(number, str(error))
            return True
        if self.on_failure:
            self.on_failure(reason)
        return False

    def stop(self) -> None:
        """Fecha o soquete (o `accept` bloqueado acorda com erro) e espera a thread acabar; pode ser repetido."""
        self._stopping.set()
        listener = self.listener
        if listener is not None:
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                listener.close()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(5.0)


def read_state(home: Path) -> dict | None:
    """Último estado gravado (`ready` ou `degraded`, com mensagem e ação); None se nunca houve."""
    return read_json_state(Path(home) / FOLDER / computer_use.STATE_NAME,
                           accept=lambda data: isinstance(data, dict) and "state" in data)


def describe_state(home: Path) -> str:
    """O estado da última sessão em uma linha: o que aconteceu e, se quebrou, o que fazer."""
    state = read_state(home)
    if not state:
        return "Verificação de URL do Browser Use: ainda não foi usada."
    action = f" {state['action']}" if state.get("action") else ""
    return f"Verificação de URL do Browser Use ({state['state']}): {state.get('message', '')}{action}"


@dataclass
class Check:
    """O que o plano pede (`plan.browser_use`): a pasta de dados do Launcher, as listas de hosts e, depois da abertura, o
    respondedor que está servindo a sessão e o ciclo de vida visível dele."""
    home: Path
    allow: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    responder: Responder | None = None
    lifecycle: Lifecycle | None = None


def start(plan, lifecycle: Lifecycle | None = None, make_listener=listen, delays: tuple[float, ...] = RETRY_DELAYS,
          ready_timeout: float = READY_TIMEOUT) -> None:
    """Abertura da sessão (`Harness.prepare`): sobe o respondedor, aponta `BROWSER_USE_BACKEND_API_URL` para ele no ambiente
    do plano e o põe a serviço da sessão. Sem a opção no plano, nada acontece. Falha depois de `START_ATTEMPTS`
    tentativas (cada uma com prazo de `ready_timeout`): registro, console, notificação e estado, e LauncherError com o
    motivo e a próxima ação; a sessão não abre, porque abrir sem a variável mandaria a URL ao provedor."""
    check = getattr(plan, "browser_use", None)
    if check is None:
        return
    lifecycle = check.lifecycle = lifecycle or Lifecycle(check.home)
    responder = Responder(
        Policy(check.allow, check.deny), lifecycle.record, make_listener, delays,
        on_failure=lambda reason: lifecycle.event(
            "queda", f"o respondedor local caiu no meio da sessão e não voltou depois de {len(delays)} tentativas: "
            f"{reason}", CRASH_ACTION, state="degraded"),
        on_recovered=lambda number, reason: lifecycle.event(
            "voltou", f"o respondedor local caiu ({reason}) e voltou na mesma porta (tentativa {number}).",
            state="ready", notify_user=False))
    failure = ""
    for attempt in range(1, START_ATTEMPTS + 1):
        try:
            responder.start(ready_timeout)
            break
        except (OSError, ResponderError) as error:
            failure = str(error)
            lifecycle.record(f"tentativa {attempt} de {START_ATTEMPTS} de subir falhou: {failure}")
            if attempt < START_ATTEMPTS and delays:
                threading.Event().wait(delays[min(attempt - 1, len(delays) - 1)])
    else:
        message = f"não consegui subir o respondedor local depois de {START_ATTEMPTS} tentativas: {failure}"
        lifecycle.event("falha", message, PROVIDER_ACTION, state="degraded")
        lifecycle.flush()
        raise LauncherError(f"Verificação de URL do Browser Use: {message} A sessão não abriu para que a URL das páginas "
                            f"não vá ao provedor. {PROVIDER_ACTION}")
    check.responder = responder
    plan.environment[VARIABLE] = responder.url
    # O respondedor é loopback: se o proxy corporativo capturasse 127.0.0.1, a consulta sairia da máquina (ou
    # morreria no proxy). `NO_PROXY`/`no_proxy` ganham o loopback sem perder o que já tinha; o proxy em si e a
    # CA corporativa seguem como o ambiente os definiu — o Launcher não contorna a política da empresa.
    bypass = ",".join(plan.environment.get(name, "") for name in ("NO_PROXY", "no_proxy"))
    merged = ",".join(dict.fromkeys([value.strip() for value in bypass.split(",") if value.strip()]
                                     + ["127.0.0.1", "localhost", "::1"]))
    plan.environment["NO_PROXY"] = merged
    plan.environment["no_proxy"] = merged
    rules = "" if not (check.allow or check.deny) else (
        f" Permitidos: {', '.join(check.allow) or 'todos'}; negados: {', '.join(check.deny) or 'nenhum'}.")
    lifecycle.event("pronto", f"as URLs do Browser Use são verificadas só nesta máquina, em {responder.url}.{rules}",
                    state="ready", notify_user=False)


def stop(plan, lifecycle: Lifecycle | None = None) -> None:
    """Fim da sessão: derruba o respondedor que `start` pôs no plano. Pode ser chamado sem ter subido, e repetido."""
    check = getattr(plan, "browser_use", None)
    if check is None or check.responder is None:
        return
    responder, check.responder = check.responder, None
    responder.stop()
    (lifecycle or check.lifecycle).record("fim: a sessão terminou; o respondedor encerrou.")
