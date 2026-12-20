"""Notificação do Windows (toast) sem janela de console, pelo PowerShell 5.1 que já vem no sistema."""
from __future__ import annotations

import subprocess

from agent_launcher.platform.terminal import powershell_env

POWERSHELL_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
    "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$texts = $xml.GetElementsByTagName('text'); "
    "$texts.Item(0).AppendChild($xml.CreateTextNode($env:AL_TITLE)) | Out-Null; "
    "$texts.Item(1).AppendChild($xml.CreateTextNode($env:AL_MESSAGE)) | Out-Null; "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:AL_APP).Show("
    "[Windows.UI.Notifications.ToastNotification]::new($xml))")


class NotifyError(Exception):
    """A notificação não pôde ser mostrada; a mensagem diz por quê."""


def toast(title: str, message: str) -> None:
    """Mostra uma notificação do Windows. Título e texto vão por variáveis de ambiente, nunca montados no script.
    Levanta NotifyError se o PowerShell falha, trava ou não existe."""
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
                                env=powershell_env({"AL_TITLE": title, "AL_MESSAGE": message, "AL_APP": POWERSHELL_APP_ID}),
                                capture_output=True, text=True, errors="replace", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NotifyError(f"o PowerShell não mostrou a notificação: {error}") from error
    if result.returncode != 0:
        raise NotifyError(f"o PowerShell recusou a notificação (código {result.returncode}): "
                          f"{(result.stderr or result.stdout).strip()[-200:] or 'sem mensagem'}")
