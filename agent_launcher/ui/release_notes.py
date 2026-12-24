"""A nota da versão instalada ("O que mudou") e a leitura de textos markdown do pacote, sem Qt: o modo texto e a janela
de instruções leem a nota pelo mesmo caminho."""
from __future__ import annotations

from pathlib import Path

from agent_launcher.domain.errors import LauncherError

NOTES = Path(__file__).with_name("novidades.md")


def read_markdown(source: Path, what: str) -> str:
    """O texto de `source`; LauncherError nomeando `what` e o arquivo se não puder ser lido ou não for UTF-8."""
    try:
        return source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise LauncherError(f"Não foi possível ler {what} ({source}): {error}") from error


def release_notes_available() -> bool:
    """A instalação trouxe a nota da versão? O checkout de desenvolvimento não traz: só o pacote a leva."""
    return NOTES.is_file()


def release_notes_markdown() -> str:
    """A nota da versão instalada (a do RELEASE dela, que o pacote leva); LauncherError se a instalação não a trouxe."""
    return read_markdown(NOTES, "as novidades da versão")
