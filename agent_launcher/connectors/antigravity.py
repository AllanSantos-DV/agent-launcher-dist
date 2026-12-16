"""Antigravity CLI (`agy`) com a conta Google: o agente nativo do Google, para os modelos Gemini.

A conexão não tem endereço nem chave: o login é do próprio `agy` (`agy login`, guardado no chaveiro do Windows) e a sessão
fala direto com o serviço do Google. Não passa pelo gateway nem pelo endpoint local: o `agy` só aceita endereço próprio com
`modelProvider: "gemini"`, `GEMINI_API_KEY` e `GOOGLE_GEMINI_BASE_URL`, e então fala a API nativa do Gemini
(`/v1beta/models/<modelo>:generateContent`), que os hosts de Messages, Responses e Chat Completions não servem (um
gateway real respondeu 404 a `/v1beta/...`). Por isso o conector declara só o protocolo `native`.

`verify` usa o código de saída de `agy login --status` (0 logado, 1 não logado) e `models` lê a saída de `agy models`.
"""
from agent_launcher.connectors import ConnectorError
from agent_launcher.connectors._http import EXTRA_MODELS, plain_records
from agent_launcher.domain.catalog import MODEL_PATTERN
from agent_launcher.domain.errors import LauncherError

NAME = "antigravity"
LABEL = "Google Antigravity (conta Google)"
HINT = ("Modelos Gemini no Antigravity CLI (agy), com a sua conta Google: sem endereço e sem chave. Entre antes com "
        "`agy login`. Só o Antigravity usa esta conexão; ela não passa pelo gateway nem pelo endpoint local.")
NATIVE = "login do agy (conta Google)"
FIELDS = (EXTRA_MODELS,)


def targets(options):
    return {"native": NATIVE, "any_model": False}


def _harness():
    from agent_launcher.harnesses import antigravity  # import tardio: o conector carrega com o pacote de conectores
    return antigravity


def _executable_with_login() -> str:
    try:
        return _harness().HARNESS.require_login()
    except LauncherError as error:
        raise ConnectorError(str(error)) from None


def verify(options):
    _executable_with_login()


def parse_models(output: str) -> list[str]:
    """Os ids da saída de `agy models`: uma linha por modelo, "id<TAB>nome de exibição". Saída vazia, linha sem tabulação ou
    id inválido é ConnectorError com o trecho, nunca uma lista que esconde a mudança de formato."""
    rows = [line.strip() for line in output.splitlines() if line.strip()]
    if not rows:
        raise ConnectorError("`agy models` não listou nenhum modelo.")
    found = []
    for row in rows:
        identifier, tab, _display_name = row.partition("\t")
        if not tab:
            raise ConnectorError(f"`agy models` devolveu um formato inesperado (esperava \"id<TAB>nome\"): {row!r}")
        if not MODEL_PATTERN.fullmatch(identifier.strip()):
            raise ConnectorError(f"`agy models` devolveu um id de modelo inválido: {identifier.strip()!r}")
        found.append(identifier.strip())
    return found


def models(options):
    executable = _executable_with_login()
    try:
        listed = _harness().list_models(executable)
    except LauncherError as error:
        raise ConnectorError(str(error)) from None
    return plain_records([{"id": identifier} for identifier in parse_models(listed)], options.get("extra_models", "")), False
