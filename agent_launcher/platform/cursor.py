"""Devolve o cursor do sistema quando o Computer Use do Codex o deixou em branco.

O `codex-computer-use.exe` troca os cursores do sistema por um cursor vazio enquanto controla a área de trabalho e um
processo gerente os restaura quando o dono sai. Uma saída abrupta (processo morto, troca de monitor ou de KVM no meio
da sessão) deixa a troca valendo: o mouse responde e o cursor não é desenhado. A troca vive só na memória da sessão do
Windows, o esquema em `HKCU\\Control Panel\\Cursors` segue íntegro, então recarregar o esquema a desfaz."""
from __future__ import annotations

import ctypes
import sys

SPI_SETCURSORS = 0x0057
HELPER_IMAGE = "codex-computer-use.exe"
TH32CS_SNAPPROCESS = 0x2


def running_images() -> set[str]:
    """Nomes em minúsculas dos executáveis vivos agora; vazio fora do Windows."""
    if sys.platform != "win32":
        return set()

    class Entry(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("usage", ctypes.c_uint32), ("pid", ctypes.c_uint32),
                    ("heap", ctypes.c_void_p), ("module", ctypes.c_uint32), ("threads", ctypes.c_uint32),
                    ("parent", ctypes.c_uint32), ("priority", ctypes.c_long), ("flags", ctypes.c_uint32),
                    ("image", ctypes.c_wchar * 260)]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel32.Process32FirstW.argtypes = kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_last_error() or ctypes.GetLastError(), "não consegui listar os processos")
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(Entry)
        images = set()
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            images.add(entry.image.lower())
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return images
    finally:
        kernel32.CloseHandle(snapshot)


def reload_scheme() -> None:
    """Recarrega o esquema de cursores do registro, o que desfaz qualquer troca feita só em memória."""
    if sys.platform != "win32":
        return
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0):
        raise OSError(ctypes.GetLastError(), "o Windows recusou recarregar o esquema de cursores")


def restore_if_orphaned(images=running_images, reload=reload_scheme) -> bool:
    """Recarrega o esquema quando nenhum `codex-computer-use.exe` está vivo (com ele vivo, o cursor em branco é
    legítimo e o gerente o restaura ao sair). Devolve se recarregou."""
    if HELPER_IMAGE in images():
        return False
    reload()
    return True
