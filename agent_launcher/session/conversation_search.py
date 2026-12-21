"""Conversas de uma pasta ou de todos os projetos cadastrados, com o filtro de texto e a busca nas mensagens.

É a lista que a linha de comando (`conversations --grep --all-projects`) e a janela Escolher conversa (caixa "Todos os
projetos") mostram, para as duas não divergirem. Só lê os arquivos dos CLIs; os avisos dos tetos da busca (conversation_grep)
voltam na lista de `notes`, e quem chama decide onde mostrá-los."""
from __future__ import annotations

from pathlib import Path

from agent_launcher.domain import usage
from agent_launcher.domain.conversation_usage import conversation_usage
from agent_launcher.domain.store import Store
from agent_launcher.harnesses import registry
from agent_launcher.session.conversation_grep import grep_conversations
from agent_launcher.session.conversations import conversations_for


def found_conversations(store: Store, project: dict, cli: str | None = None) -> list:
    """Conversas da pasta do projeto nos CLIs de terminal (as deste perfil, se a pasta é compartilhada), mais recente
    primeiro."""
    directory = Path(project["path"]).expanduser().resolve()
    found = []
    for harness in registry.terminals():
        if cli is None or harness.ID == cli:
            found += conversations_for(store.home, harness, directory)
    return sorted(found, key=lambda item: item.updated, reverse=True)


def conversation_usages(home: Path, conversations: list) -> dict:
    """Custo e contexto de cada conversa da lista (por id), lidos dos transcripts (cache por arquivo)."""
    cache, tables = usage.FileCache(home), usage.price_table(home)
    found = {item.id: conversation_usage(home, item.cli, item.id, tables, cache) for item in conversations}
    cache.save()
    return found


def narrow_conversations(found: list, search: str = "", grep: str | None = None) -> tuple[list, list[str]]:
    """(conversas, avisos): `found` com o filtro `search` (só as que têm o texto no título, no CLI ou na data: a mesma regra
    do filtro da janela de conversas) e com `grep` (só as que têm o texto em alguma mensagem; lê os transcripts, e o que os
    tetos de conversation_grep deixaram sem ler vai nos avisos)."""
    query = search.strip().casefold()
    if query:
        found = [item for item in found if query in " ".join(
            (item.as_json()["updated"], item.cli, item.title)).casefold()]
    notes: list[str] = []
    if grep is not None:
        found, notes = grep_conversations(found, grep)
    return found, notes


def all_projects(store: Store, cli: str | None = None, search: str = "",
                 grep: str | None = None) -> tuple[list[tuple[dict, object]], list[str]]:
    """((projeto, conversa), avisos) de todos os projetos cadastrados, mais recente primeiro, filtradas por `search` e
    `grep`. O `grep` lê as conversas de todos os projetos numa varredura só: os tetos de conversation_grep valem para o
    total. A conversa que dois projetos enxergam (pastas que resolvem para a mesma pasta de conversas do CLI) vale uma vez,
    com o primeiro projeto. As pastas de conversa de cada CLI são varridas uma vez por projeto."""
    first: dict[tuple[str, str], tuple[dict, object]] = {}
    for project in store.projects:
        for item in found_conversations(store, project, cli):
            first.setdefault((item.cli, item.id), (project, item))
    pairs = sorted(first.values(), key=lambda pair: pair[1].updated, reverse=True)
    owner = {id(item): project for project, item in pairs}
    kept, notes = narrow_conversations([item for _, item in pairs], search, grep)
    return [(owner[id(item)], item) for item in kept], notes


def all_projects_with_usage(store: Store, cli: str | None = None) -> tuple[list[tuple[dict, object]], dict]:
    """As conversas de `all_projects` sem filtro, com o contexto e o custo de cada uma (por id): o que a janela precisa
    para mostrar a lista de todos os projetos de uma vez."""
    pairs, _ = all_projects(store, cli)
    return pairs, conversation_usages(store.home, [item for _, item in pairs])
