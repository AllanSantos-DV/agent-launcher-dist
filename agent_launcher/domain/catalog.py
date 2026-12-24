from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace


MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+\-]{0,199}(?:\[1m\])?\Z")
CLAUDE_FAMILIES = ("opus", "sonnet", "haiku", "fable")
# Destinos que o config.json da 1.0 conhece (last_cli, models por conexão). Os outros destinos ficam em
# selections.json (domain/store.py). A lista de destinos de verdade é o registro de adaptadores (harnesses/).
CLIS = ("claude", "codex")
NON_CHAT = re.compile(r"(?:^|[-./:])(?:image|realtime|live|nano-banana|audio|transcribe|tts|embedding|embed|rerank|moderation|search)(?:[-./:]|$)")
VENDOR = re.compile(r"(?:^|[./])(?:claude-|gpt-|o[134](?:[-.]|$)|codex)", re.IGNORECASE)


def base_model(model: str) -> str:
    return model.removesuffix("[1m]")


def native_cli(model: str) -> str:
    """CLI de origem do modelo pelo nome: claude-* é do Claude Code, gpt-*/o*/codex do Codex; o resto só via roteador."""
    lowered = model.lower()
    if re.search(r"(?:^|[./])claude-", lowered):
        return "claude"
    if re.search(r"(?:^|[./])(?:gpt-|o[134](?:[-.]|$)|codex)", lowered):
        return "codex"
    return ""


def positive_integer(value: object) -> int | None:
    if type(value) is int and 0 < value <= 100_000_000:
        return value
    return None


MEDIA_INPUTS = ("vision", "audio_input", "video_input")

PRICES = ("input_cost_per_token", "output_cost_per_token", "cache_read_input_token_cost",
          "cache_creation_input_token_cost")


def price(value: object) -> float | None:
    """Preço por token como o LiteLLM informa (US$); fora de [0, 1) ou não numérico = desconhecido."""
    if type(value) in (int, float) and 0 <= value < 1:
        return float(value)
    return None


def price_sides(record: ModelInfo) -> tuple[str | None, str | None]:
    """Preço por 1M de tokens (US$) de entrada e de saída como o usuário os lê; None no lado que o host não informou."""
    return tuple(None if value is None else f"{value * 1_000_000:g}" for value in
                 (record.input_cost_per_token, record.output_cost_per_token))


def price_label(record: ModelInfo) -> str | None:
    """Preço por 1M de tokens (US$) como "entrada/saída"; só o que o host informou, nunca zero no lugar de desconhecido."""
    if record.input_cost_per_token is None and record.output_cost_per_token is None:
        return None
    return "/".join("?" if side is None else side for side in price_sides(record))


def token_label(value: int | None) -> str:
    if value is None:
        return "não informada"
    if value >= 1_000_000:
        return f"{value / 1_000_000:g}M"
    if value >= 1000:
        return f"{value / 1000:g}k"
    return str(value)


