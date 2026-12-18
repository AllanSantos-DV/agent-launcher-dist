"""Prévia do fim de uma conversa (Claude Code, Codex e Copilot CLI): as últimas mensagens do usuário e do assistente, em texto
simples, para a janela "Escolher conversa".

Só leitura: o transcript é aberto em modo binário e só os últimos TAIL_BYTES dele são lidos (uma leitura só, do fim). A linha
que o teto corta no começo é descartada, e uma linha maior que o teto fica sem prévia em vez de aparecer cortada no meio.
Linha inválida ou que não é mensagem apenas não entra; arquivo ilegível levanta OSError."""
from __future__ import annotations

import json
import os
from pathlib import Path

from agent_launcher.domain.conversation_usage import transcript
from agent_launcher.session.conversation_grep import MARKERS, message_parts

TAIL_BYTES = 1024 * 1024
MAX_MESSAGES = 6
MAX_CHARS = 600
ROLES = {"user": "Usuário", "assistant": "Assistente"}


def _tail_lines(path: Path, max_bytes: int) -> list[bytes]:
    """As linhas completas dentro dos últimos `max_bytes` do arquivo, em ordem."""
    with open(path, "rb") as stream:
        start = max(0, stream.seek(0, os.SEEK_END) - max_bytes)
        stream.seek(max(0, start - 1))
        data = stream.read(max_bytes + 1)
    lines = data.split(b"\n")
    return lines[1:] if start else lines


def tail_messages(cli: str, path: Path, count: int = MAX_MESSAGES, max_bytes: int | None = None) -> list[tuple[str, str]]:
    """As últimas `count` mensagens do transcript, como (papel, texto) da mais antiga para a mais recente."""
    markers, found = MARKERS[cli], []
    for raw in reversed(_tail_lines(path, TAIL_BYTES if max_bytes is None else max_bytes)):
        if not any(marker in raw for marker in markers):
            continue
        try:
            entry = json.loads(raw.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            continue
        found.extend(reversed(message_parts(cli, entry)))
        if len(found) >= count:
            break
    return found[:count][::-1]


def _shortened(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rstrip() + "…"


def preview_text(cli: str, conversation_id: str) -> str:
    """O fim da conversa como texto ("Usuário: …" e "Assistente: …", separados por linha em branco, cada mensagem
    truncada em MAX_CHARS); vazio quando a conversa não tem transcript legível por este módulo nem mensagem."""
    path = transcript(cli, conversation_id) if cli in MARKERS else None
    if path is None:
        return ""
    return "\n\n".join(f"{ROLES[role]}: {_shortened(text)}" for role, text in tail_messages(cli, path))
