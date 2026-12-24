"""Avisos do Windows (toast) do processo oculto de atualização (`updater.py --background`): versão aplicada e teto de
gasto do mês. Só avisam sem interface aberta: com ela, a bandeja da janela já avisa (e o nível do teto dela fica no
store, nunca neste estado). Falha de aviso, de leitura do uso ou do estado vira texto devolvido para o update.log; nada
aqui derruba a atualização. Os imports ficam no topo de propósito: o módulo é carregado antes de a atualização trocar os
arquivos, e este módulo não importa nada depois dela."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from agent_launcher.domain import usage
from agent_launcher.domain.files import atomic_json, read_json_state
from agent_launcher.domain.store import Store
from agent_launcher.platform import instance, notify
from version import APP_NAME

STATE_FILE = "limit-notice-background.json"
LIMIT_LEVELS = {"warn": 80, "over": 100}
USAGE_TIMEOUT_S = 120  # o mesmo prazo da leitura do uso na janela; o cache do uso guarda o progresso para a próxima vez


class UsageReadTimeout(Exception):
    """A leitura do uso passou do prazo; o cache guarda o que já leu e a próxima verificação continua."""


def read_usage_with_timeout(home: Path, timeout: float = USAGE_TIMEOUT_S, read: Callable | None = None) -> dict:
    """Relatório de uso do mês do perfil de `home` (domain/usage.py) com prazo: a primeira leitura de um mês pode levar
    minutos. Levanta UsageReadTimeout se passa do prazo; qualquer erro da leitura sobe como está."""
    if read is None:
        read = usage.usage_report
    outcome: dict = {}

    def work():
        try:
            outcome["report"] = read(home)
        except BaseException as error:  # a exceção cruza a thread e é levantada de novo em quem espera
            outcome["error"] = error

    worker = threading.Thread(target=work, name="uso-em-segundo-plano", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise UsageReadTimeout(f"a leitura do uso passou de {timeout:g} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["report"]


def announce_update(version: str, notifier: Callable[[str, str], None] = notify.toast) -> str:
    """Toast da versão aplicada em segundo plano. Devolve o texto para o update.log quando o toast falha, senão vazio."""
    try:
        notifier(APP_NAME, f"Atualizado para a versão {version}. Reabra o {APP_NAME} para usar a versão nova.")
    except notify.NotifyError as error:
        return f"Aviso do Windows sobre a atualização não saiu: {error}"
    return ""


def noticed_level(state: dict | None, month: str, limit: float) -> int:
    """Nível do teto (80 ou 100) já avisado em segundo plano neste mês para este limite; 0 se nenhum, e também quando o
    estado guardado é de outro mês, de outro limite ou não tem o formato esperado."""
    if not (isinstance(state, dict) and state.get("month") == month and state.get("limit") == limit
            and type(state.get("level")) is int):
        return 0
    return state["level"]


def warn_limit(home: Path, notifier: Callable[[str, str], None] = notify.toast, read: Callable | None = None,
               timeout: float = USAGE_TIMEOUT_S) -> str:
    """Toast quando o gasto do mês do perfil de `home` passa de 80% e de 100% do teto (`usage --limit`), uma vez por
    nível, mês e limite. Sem teto não lê o uso. O nível avisado fica em limit-notice-background.json, separado do da
    janela, e só é guardado depois de o toast sair: falha do toast repete na próxima verificação.
    Devolve texto para o update.log (falha de leitura, de toast ou do estado) ou vazio."""
    try:
        limit = Store(home, recover=False).monthly_limit()
        if limit is None:
            return ""
        report = read_usage_with_timeout(home, timeout, read)
        status = usage.limit_status(report, limit)
        warning = usage.limit_warning(status)
        if warning is None:
            return ""
        level = LIMIT_LEVELS[status["level"]]
        state_path = Path(home) / STATE_FILE
        if level <= noticed_level(read_json_state(state_path), report["month"], limit):
            return ""
    except Exception as error:  # processo oculto: sem isto morreria sem deixar rastro no update.log
        return f"Aviso do teto de gasto não conferido ({type(error).__name__}): {error}"
    try:
        notifier(APP_NAME, warning)
    except notify.NotifyError as error:
        return f"Aviso do Windows sobre o teto de gasto não saiu: {error}"
    try:
        atomic_json(state_path, {"month": report["month"], "level": level, "limit": limit})
    except OSError as error:
        return f"Nível do aviso do teto não guardado ({error}); o toast pode repetir na próxima verificação."
    return ""


def run(home: Path, applied_version: str | None, notifier: Callable[[str, str], None] = notify.toast,
        window_open: Callable[[Path], bool] = instance.window_open, read: Callable | None = None,
        timeout: float = USAGE_TIMEOUT_S) -> list[str]:
    """Os avisos do processo oculto, depois da atualização: o da versão aplicada (se `applied_version`) e o do teto.
    Com a interface aberta nada é avisado nem lido. Devolve os textos para o update.log."""
    try:
        if window_open(home):
            return ["Interface aberta: os avisos ficam com a bandeja dela."]
    except OSError as error:
        return [f"Avisos do Windows pulados: não deu para ver se a interface está aberta ({error})."]
    notes = [announce_update(applied_version, notifier)] if applied_version else []
    notes.append(warn_limit(home, notifier, read, timeout))
    return [note for note in notes if note]
