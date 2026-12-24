"""Matriz de compatibilidade modelo x destino (IDE/CLI), declarada num lugar só.

Veredito por destino a partir do catálogo da conexão: `compativel`, `incompativel` (com o motivo do adaptador) ou
`compativel-com-ressalva` (funciona pelo caminho do Launcher, com a ressalva nomeada). A tela do Antigravity mostra o veredito do modelo
escolhido; incompatibilidade aparece antes de lançar, nunca como troca silenciosa de modelo dentro do destino.

Fatos medidos com o agy 1.6.1 e o host do Foundry:
- Gemini 3+ assina a chamada de ferramenta (`extra_content.google.thought_signature`); cliente que descarta o campo
  leva 400 no turno seguinte. O endpoint local do Launcher guarda e devolve a assinatura (e usa o enchimento
  `skip_thought_signature_validator` quando o id é desconhecido), então o caminho pelo endpoint é compatível.
- O Copilot CLI reenvia `extra_content` (medido 1.0.126): compatível mesmo direto.
- O VS Code BYOK descarta o campo (microsoft/vscode#296713): só compatível apontando para o endpoint local.
- O `agy` só aceita os 32 primeiros modelos de `GET /v1/models`; pelo endpoint local o modelo da sessão vai no
  cabeçalho `X-Agent-Launcher-Model` e volta no início da lista. Direto ao host, modelo além do 32o é recusado pelo
  próprio `agy` ("not recognized"), e a IDE pode alternar para outro modelo sem avisar o Launcher.
"""
from __future__ import annotations

import re

from agent_launcher.domain.catalog import Catalog, ModelInfo

GEMINI = re.compile(r"(?:^|[./])gemini-", re.IGNORECASE)
VERDICTS = ("compativel", "compativel-com-ressalva", "incompativel")


def is_gemini(record: ModelInfo) -> bool:
    """Modelo Gemini pelo id (gcp.gemini-4-carbon, vertex_ai.gemini-4-argon, gemini-...)."""
    return bool(GEMINI.search(record.id))


def verdict(record: ModelInfo, catalog: Catalog, harness) -> tuple[str, str]:
    """(veredito, motivo) do modelo neste destino, pelo catálogo da conexão. Nunca levanta."""
    if not record.chat:
        return "incompativel", "não é modelo de conversa com ferramentas"
    refusal = harness.refusal(record, catalog)
    if refusal or not harness.eligible(record, catalog):
        return "incompativel", refusal or f"o host não serve este modelo num protocolo que o {harness.LABEL} fala"
    if is_gemini(record):
        if harness.ID == "antigravity":
            return ("compativel-com-ressalva",
                    "Gemini do gateway/tenant no agy só pelo endpoint local do Launcher (gateway de LLM do agy, "
                    "cabeçalho dos 32 modelos e assinatura de pensamento); direto ao host ou na IDE nativa sem "
                    "gateway, o modelo pode ser recusado/alternado")
        if harness.ID == "vscode":
            return ("compativel-com-ressalva",
                    "VS Code BYOK descarta a thought_signature do Gemini (400 na ferramenta); compatível apontando "
                    "para o endpoint local do Launcher, que guarda e devolve a assinatura")
        if harness.ID in ("copilot", "copilot_app"):
            return ("compativel-com-ressalva",
                    "compatível pelo endpoint local (assinatura de pensamento preservada); direto, depende de o "
                    "cliente reenviar extra_content")
    return "compativel", ""


def matrix(record: ModelInfo, catalog: Catalog, harnesses) -> dict[str, tuple[str, str]]:
    """{id do destino: (veredito, motivo)} para todos os destinos dados."""
    return {harness.ID: verdict(record, catalog, harness) for harness in harnesses}