def source_name(value: object) -> str | None:
    """Fonte como o conector a declarou, texto não vazio; qualquer outra coisa é desconhecida."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def known_mode(record: dict) -> str | None:
    """`mode` do registro se for um dos conhecidos; qualquer outra coisa é desconhecida."""
    return record.get("mode") if record.get("mode") in {"chat", "responses", "incompatible", "other"} else None


def bool_field(record: dict, key: str) -> bool | None:
    """Campo booleano do registro; qualquer outra coisa é desconhecida, nunca False no lugar de desconhecido."""
    return record.get(key) if type(record.get(key)) is bool else None


@dataclass(frozen=True)
class Deployment:
    """Uma implantação do modelo num agregador: a fonte e o que ela própria informa."""
    source: str | None = None
    mode: str | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    tools: bool | None = None
    responses: bool | None = None
    input_cost_per_token: float | None = None
    output_cost_per_token: float | None = None
    vision: bool | None = None
    audio_input: bool | None = None
    video_input: bool | None = None

    @classmethod
    def from_cache(cls, value: object) -> Deployment | None:
        """Implantação a partir de um dict do cache ou do model_info; None se não for dict, campo inválido vira None."""
        if not isinstance(value, dict):
            return None
        return cls(
            source_name(value.get("source")), known_mode(value),
            positive_integer(value.get("max_input_tokens")), positive_integer(value.get("max_output_tokens")),
            bool_field(value, "tools"), bool_field(value, "responses"), price(value.get("input_cost_per_token")),
            price(value.get("output_cost_per_token")), bool_field(value, "vision"), bool_field(value, "audio_input"),
            bool_field(value, "video_input"))


@dataclass(frozen=True)
class ModelInfo:
    id: str
    mode: str | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    tools: bool | None = None
    responses: bool | None = None
    # Preço por token (US$) do /v1/model/info do LiteLLM; só para a estimativa de uso (domain/usage.py).
    input_cost_per_token: float | None = None
    output_cost_per_token: float | None = None
    cache_read_input_token_cost: float | None = None
    cache_creation_input_token_cost: float | None = None
    # Entradas além de texto: True o host disse que aceita, False disse que não, None não informou.
    vision: bool | None = None
    audio_input: bool | None = None
    video_input: bool | None = None
    # Fonte do modelo, com o nome que o conector declarou; só existe em conector que declara segregação por fonte.
    source: str | None = None
    deployments: tuple[Deployment, ...] = ()

    @classmethod
    def from_cache(cls, value: dict) -> ModelInfo:
        if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not MODEL_PATTERN.fullmatch(value["id"]):
            raise ValueError("Modelo inválido no cache.")
        if value["id"] != base_model(value["id"]):
            raise ValueError("O cache deve conter IDs sem sufixos do CLI.")
        return cls(
            id=value["id"], mode=known_mode(value),
            max_input_tokens=positive_integer(value.get("max_input_tokens")),
            max_output_tokens=positive_integer(value.get("max_output_tokens")),
            tools=bool_field(value, "tools"),
            responses=bool_field(value, "responses"),
            **{key: price(value.get(key)) for key in PRICES},
            **{key: bool_field(value, key) for key in MEDIA_INPUTS},
            source=source_name(value.get("source")),
            deployments=tuple(found for found in map(Deployment.from_cache, value["deployments"]) if found)
            if isinstance(value.get("deployments"), (list, tuple)) else (),
        )

    @property
    def native_cli(self) -> str:
        return native_cli(self.id)

    @property
    def family(self) -> str:
        if self.native_cli != "claude":
            return ""
        tail = self.id.lower().split("claude-", 1)[1]
        return next((family for family in CLAUDE_FAMILIES if family in tail.split("-")), "")

    @property
    def provider(self) -> str:
        """Prefixo de rota do ID: bedrock.anthropic, vertex_ai.anthropic, openai.us, anthropic/, cc/..."""
        match = VENDOR.search(self.id)
        if match:
            return self.id[:match.start()]
        return self.id.split("/", 1)[0] if "/" in self.id else ""

    @property
    def chat(self) -> bool:
        """Modelo de conversa com ferramentas; imagem, áudio, embeddings e afins nunca entram nas listas dos CLIs."""
        if self.mode not in (None, "chat", "responses") or self.tools is False:
            return False
        return not NON_CHAT.search(self.id.lower())

    @property
    def one_million(self) -> bool:
        return self.max_input_tokens is not None and self.max_input_tokens >= 1_000_000

    @property
    def version(self) -> tuple:
        tail = self.id.split("claude-", 1)[-1]
        parts = re.findall(r"\d+", tail)
        version = tuple(int(part) for part in parts if len(part) < 6)
        dates = tuple(int(part) for part in parts if len(part) >= 6)
        stable = not any(marker in tail for marker in ("preview", "beta", "experimental"))
        return version, stable, dates, self.id

    def claude_id(self, verified: bool) -> str:
        # [1m] é sufixo nativo do Claude Code para modelos Claude; não se aplica a modelos de outros fornecedores.
        return self.id + ("[1m]" if verified and self.one_million and self.family else "")

    def to_cache(self) -> dict:
        return asdict(self)

    def without_source(self) -> ModelInfo:
        """O mesmo registro sem fonte, nele e nas implantações: as capacidades agregadas ficam."""
        return replace(self, source=None, deployments=tuple(replace(item, source=None) for item in self.deployments))


def merge_records(available: list, metadata: list) -> list[ModelInfo]:
    """Cruza /v1/models (o que está disponível) com /v1/model/info do LiteLLM (capacidades), pelo ID completo."""
    identifiers = {base_model(entry["id"]) for entry in available
                   if isinstance(entry, dict) and isinstance(entry.get("id"), str)
                   and MODEL_PATTERN.fullmatch(entry["id"])}
    grouped = {identifier: [] for identifier in identifiers}
    for entry in metadata:
        if not isinstance(entry, dict) or not isinstance(entry.get("model_name"), str):
            continue
        name = entry["model_name"]
        if name in grouped:
            info = entry.get("model_info")
            grouped[name].append(info if isinstance(info, dict) else {})

    def minimum(rows: list[dict], key: str) -> int | None:
        values = [positive_integer(row.get(key)) for row in rows]
        return min(values) if values and all(value is not None for value in values) else None

    def capability(rows: list[dict], key: str) -> bool | None:
        values = [row.get(key) for row in rows]
        if any(value is False for value in values):
            return False
        return True if values and all(value is True for value in values) else None

    def routable(rows: list[dict], key: str) -> bool | None:
        """Ferramentas/Responses entre implantações do mesmo id: uma que diz sim e outra que diz não é
        divergência do host (ex.: gcp.gemini-4-* com implantação vertex_ai com ferramentas e gemini sem),
        não ausência — vira desconhecido e o modelo continua listado; só some quando todas dizem não."""
        values = [row.get(key) for row in rows]
        if any(value is True for value in values) and any(value is False for value in values):
            return None
        return capability(rows, key)

    def cost(rows: list[dict], key: str) -> float | None:
        values = [value for value in (price(row.get(key)) for row in rows) if value is not None]
        return max(values) if values else None  # implantações com preços diferentes: a estimativa fica pela mais cara

    def deployment(row: dict) -> Deployment:
        return Deployment.from_cache({
            "source": row.get("litellm_provider"), "mode": row.get("mode"),
            "max_input_tokens": row.get("max_input_tokens"), "max_output_tokens": row.get("max_output_tokens"),
            "tools": row.get("supports_function_calling"), "responses": row.get("supports_responses_api"),
            "input_cost_per_token": row.get("input_cost_per_token"),
            "output_cost_per_token": row.get("output_cost_per_token"), "vision": row.get("supports_vision"),
            "audio_input": row.get("supports_audio_input"), "video_input": row.get("supports_video_input")})

    records = []
    for identifier in sorted(identifiers, key=str.casefold):
        rows = grouped[identifier]
        modes = {row.get("mode") for row in rows if isinstance(row.get("mode"), str)}
        mode = None
        if modes:
            # Implantação de conversa entre outras (ex.: chat + other no mesmo id do tenant) não esconde o modelo.
            mode = next((known for known in ("chat", "responses") if known in modes),
                        next(iter(modes)) if len(modes) == 1 else "incompatible")
            if mode not in ("chat", "responses", "incompatible"):
                mode = "other"
        responses = routable(rows, "supports_responses_api")
        if mode == "responses" and responses is None:
            responses = True
        deployments = tuple(deployment(row) for row in rows)
        sources = {item.source for item in deployments}
        records.append(ModelInfo(
            identifier, mode, minimum(rows, "max_input_tokens"), minimum(rows, "max_output_tokens"),
            routable(rows, "supports_function_calling"), responses,
            *(cost(rows, key) for key in PRICES),
            vision=capability(rows, "supports_vision"), audio_input=capability(rows, "supports_audio_input"),
            video_input=capability(rows, "supports_video_input"),
            source=sources.pop() if len(sources) == 1 else None, deployments=deployments,
        ))
    return records


def order_models(records: list, order: str) -> list:
    """Os modelos na ordem pedida: "name" (família e versão mais nova primeiro, a ordem de sempre), "context" (maior
    entrada primeiro) ou "price" (menor preço de entrada primeiro). Quem não tem o dado vai para o fim, na ordem do nome."""
    families = {"opus": 0, "sonnet": 1, "haiku": 2}
    ordered = sorted(records, key=lambda record: record.version, reverse=True)
    ordered.sort(key=lambda record: families.get(record.family, 3))
    values = {"context": lambda record: record.max_input_tokens, "price": lambda record: record.input_cost_per_token}
    if order not in values:
        return ordered
    known = [record for record in ordered if values[order](record) is not None]
    known.sort(key=values[order], reverse=order == "context")
    return known + [record for record in ordered if values[order](record) is None]


def generation(model: str) -> int:
    """Geração do GPT pelo nome (gpt-5.4-mini -> 5, gpt-6-astra -> 6); 0 se não for GPT."""
    match = re.search(r"(?:^|[./])gpt-(\d+)", model.lower())
    return int(match.group(1)) if match else 0


def prefers_responses(record: ModelInfo) -> bool:
    """GPT-5 em diante, série o e Codex: a OpenAI recomenda a API Responses para eles."""
    lowered = record.id.lower()
    return generation(lowered) >= 5 or bool(re.search(r"(?:^|[./])(?:o[134](?:[-.]|$)|codex)", lowered))


def protocol_for(record: ModelInfo, protocols, any_model: bool, consumes) -> str | None:
    """Protocolo para falar com este modelo, entre os que a conexão serve e o destino consome:
    Claude por Messages, GPT-5+ por Responses, o resto por Chat Completions; um host que traduz qualquer modelo
    (any_model) também serve os demais pelos outros protocolos."""
    if record.native_cli == "claude":
        preferred = ["messages", "chat_completions"]
    elif record.native_cli == "codex":
        preferred = (["responses", "chat_completions"] if prefers_responses(record) else ["chat_completions", "responses"])
        if record.responses is False:
            preferred.remove("responses")
    else:
        preferred = ["chat_completions"]
    if any_model:
        preferred += [protocol for protocol in ("messages", "responses", "chat_completions") if protocol not in preferred]
    return next((protocol for protocol in preferred if protocol in consumes and protocol in protocols), None)


@dataclass(frozen=True)
class Change:
    """Um modelo cujo preço ou janela mudou desde a última lista vista, com o rótulo de antes e o de agora."""
    id: str
    before: str
    after: str


@dataclass
class Catalog:
    """Modelos de UMA conexão. `clis` vem da conexão: os destinos (adaptadores) que consomem algum protocolo que o host
    serve; `protocols` são esses protocolos e `any_model` diz se o host traduz qualquer modelo para eles.
    `segregates_sources`: o conector da conexão se declara com fonte por modelo; sem isso nenhum registro tem fonte."""
    records: list[ModelInfo] = field(default_factory=list)
    status: str = "Catálogo indisponível; capacidades não confirmadas."
    verified: bool = False
    clis: frozenset = frozenset(CLIS)
    any_model: bool = False
    protocols: frozenset = frozenset(("messages", "responses"))
    segregates_sources: bool = False
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    price_changes: tuple[Change, ...] = ()
    window_changes: tuple[Change, ...] = ()

    def news(self, shown: int = 5) -> str:
        """Frase com os modelos que entraram, saíram ou mudaram de preço ou janela desde a última lista que o usuário viu
        ("" se nada mudou); os quatro campos só são preenchidos quando há uma lista vista para comparar (ver
        `Gateway.mark_news_seen`)."""
        def part(items: tuple[str, ...], singular: str, plural: str) -> str:
            if not items:
                return ""
            names = ", ".join(items[:shown]) + (f" e mais {len(items) - shown}" if len(items) > shown else "")
            return f"{len(items)} {singular if len(items) == 1 else plural} ({names})"
        prices = tuple(f"{item.id}: US$ {item.before} → {item.after} por 1M" for item in self.price_changes)
        windows = tuple(f"{item.id}: {item.before} → {item.after}" for item in self.window_changes)
        parts = [found for found in (part(self.added, "modelo novo", "modelos novos"),
                                     part(self.removed, "removido", "removidos"),
                                     part(prices, "preço alterado", "preços alterados"),
                                     part(windows, "janela alterada", "janelas alteradas")) if found]
        return f"Novidades do catálogo: {'; '.join(parts)}." if parts else ""

    def find(self, model: str) -> ModelInfo | None:
        return next((record for record in self.records if record.id == base_model(model)), None)

    def allows(self, record: ModelInfo, cli: str) -> bool:
        """O destino `cli` aceita este modelo nesta conexão? Quem decide é o adaptador (harnesses/); modelo que não é de
        texto (embedding, imagem, áudio) nunca passa, mesmo num adaptador que não o confira. `tools=False` não o tira
        daqui: quem exige ferramentas é o adaptador."""
        if cli not in self.clis or not replace(record, tools=None).chat:
            return False
        from agent_launcher.harnesses import registry  # import tardio: o catálogo não depende dos destinos
        harness = registry.find(cli)
        return harness is not None and harness.eligible(record, self)

    def for_cli(self, cli: str) -> list[ModelInfo]:
        return [record for record in self.records if self.allows(record, cli)]

    def describe(self, record: ModelInfo) -> str:
        label = f"entrada {token_label(record.max_input_tokens)}"
        if not self.verified:
            label += " • não confirmada"
        if record.max_output_tokens:
            label += f" • saída {token_label(record.max_output_tokens)}"
        if price_label(record):
            label += f" • US$ {price_label(record)} por 1M"
        label += "".join(f" • {title} {'sim' if state else 'não'}" for title, state in media_states(record) if state is not None)
        if record.family:
            label = f"{record.family.title()} • {label}"
        return f"{record.id} [{label}]"

    def claude_families(self, selected: ModelInfo) -> dict[str, ModelInfo]:
        mapping = {}
        for family in CLAUDE_FAMILIES:
            if selected.family == family:
                mapping[family] = selected
                continue
            candidates = [record for record in self.for_cli("claude") if record.family == family]
            if candidates:
                mapping[family] = max(candidates, key=lambda record: (record.provider == selected.provider, record.version))
        return mapping


def media_states(record: ModelInfo) -> tuple[tuple[str, bool | None], ...]:
    """Visão, áudio e vídeo do modelo, na ordem em que a lista os mostra."""
    return (("visão", record.vision), ("áudio", record.audio_input), ("vídeo", record.video_input))


MEDIA_COLUMNS = (("vision", "Visão", "vision"), ("audio_input", "Áudio", "audio"), ("video_input", "Vídeo", "video"))


def provider_name(provider: str) -> str:
    """O nome do provedor como a lista de modelos o mostra."""
    return {"bedrock.anthropic": "Bedrock", "vertex_ai.anthropic": "Vertex"}.get(provider, provider or "Direto")


def models_text(records: list, catalog) -> str:
    """A lista de modelos separada por tabulação: colada numa planilha, cada valor cai na sua coluna. A coluna Fonte só
    entra quando o conector do catálogo declara fontes."""
    with_source = catalog.segregates_sources
    lines = ["\t".join(["Modelo", "Provider", *(["Fonte"] if with_source else []), "Entrada", "Saída",
                        "Preço (US$ por 1M, entrada/saída)", *(title for _, title, _ in MEDIA_COLUMNS)])]
    for record in records:
        states = ["—" if state is None else "sim" if state else "não" for _title, state in media_states(record)]
        output = "—" if record.max_output_tokens is None else token_label(record.max_output_tokens)
        lines.append("\t".join([record.id, provider_name(record.provider), *([record.source or ""] if with_source else []),
                                 token_label(record.max_input_tokens), output, price_label(record) or "—", *states]))
    return "\n".join(lines)


def codex_context(record: ModelInfo, verified: bool) -> tuple[int | None, int | None]:
    window = record.max_input_tokens if verified else None
    if window is None:
        return None, None
    threshold = window * 9 // 10
    output = record.max_output_tokens
    if output is not None:
        threshold = min(threshold, window - min(output, window // 4))
    return window, max(1, threshold)
