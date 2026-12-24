#!/usr/bin/env python3
"""Monta o pacote Linux (.tar.gz) do Agent Launcher a partir da árvore do repo.

Só o runtime em Python (modo texto) + instalador + documentos dos recursos de sessão. Falha alto se entrar
arquivo da outra plataforma (.exe/.dll/.msix/.ps1/.cmd/.bat, nativo-bin/, interface-avalonia/) ou se faltar
arquivo obrigatório — pacote Linux com binário Windows é defeito de montagem, não detalhe.
Uso: python3 linux/pack.py [--out DIST]   (padrão: dist/agent-launcher-<versão>-linux.tar.gz)
"""
import argparse
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import version  # noqa: E402

REQUIRED = ("launcher.py", "version.py", "LICENSE", "linux/install.sh", "linux/README.md",
            "agent_launcher/ui/text.py", "agent_launcher/harnesses/computer_use.py",
            "agent_launcher/harnesses/browser_use.py")
ROOT_FILES = ("launcher.py", "version.py", "core.py", "catalog.py", "clis.py", "endpoint.py", "keys.py",
              "focus.py", "terminal.py", "updater.py", "desktop.py", "gui.py", "elevated.py", "LICENSE")
DOCS = ("docs/computer-use-local.md", "docs/browser-use-url-local.md", "docs/contrato-orquestrador.md")
FORBIDDEN_SUFFIXES = {".exe", ".dll", ".msix", ".ps1", ".cmd", ".bat", ".pyw"}
FORBIDDEN_PARTS = {"nativo-bin", "interface-avalonia", "nativo", "__pycache__", ".git"}


def collect(root: Path = ROOT) -> list[Path]:
    """Arquivos do pacote, relativos à raiz; ValueError nomeando o problema se a árvore não serve."""
    files = [root / name for name in ROOT_FILES if (root / name).is_file()]
    files += sorted(path for path in (root / "agent_launcher").rglob("*")
                    if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc")
    files += [root / name for name in DOCS if (root / name).is_file()]
    files += [root / "linux" / name for name in ("install.sh", "pack.py", "README.md")]
    relative = [path.relative_to(root) for path in files]
    missing = [name for name in REQUIRED if Path(name) not in relative]
    if missing:
        raise ValueError(f"faltam arquivos obrigatórios do pacote Linux: {', '.join(missing)}")
    offenders = [str(path) for path in relative
                 if path.suffix.lower() in FORBIDDEN_SUFFIXES or FORBIDDEN_PARTS & set(path.parts)]
    if offenders:
        raise ValueError(f"arquivo de outra plataforma no pacote Linux: {', '.join(sorted(offenders))}")
    return sorted(set(relative))


def pack(out: Path, root: Path = ROOT) -> Path:
    files = collect(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    prefix = f"agent-launcher-{version.VERSION}-linux"
    with tarfile.open(out, "w:gz") as archive:
        for relative in files:
            archive.add(root / relative, arcname=f"{prefix}/{relative.as_posix()}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / f"agent-launcher-{version.VERSION}-linux.tar.gz")
    options = parser.parse_args()
    try:
        out = pack(options.out)
    except ValueError as error:
        print(f"pack.py: {error}", file=sys.stderr)
        return 1
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
