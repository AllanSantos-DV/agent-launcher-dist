"""Vigia das conexões que servem as sessões abertas: a marca de cota esgotada e o endpoint local parado viram balão na
bandeja. A leitura roda fora da thread da interface (`ConnectionWatchTask`); o que decide o balão (`ConnectionWatch`) não
depende de Qt."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

from agent_launcher.domain.errors import LauncherError
from agent_launcher.domain.store import Store
from agent_launcher.endpoint import registry as endpoints
from agent_launcher.ui.background import BackgroundTask
from agent_launcher.ui.connections import quota_warning

WATCH_INTERVAL_S = 10
STOPPED_SIGNALS = 3  # leituras seguidas de endpoint parado antes do aviso: o supervisor reinicia as quedas curtas


class Snapshot(NamedTuple):
    """Leitura da vigia: a chave do config.json que a produziu, as conexões que servem as sessões abertas (id -> conexão)
    e se o endpoint local de cada uma responde (None: a conexão nunca teve porta gravada ou o usuário o parou)."""
    key: tuple
    connections: dict[str, dict]
    running: dict[str, bool | None]


def config_key(home: Path, project_ids: Iterable[str]) -> tuple:
    """Muda quando o config.json é regravado ou o conjunto de projetos com sessão aberta muda."""
    stat = (Path(home) / "config.json").stat()
    return stat.st_mtime_ns, stat.st_size, frozenset(project_ids)


def serving_connections(store: Store, project_ids: Iterable[str]) -> dict[str, dict]:
    """A conexão de cada projeto com sessão aberta (a última usada nele, senão a padrão). Projeto de outro perfil ou
    sem conexão que o sirva fica de fora."""
    found = {}
    for project_id in project_ids:
        try:
            connection = store.connection_for(store.find(project_id))
        except LauncherError:
            continue
        found[connection["id"]] = connection
    return found


class ConnectionWatchTask(BackgroundTask):
    """Lê as conexões das sessões abertas fora da thread da interface. O config.json só é relido quando mudou desde a
    leitura anterior (`previous`) ou quando mudou o conjunto de projetos com sessão aberta; o endpoint é consultado
    (HTTP, prazo de 1,5 s por conexão) a cada leitura."""

    tag = "vigia"

    def __init__(self, home: Path, project_ids: Iterable[str], previous: Snapshot | None):
        super().__init__()
        self.home = Path(home)
        self.project_ids = frozenset(project_ids)
        self.previous = previous

    def outcome(self):
        key = config_key(self.home, self.project_ids)
        if self.previous is not None and self.previous.key == key:
            connections = self.previous.connections
        else:
            connections = serving_connections(Store(self.home, recover=False), self.project_ids)
        states = endpoints.status(self.home, list(connections.values()))
        running = {identifier: None if state["port"] is None or state["stopped"] else bool(state["running"])
                   for identifier, state in zip(connections, states)}
        return Snapshot(key, connections, running), ""


class EndpointDrop:
    """O que a vigia viu do endpoint de uma conexão: se já o viu no ar, quantas leituras seguidas parado e se esta queda já
    foi avisada."""

    def __init__(self):
        self.seen = False
        self.misses = 0
        self.warned = False


class ConnectionWatch:
    """Guarda o estado visto de cada conexão vigiada e decide os balões. A primeira leitura de uma conexão é só o ponto
    de partida: ninguém é avisado do que já estava assim quando a vigia a viu."""

    def __init__(self):
        self.marked: dict[str, bool] = {}
        self.drops: dict[str, EndpointDrop] = {}

    def forget_all(self) -> None:
        self.marked.clear()
        self.drops.clear()

    def feed(self, snapshot: Snapshot, notify: Callable[[str], bool]) -> None:
        """Aplica uma leitura: chama `notify(mensagem)` em cada transição. A transição só vira estado visto quando
        `notify` devolve True (o balão saiu); senão volta na leitura seguinte."""
        for gone in (set(self.marked) | set(self.drops)) - set(snapshot.connections):
            self.marked.pop(gone, None)
            self.drops.pop(gone, None)
        self.feed_quota(snapshot.connections, notify)
        self.feed_endpoints(snapshot.connections, snapshot.running, notify)

    def feed_quota(self, connections: dict[str, dict], notify: Callable[[str], bool]) -> None:
        """Marca de cota esgotada que apareceu ou saiu; a renovada, sem sair, não é transição."""
        for identifier, connection in connections.items():
            warning = quota_warning(connection)
            now, before = bool(warning), self.marked.get(identifier)
            if before is None or before == now:
                self.marked[identifier] = now
                continue
            message = (f"Conexão {connection['name']}: {warning}" if now
                       else f"A cota da conexão {connection['name']} voltou.")
            if notify(message):
                self.marked[identifier] = now

    def feed_endpoints(self, connections: dict[str, dict], running: dict[str, bool | None],
                       notify: Callable[[str], bool]) -> None:
        """Endpoint que foi visto no ar e falhou em STOPPED_SIGNALS leituras seguidas: um aviso por queda. Voltar ao ar
        zera a contagem e libera o aviso da queda seguinte; endpoint nunca visto no ar, ou sem porta gravada, não avisa."""
        for identifier, connection in connections.items():
            alive = running.get(identifier)
            if alive is None:
                continue
            drop = self.drops.setdefault(identifier, EndpointDrop())
            if alive:
                drop.seen, drop.misses, drop.warned = True, 0, False
            elif drop.seen:
                drop.misses += 1
                if drop.misses >= STOPPED_SIGNALS and not drop.warned and notify(
                        f"O endpoint local da conexão {connection['name']} parou e não voltou sozinho. A sessão aberta "
                        "nela fica sem resposta até ele subir de novo: em Conexões, selecione a conexão e use Iniciar "
                        "(Ver log mostra o motivo)."):
                    drop.warned = True
