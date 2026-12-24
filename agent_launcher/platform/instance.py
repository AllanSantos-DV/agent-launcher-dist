"""Instância única da interface: mutex nomeado para quem chegou primeiro e dois eventos nomeados (pedido e confirmação)
para a segunda instância mandar a primeira se restaurar e vir para a frente. Só ctypes e a biblioteca padrão: a segunda
instância sai antes de importar o Qt. O escopo é a pasta de dados (`AGENT_LAUNCHER_HOME` isola testes); os perfis vivem
dentro dela e são trocados na própria interface."""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
import threading
import time
from pathlib import Path
from typing import Callable

ACK_SECONDS = 15
ERROR_ALREADY_EXISTS, WAIT_OBJECT_0, INFINITE = 183, 0, 0xFFFFFFFF
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, SYNCHRONIZE = 2, 5, 0x00100000
LOG_FILE = "instancia.log"
ASFW_ANY = 0xFFFFFFFF
REQUEST_FILE = "instancia-pedido.json"


def _object_name(home: Path, kind: str) -> str:
    digest = hashlib.sha256(str(Path(home).resolve()).lower().encode()).hexdigest()[:16]
    return f"Local\\AgentLauncher-{digest}-{kind}"


def _win32():
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    for name in ("SetEvent", "ResetEvent", "CloseHandle", "ReleaseMutex"):
        getattr(kernel, name).argtypes = [wintypes.HANDLE]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    return kernel


class Instance:
    """O dono de uma pasta de dados: quem pega o mutex atende os pedidos da segunda instância."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self._names = {kind: _object_name(home, kind) for kind in ("mutex", "request", "ack", "forward")}
        self._kernel = _win32()
        self._mutex = None
        self._request = self._checked(self._kernel.CreateEventW(None, False, False, self._names["request"]), "request")
        self._ack = self._checked(self._kernel.CreateEventW(None, False, False, self._names["ack"]), "ack")
        self._forward = self._checked(self._kernel.CreateMutexW(None, False, self._names["forward"]), "forward")

    @staticmethod
    def _checked(handle, what: str):
        """Falha alto quando o Windows recusa o objeto nomeado (por exemplo, a outra instância roda elevada)."""
        if not handle:
            error = ctypes.get_last_error()
            raise OSError(error, f"Não foi possível abrir o objeto de instância única '{what}': {ctypes.FormatError(error)}")
        return handle

    def claim(self) -> bool:
        """Pega o mutex; falso quando outra instância da mesma pasta já o tem."""
        handle = self._checked(self._kernel.CreateMutexW(None, False, self._names["mutex"]), "mutex")
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            self._kernel.CloseHandle(handle)
            return False
        self._mutex = handle
        return True

    def forward(self, request: dict, timeout: float = ACK_SECONDS) -> bool:
        """Pede à primeira instância para se restaurar e vir para a frente; verdadeiro se ela confirmou a tempo. Os
        pedidos de várias segundas instâncias são atendidos um de cada vez, para cada confirmação ter o seu pedido."""
        ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
        started = time.monotonic()
        if self._kernel.WaitForSingleObject(self._forward, int(timeout * 1000)) != WAIT_OBJECT_0:
            return False
        try:
            (self.home / REQUEST_FILE).write_text(json.dumps(request), encoding="utf-8")
            self._kernel.ResetEvent(self._ack)
            self._kernel.SetEvent(self._request)
            remaining = max(0.0, timeout - (time.monotonic() - started))
            return self._kernel.WaitForSingleObject(self._ack, int(remaining * 1000)) == WAIT_OBJECT_0
        finally:
            self._kernel.ReleaseMutex(self._forward)

    def listen(self, on_request: Callable[[dict], None]) -> threading.Thread:
        """Thread que chama `on_request(pedido)` a cada pedido; quem trata chama `acknowledge()` ao terminar. Um pedido
        que chegou antes do início da escuta fica sinalizado e é atendido ao começar."""
        def loop():
            while self._kernel.WaitForSingleObject(self._request, INFINITE) == WAIT_OBJECT_0:
                on_request(self._read_request())
            error = ctypes.get_last_error()
            with (self.home / LOG_FILE).open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} a escuta de pedidos parou: {ctypes.FormatError(error)}\n")
        thread = threading.Thread(target=loop, name="instancia-unica", daemon=True)
        thread.start()
        return thread

    def acknowledge(self) -> None:
        self._kernel.SetEvent(self._ack)

    def _read_request(self) -> dict:
        path = self.home / REQUEST_FILE
        try:
            request = json.loads(path.read_text(encoding="utf-8"))
            path.unlink(missing_ok=True)
        except (OSError, ValueError):
            return {}
        return request if isinstance(request, dict) else {}


def window_open(home: Path) -> bool:
    """Há uma interface aberta nesta pasta de dados? Só abre o mutex nomeado que ela segura, sem pegá-lo nem criar nada,
    então não atrapalha uma interface que esteja abrindo. Recusa por permissão também vale como aberta (ela roda
    elevada); qualquer outro erro do Windows levanta OSError."""
    kernel = _win32()
    handle = kernel.OpenMutexW(SYNCHRONIZE, False, _object_name(home, "mutex"))
    if handle:
        kernel.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == ERROR_FILE_NOT_FOUND:
        return False
    if error == ERROR_ACCESS_DENIED:
        return True
    raise OSError(error, f"Não foi possível conferir se a interface está aberta: {ctypes.FormatError(error)}")


def import_request(arguments: list[str]) -> dict:
    """Pedido da segunda instância: o `--import ARQUIVO` do duplo clique num .alprofile segue para a primeira."""
    for index, value in enumerate(arguments):
        if value == "--import" and index + 1 < len(arguments):
            return {"import": str(Path(arguments[index + 1]).resolve())}
        if value.startswith("--import="):
            return {"import": str(Path(value.split("=", 1)[1]).resolve())}
    return {}


def acquire_or_forward(arguments: list[str], home: Path, on_unresponsive: Callable[[], None],
                       timeout: float = ACK_SECONDS) -> Instance | None:
    """Primeira instância: devolve o `Instance` (a interface o mantém vivo e chama `listen`). Segunda: avisa a primeira,
    chama `on_unresponsive` se ela não confirmar a tempo e devolve None; quem chamou sai sem importar o Qt."""
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    instance = Instance(home)
    if instance.claim():
        return instance
    if not instance.forward(import_request(arguments), timeout):
        on_unresponsive()
    return None


def unresponsive_message(app_name: str) -> str:
    return (f"O {app_name} já está aberto, mas não respondeu ao pedido para vir para a frente.\n\n"
            f"Se a janela estiver travada, feche o processo pythonw.exe do {app_name} no Gerenciador de Tarefas e abra de novo.")


def show_unresponsive(app_name: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, unresponsive_message(app_name), app_name, 0x30)
    else:
        print(unresponsive_message(app_name), file=sys.stderr)
