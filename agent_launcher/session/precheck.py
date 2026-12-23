"""Pré-checagem de uma sessão sem abrir janela: as mesmas condições que `prepare_session` exige, respondidas em JSON."""
from __future__ import annotations

from pathlib import Path

from agent_launcher.domain.errors import LauncherError
from agent_launcher.domain.gateway import Gateway
from agent_launcher.harnesses import installers

SCHEMA = 1


def check(name: str, ok: bool, detail: str = "") -> dict:
    """Uma checagem do relatório: nome estável, resultado e o motivo quando falha."""
    return {"name": name, "ok": ok, "detail": detail}


def failed(error: Exception) -> dict:
    """Relatório de quando o pedido nem chega às checagens (projeto desconhecido)."""
    return {"schema": SCHEMA, "ok": False, "error": str(error), "checks": []}


def precheck(store, project: dict, reference: str | None, cli: str, model: str) -> dict:
    """Relatório da sessão de `cli` com `model` no `project`: pasta, conexão alcançável (uma tentativa, sem esperas),
    destino servido pela conexão, ferramenta instalada e regra de provedor. Cota esgotada não reprova (vai em `quota`,
    como no aviso de quem abre a sessão). Só a conexão faz rede; nada é gravado nem aberto."""
    folder = Path(project["path"]).is_dir()
    checks = [check("folder", folder, "" if folder else f"A pasta {project['path']} não existe.")]
    report = {"schema": SCHEMA, "ok": False, "project": {"id": project["id"], "name": project["name"],
                                                         "path": project["path"], "folder_exists": folder},
              "connection": None, "cli": cli, "model": model, "quota": "", "checks": checks}
    try:
        gateway = Gateway.for_project(store, project, reference)
    except LauncherError as error:
        checks.append(check("connection", False, str(error)))
        return report
    report["connection"] = {"id": gateway.connection["id"], "name": gateway.name}
    served = cli in gateway.clis
    checks.append(check("cli_served", served, "" if served else f"A conexão {gateway.name} não atende o {cli}."))
    installed = installers.locate(cli) is not None
    checks.append(check("cli_installed", installed, "" if installed else f"O {cli} não está instalado."))
    try:
        store.check_model(gateway.connection, model)
        checks.append(check("model_rule", True))
    except LauncherError as error:
        checks.append(check("model_rule", False, str(error)))
    try:
        report["quota"] = gateway.verify(tolerate_quota=True)
        checks.append(check("connection_reachable", True))
    except LauncherError as error:
        checks.append(check("connection_reachable", False, str(error)))
    report["ok"] = all(item["ok"] for item in checks)
    return report
