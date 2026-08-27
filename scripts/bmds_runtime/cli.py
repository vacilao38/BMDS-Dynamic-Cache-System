"""Interface de linha de comando do BMDS-MD 0.1."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .core import BMDSDocument, BMDSError, validate_file


def _json_value(value: str | None, path: Path | None) -> Any:
    if (value is None) == (path is None):
        raise BMDSError("informe exatamente um entre --slots e --slots-json")
    try:
        if path is not None:
            payload = path.read_text(encoding="utf-8")
        else:
            payload = value or ""
        result = json.loads(payload)
    except (OSError, json.JSONDecodeError) as exc:
        raise BMDSError(f"não foi possível ler o JSON de slots: {exc}") from exc
    if not isinstance(result, list) or len(result) != 8:
        raise BMDSError("o JSON de slots deve ser uma lista com exatamente oito valores")
    return result


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _add_slots_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--slots", help="lista JSON inline com oito slots")
    group.add_argument("--slots-json", type=Path, help="arquivo JSON contendo oito slots")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bmds",
        description="Implementação de referência do BMDS-MD 0.1",
    )
    parser.add_argument("--version", action="version", version="BMDS-MD CLI 0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("init", help="cria uma memória BMDS")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--vault", required=True, help="identificador do Vault")
    command.add_argument("--profile", choices=["portable", "audit"], default="portable")

    command = sub.add_parser("validate", help="valida um arquivo BMDS")
    command.add_argument("arquivo", type=Path)

    command = sub.add_parser("add", help="adiciona célula ao topo de uma pilha")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--stack", required=True)
    command.add_argument("--label", default="memoria")
    command.add_argument("--tags", default="", help="tags separadas por vírgula")
    command.add_argument("--actor", default="human")
    _add_slots_arguments(command)

    command = sub.add_parser("top", help="mostra a revisão e o topo de uma pilha")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--stack", required=True)

    command = sub.add_parser("find", help="recupera memória lexicalmente")
    command.add_argument("arquivo", type=Path)
    command.add_argument("consulta")
    command.add_argument("--budget", type=int, default=1200)
    command.add_argument("--limit", type=int, default=5)
    command.add_argument("--include-inactive", action="store_true")

    command = sub.add_parser("compact", help="compacta um segmento com slots fornecidos")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--stack", required=True)
    command.add_argument("--count", type=int)
    command.add_argument("--all", action="store_true", dest="full")
    command.add_argument("--label", default="resumo")
    command.add_argument("--actor", default="human-or-model")
    command.add_argument("--transform", default="compact-v1")
    _add_slots_arguments(command)

    command = sub.add_parser("organic", help="cria uma célula orgânica")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--name", required=True)
    command.add_argument("--stacks", nargs="+", required=True)
    command.add_argument("--actor", default="human-or-model")
    command.add_argument("--transform", default="connect-v1")
    _add_slots_arguments(command)

    command = sub.add_parser("sync", help="sincroniza uma orgânica ou lista obsoletas")
    command.add_argument("arquivo", type=Path)
    command.add_argument("--name")
    command.add_argument("--check", action="store_true")
    command.add_argument("--actor", default="human-or-model")
    command.add_argument("--transform", default="connect-v1")
    group = command.add_mutually_exclusive_group()
    group.add_argument("--slots")
    group.add_argument("--slots-json", type=Path)

    command = sub.add_parser("rebuild-index", help="reconstrói o índice SQLite FTS5")
    command.add_argument("arquivo", type=Path)
    return parser


def run(args: argparse.Namespace) -> int:
    if args.command == "init":
        document = BMDSDocument.create(args.arquivo, args.vault, args.profile)
        _dump({"status": "created", "file": str(document.path), "vault": document.vault_id})
        return 0

    if args.command == "validate":
        result = validate_file(args.arquivo)
        _dump({"valid": result.valid, "errors": result.errors, "warnings": result.warnings})
        return 0 if result.valid else 1

    document = BMDSDocument.load(args.arquivo)
    if args.command == "add":
        slots = _json_value(args.slots, args.slots_json)
        tags = [item.strip() for item in args.tags.split(",") if item.strip()]
        _, cell, stack = document.add(args.stack, slots, tags, args.label, args.actor)
        _dump({"status": "added", "cell": {"id": cell["id"], "rev": 1}, "stack_rev": stack["rev"]})
    elif args.command == "top":
        stack, cell = document.top(args.stack)
        _dump({"stack": stack, "top": cell})
    elif args.command == "find":
        if args.budget < 1 or args.limit < 1:
            raise BMDSError("budget e limit devem ser positivos")
        _dump(document.find(args.consulta, args.budget, args.limit, args.include_inactive))
    elif args.command == "compact":
        if args.count is not None and args.count < 2:
            raise BMDSError("count deve ser no mínimo 2")
        slots = _json_value(args.slots, args.slots_json)
        _, summary, stack = document.compact(
            args.stack, slots, args.count, args.full, args.label, args.actor, args.transform
        )
        _dump({"status": "compacted", "summary": {"id": summary["id"], "rev": 1}, "stack_rev": stack["rev"]})
    elif args.command == "organic":
        slots = _json_value(args.slots, args.slots_json)
        _, organic = document.create_organic(
            args.name, args.stacks, slots, args.actor, args.transform
        )
        _dump({"status": "created", "organic": {"id": organic["id"], "rev": 1}})
    elif args.command == "sync":
        if args.check:
            _dump({"stale": document.stale_organics()})
        else:
            if not args.name:
                raise BMDSError("sync exige --name ou --check")
            slots = _json_value(args.slots, args.slots_json)
            _, organic = document.sync_organic(args.name, slots, args.actor, args.transform)
            _dump({"status": "synchronized", "organic": {"id": organic["id"], "rev": organic["rev"]}})
    elif args.command == "rebuild-index":
        path, count = document.rebuild_index()
        _dump({"status": "rebuilt", "index": str(path), "records": count})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except BMDSError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
