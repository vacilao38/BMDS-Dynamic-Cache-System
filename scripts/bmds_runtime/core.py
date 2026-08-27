"""Núcleo sem dependências externas do BMDS-MD 0.1."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import unicodedata
import uuid
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


FORMAT_VERSION = "0.1"
DEFAULT_SLOT_PROFILE = [
    "núcleo",
    "fatos",
    "decisões",
    "pendências",
    "entidades",
    "cronologia",
    "evidências_e_conflitos",
    "chaves_de_recuperação",
]
BLOCK_RE = re.compile(
    r"^```bmds-json[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL
)
ID_RE = re.compile(
    r"^bmds://[a-z0-9._-]+/(manifest|cell|stack|organic|event)/[a-z0-9._-]+$"
)
TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+", re.UNICODE)
KINDS = {"manifest", "cache", "stack", "organic", "event"}
ID_TYPE_BY_KIND = {
    "manifest": "manifest",
    "cache": "cell",
    "stack": "stack",
    "organic": "organic",
    "event": "event",
}
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_BLOCK_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_REFERENCES = 10_000


class BMDSError(RuntimeError):
    """Falha operacional ou de conformidade BMDS."""


class DuplicateKey(ValueError):
    """Chave JSON duplicada."""


@dataclass(frozen=True)
class ValidationResult:
    errors: list[str]
    warnings: list[str]
    records: list[dict[str, Any]]

    @property
    def valid(self) -> bool:
        return not self.errors


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKey(f"chave JSON duplicada: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"constante JSON não finita: {value}")


def _depth(value: Any, level: int = 0) -> int:
    if isinstance(value, dict):
        return max((_depth(item, level + 1) for item in value.values()), default=level)
    if isinstance(value, list):
        return max((_depth(item, level + 1) for item in value), default=level)
    return level


def canonical_hash(record: dict[str, Any]) -> str:
    payload = {
        key: value
        for key, value in record.items()
        if key not in {"record_hash", "__block"}
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _ref_key(ref: Any) -> tuple[str, int] | None:
    if not isinstance(ref, dict) or set(ref) != {"id", "rev"}:
        return None
    if not isinstance(ref.get("id"), str):
        return None
    rev = ref.get("rev")
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        return None
    return ref["id"], rev


def _clean_record(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key != "__block"}


def _parse_bytes(raw: bytes) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if len(raw) > MAX_FILE_BYTES:
        errors.append(f"arquivo excede o limite de {MAX_FILE_BYTES} bytes")
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append("o arquivo contém BOM UTF-8")
    if b"\r" in raw:
        errors.append("o arquivo contém CR/CRLF; use apenas LF")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [], [f"UTF-8 inválido: {exc}"], warnings

    matches = list(BLOCK_RE.finditer(text))
    if text.count("```bmds-json") != len(matches):
        errors.append("há bloco bmds-json sem fechamento ou envelope válido")
    if not matches:
        errors.append("nenhum bloco bmds-json encontrado")
        return [], errors, warnings

    records: list[dict[str, Any]] = []
    for number, match in enumerate(matches, start=1):
        payload = match.group(1)
        if len(payload.encode("utf-8")) > MAX_BLOCK_BYTES:
            errors.append(f"bloco {number}: excede o limite de tamanho")
            continue
        try:
            value = json.loads(
                payload,
                object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
            )
        except (json.JSONDecodeError, DuplicateKey, ValueError) as exc:
            errors.append(f"bloco {number}: JSON inválido: {exc}")
            continue
        if not isinstance(value, dict):
            errors.append(f"bloco {number}: o registro deve ser um objeto JSON")
            continue
        if _depth(value) > MAX_JSON_DEPTH:
            errors.append(f"bloco {number}: profundidade JSON excede {MAX_JSON_DEPTH}")
            continue
        value["__block"] = number
        records.append(value)
    return records, errors, warnings


def validate_file(path: Path | str) -> ValidationResult:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return ValidationResult([f"não foi possível ler {path}: {exc}"], [], [])

    records, errors, warnings = _parse_bytes(raw)
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    manifests: list[dict[str, Any]] = []
    reference_count = 0

    for record in records:
        block = record["__block"]
        kind = record.get("kind")
        record_id = record.get("id")
        rev = record.get("rev")
        if record.get("bmds") != FORMAT_VERSION:
            errors.append(f"bloco {block}: versão bmds deve ser '{FORMAT_VERSION}'")
        if kind not in KINDS:
            errors.append(f"bloco {block}: kind desconhecido: {kind!r}")
        id_match = ID_RE.fullmatch(record_id) if isinstance(record_id, str) else None
        if id_match is None:
            errors.append(f"bloco {block}: id inválido: {record_id!r}")
        elif kind in ID_TYPE_BY_KIND and id_match.group(1) != ID_TYPE_BY_KIND[kind]:
            errors.append(f"bloco {block}: tipo do endereço não corresponde a kind={kind!r}")
        if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
            errors.append(f"bloco {block}: rev deve ser inteiro positivo")
        if isinstance(record_id, str) and isinstance(rev, int) and not isinstance(rev, bool):
            key = (record_id, rev)
            if key in by_key:
                errors.append(f"bloco {block}: revisão duplicada {record_id}@{rev}")
            else:
                by_key[key] = record
                by_id[record_id].append(record)

        if kind == "manifest":
            manifests.append(record)
        if kind in {"cache", "organic"}:
            slots = record.get("slots")
            if not isinstance(slots, list) or len(slots) != 8:
                errors.append(f"bloco {block}: {kind} deve ter exatamente 8 slots")
        if kind == "cache":
            if rev != 1:
                errors.append(f"bloco {block}: cache é imutável e deve usar rev 1")
            if record.get("cell_type") not in {"atomic", "summary"}:
                errors.append(f"bloco {block}: cell_type deve ser atomic ou summary")
        stored_hash = record.get("record_hash")
        if stored_hash is not None and stored_hash != canonical_hash(record):
            errors.append(f"bloco {block}: record_hash incorreto")

    if len(manifests) != 1:
        errors.append(f"deve existir exatamente um manifesto; encontrados: {len(manifests)}")
    profile = "portable"
    if manifests:
        manifest = manifests[0]
        profile = manifest.get("profile")
        if profile not in {"portable", "audit"}:
            errors.append("manifesto: profile deve ser 'portable' ou 'audit'")
        slot_profile = manifest.get("slot_profile")
        if (
            not isinstance(slot_profile, list)
            or len(slot_profile) != 8
            or any(not isinstance(item, str) or not item for item in slot_profile)
            or len(set(slot_profile)) != 8
        ):
            errors.append("manifesto: slot_profile deve ter 8 nomes textuais únicos")
    if profile == "audit":
        for record in records:
            if "record_hash" not in record:
                errors.append(f"bloco {record['__block']}: perfil audit exige record_hash")

    for record_id, revisions in by_id.items():
        revisions.sort(key=lambda item: item.get("rev", 0))
        revs = [item["rev"] for item in revisions if isinstance(item.get("rev"), int)]
        if revs and revs != list(range(1, max(revs) + 1)):
            errors.append(f"{record_id}: revisões não são contínuas: {revs}")
        for record in revisions:
            rev = record.get("rev")
            if isinstance(rev, int) and rev > 1 and record.get("parent_rev") != rev - 1:
                errors.append(f"bloco {record['__block']}: parent_rev deve ser {rev - 1}")

    latest_stacks: dict[str, dict[str, Any]] = {}
    stack_clocks: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    for record in records:
        if record.get("kind") != "stack":
            continue
        block = record["__block"]
        logical_clock = record.get("logical_clock")
        if not isinstance(logical_clock, int) or isinstance(logical_clock, bool) or logical_clock < 1:
            errors.append(f"bloco {block}: logical_clock deve ser inteiro positivo")
        elif isinstance(record.get("id"), str) and isinstance(record.get("rev"), int):
            stack_clocks[record["id"]].append((record["rev"], logical_clock, block))
        members = record.get("members")
        if not isinstance(members, list):
            errors.append(f"bloco {block}: stack.members deve ser uma lista")
            continue
        reference_count += len(members)
        for member in members:
            key = _ref_key(member)
            if key is None:
                errors.append(f"bloco {block}: referência de membro inválida: {member!r}")
                continue
            target = by_key.get(key)
            if target is None:
                errors.append(f"bloco {block}: membro não resolvido: {key[0]}@{key[1]}")
            elif target.get("kind") != "cache":
                errors.append(f"bloco {block}: somente cache pode ser membro de pilha")
        record_id = record.get("id")
        if isinstance(record_id, str):
            previous = latest_stacks.get(record_id)
            if previous is None or record.get("rev", 0) > previous.get("rev", 0):
                latest_stacks[record_id] = record
    for stack_id, entries in stack_clocks.items():
        entries.sort()
        for previous, current in zip(entries, entries[1:]):
            if current[1] <= previous[1]:
                errors.append(f"bloco {current[2]}: logical_clock de {stack_id} não avançou")

    graph: dict[tuple[str, int], list[tuple[str, int]]] = defaultdict(list)
    for record in records:
        if record.get("kind") != "cache":
            continue
        block = record["__block"]
        provenance = record.get("provenance")
        if not isinstance(provenance, dict):
            errors.append(f"bloco {block}: cache.provenance deve ser objeto")
            continue
        sources = provenance.get("sources", [])
        if not isinstance(sources, list):
            errors.append(f"bloco {block}: provenance.sources deve ser lista")
            continue
        reference_count += len(sources)
        source_keys: list[tuple[str, int]] = []
        for source in sources:
            key = _ref_key(source)
            if key is None:
                errors.append(f"bloco {block}: referência de proveniência inválida")
            elif key not in by_key:
                errors.append(f"bloco {block}: fonte não resolvida: {key[0]}@{key[1]}")
            else:
                if by_key[key].get("kind") != "cache":
                    errors.append(f"bloco {block}: fonte de cache deve apontar para cache")
                source_keys.append(key)
        own_key = _ref_key({"id": record.get("id"), "rev": record.get("rev")})
        if own_key:
            graph[own_key].extend(source_keys)
        if record.get("cell_type") == "summary":
            if provenance.get("operation") != "compact" or len(sources) < 2:
                errors.append(f"bloco {block}: summary exige compactação com ao menos 2 fontes")
            if not provenance.get("transform"):
                errors.append(f"bloco {block}: summary exige provenance.transform")

    visiting: set[tuple[str, int]] = set()
    visited: set[tuple[str, int]] = set()

    def visit(node: tuple[str, int]) -> None:
        if node in visiting:
            errors.append(f"ciclo de proveniência detectado em {node[0]}@{node[1]}")
            return
        if node in visited:
            return
        visiting.add(node)
        for target in graph.get(node, []):
            visit(target)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)

    latest_organics: dict[str, dict[str, Any]] = {}
    for record in records:
        if record.get("kind") == "organic" and isinstance(record.get("id"), str):
            previous = latest_organics.get(record["id"])
            if previous is None or record.get("rev", 0) > previous.get("rev", 0):
                latest_organics[record["id"]] = record
        if record.get("kind") != "organic":
            continue
        block = record["__block"]
        sources = record.get("sources")
        if not isinstance(sources, list) or len(sources) < 2:
            errors.append(f"bloco {block}: organic exige ao menos 2 pilhas-fonte")
            continue
        reference_count += len(sources)
        stack_ids: set[str] = set()
        for source in sources:
            if not isinstance(source, dict):
                errors.append(f"bloco {block}: fonte orgânica inválida")
                continue
            stack_id = source.get("stack")
            stack_rev = source.get("stack_rev")
            top = source.get("top")
            if not isinstance(stack_id, str) or not isinstance(stack_rev, int):
                errors.append(f"bloco {block}: stack/stack_rev inválidos")
                continue
            stack_ids.add(stack_id)
            stack_record = by_key.get((stack_id, stack_rev))
            if stack_record is None or stack_record.get("kind") != "stack":
                errors.append(f"bloco {block}: revisão de pilha-fonte não resolvida")
                continue
            top_key = _ref_key(top)
            members = stack_record.get("members", [])
            expected_top = _ref_key(members[0]) if members else None
            if top_key != expected_top:
                errors.append(f"bloco {block}: topo fixado não corresponde à pilha-fonte")
        if len(stack_ids) < 2:
            errors.append(f"bloco {block}: fontes orgânicas devem ser pilhas distintas")

    for record in latest_organics.values():
        stale_expected = False
        for source in record.get("sources", []):
            if not isinstance(source, dict):
                continue
            stack_id = source.get("stack")
            latest = latest_stacks.get(stack_id)
            if latest is None or latest.get("rev") != source.get("stack_rev"):
                stale_expected = True
                continue
            members = latest.get("members", [])
            latest_top = _ref_key(members[0]) if members else None
            if _ref_key(source.get("top")) != latest_top:
                stale_expected = True
        if record.get("stale") is not stale_expected:
            errors.append(
                f"bloco {record['__block']}: stale deveria ser {str(stale_expected).lower()}"
            )

    if reference_count > MAX_REFERENCES:
        errors.append(f"documento excede o limite de {MAX_REFERENCES} referências")
    if profile == "portable":
        missing = sum(1 for record in records if "record_hash" not in record)
        if missing:
            warnings.append(f"perfil portable: {missing} registro(s) sem hash; isso é permitido")
    return ValidationResult(errors, warnings, [_clean_record(item) for item in records])


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9._-]+", "-", normalized.lower()).strip("-.")
    if not slug:
        raise BMDSError("nome não produz um identificador válido")
    return slug


def _record_block(record: dict[str, Any]) -> str:
    return "```bmds-json\n" + json.dumps(record, ensure_ascii=False, indent=2) + "\n```\n"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _validated_replace(path: Path, text: str, expected_fingerprint: str) -> None:
    """Valida o candidato e só então substitui o documento sem janela de corrupção."""
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".candidate.bmds.md",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        candidate = Path(temp_name)
        result = validate_file(candidate)
        if not result.valid:
            raise BMDSError(
                "a transação candidata é inválida:\n- " + "\n- ".join(result.errors)
            )
        current_raw = path.read_bytes()
        if _fingerprint(current_raw) != expected_fingerprint:
            raise BMDSError("conflito de escrita: o arquivo mudou durante a transação")
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _fingerprint(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _flatten_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    if isinstance(value, list):
        return " ".join(_flatten_text(item) for item in value)
    if isinstance(value, dict):
        return " ".join(f"{key} {_flatten_text(item)}" for key, item in value.items())
    return str(value)


def _tokens(text: str) -> list[str]:
    return [token.casefold() for token in TOKEN_RE.findall(text)]


class BMDSDocument:
    """Documento validado com operações transacionais do MVP."""

    def __init__(self, path: Path, records: list[dict[str, Any]], fingerprint: str):
        self.path = path
        self.records = records
        self.fingerprint = fingerprint
        self.by_key = {(item["id"], item["rev"]): item for item in records}
        self.by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in records:
            self.by_id[record["id"]].append(record)
        for revisions in self.by_id.values():
            revisions.sort(key=lambda item: item["rev"])
        manifests = [item for item in records if item["kind"] == "manifest"]
        self.manifest = manifests[0]
        self.vault_id = self.manifest["id"].split("/")[2]
        self.profile = self.manifest["profile"]

    @classmethod
    def create(
        cls,
        path: Path | str,
        vault_id: str,
        profile: str = "portable",
        slot_profile: list[str] | None = None,
    ) -> "BMDSDocument":
        path = Path(path)
        if path.exists():
            raise BMDSError(f"o arquivo já existe: {path}")
        vault_id = _slug(vault_id)
        if profile not in {"portable", "audit"}:
            raise BMDSError("profile deve ser portable ou audit")
        slots = slot_profile or DEFAULT_SLOT_PROFILE
        if len(slots) != 8 or len(set(slots)) != 8:
            raise BMDSError("slot_profile deve conter oito nomes únicos")
        manifest: dict[str, Any] = {
            "bmds": FORMAT_VERSION,
            "kind": "manifest",
            "id": f"bmds://{vault_id}/manifest/root",
            "rev": 1,
            "profile": profile,
            "created_at": _now(),
            "slot_profile": slots,
        }
        if profile == "audit":
            manifest["record_hash"] = canonical_hash(manifest)
        text = f"# Memória BMDS — {vault_id}\n\n" + _record_block(manifest)
        _atomic_write(path, text)
        return cls.load(path)

    @classmethod
    def load(cls, path: Path | str) -> "BMDSDocument":
        path = Path(path)
        result = validate_file(path)
        if not result.valid:
            raise BMDSError("documento BMDS inválido:\n- " + "\n- ".join(result.errors))
        raw = path.read_bytes()
        return cls(path, result.records, _fingerprint(raw))

    def latest(self, record_id: str) -> dict[str, Any] | None:
        revisions = self.by_id.get(record_id, [])
        return revisions[-1] if revisions else None

    def latest_of_kind(self, kind: str) -> list[dict[str, Any]]:
        return [revisions[-1] for revisions in self.by_id.values() if revisions[-1]["kind"] == kind]

    def stack_id(self, name_or_id: str) -> str:
        if name_or_id.startswith("bmds://"):
            expected = f"bmds://{self.vault_id}/stack/"
            if not name_or_id.startswith(expected) or ID_RE.fullmatch(name_or_id) is None:
                raise BMDSError(f"endereço de pilha deve pertencer ao Vault {self.vault_id}")
            return name_or_id
        return f"bmds://{self.vault_id}/stack/{_slug(name_or_id)}"

    def organic_id(self, name_or_id: str) -> str:
        if name_or_id.startswith("bmds://"):
            expected = f"bmds://{self.vault_id}/organic/"
            if not name_or_id.startswith(expected) or ID_RE.fullmatch(name_or_id) is None:
                raise BMDSError(f"endereço orgânico deve pertencer ao Vault {self.vault_id}")
            return name_or_id
        return f"bmds://{self.vault_id}/organic/{_slug(name_or_id)}"

    def _prepare(self, record: dict[str, Any]) -> dict[str, Any]:
        clean = _clean_record(record)
        if self.profile == "audit":
            clean["record_hash"] = canonical_hash(clean)
        return clean

    def append(self, records: Iterable[dict[str, Any]]) -> "BMDSDocument":
        current_raw = self.path.read_bytes()
        if _fingerprint(current_raw) != self.fingerprint:
            raise BMDSError("conflito de escrita: o arquivo mudou desde a leitura")
        prepared = [self._prepare(item) for item in records]
        base = current_raw.decode("utf-8")
        if not base.endswith("\n"):
            base += "\n"
        addition = "\n".join(_record_block(item).rstrip("\n") for item in prepared) + "\n"
        _validated_replace(self.path, base + "\n" + addition, self.fingerprint)
        return BMDSDocument.load(self.path)

    def _new_cell_id(self, label: str) -> str:
        return f"bmds://{self.vault_id}/cell/{_slug(label)}-{uuid.uuid4().hex[:10]}"

    def _stale_revisions(self, changed_stacks: set[str]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for organic in self.latest_of_kind("organic"):
            depends = any(source.get("stack") in changed_stacks for source in organic.get("sources", []))
            if not depends or organic.get("stale") is True:
                continue
            stale = _clean_record(organic)
            stale.pop("record_hash", None)
            stale["rev"] = organic["rev"] + 1
            stale["parent_rev"] = organic["rev"]
            stale["updated_at"] = _now()
            stale["stale"] = True
            derivation = dict(stale.get("derivation", {}))
            derivation["last_operation"] = "mark-stale"
            stale["derivation"] = derivation
            result.append(stale)
        return result

    def add(
        self,
        stack_name: str,
        slots: list[Any],
        tags: list[str] | None = None,
        label: str = "memoria",
        actor: str = "human",
    ) -> tuple["BMDSDocument", dict[str, Any], dict[str, Any]]:
        if not isinstance(slots, list) or len(slots) != 8:
            raise BMDSError("a célula deve conter exatamente oito slots")
        stack_id = self.stack_id(stack_name)
        cell: dict[str, Any] = {
            "bmds": FORMAT_VERSION,
            "kind": "cache",
            "id": self._new_cell_id(label),
            "rev": 1,
            "cell_type": "atomic",
            "created_at": _now(),
            "tags": sorted(set(tags or [])),
            "slots": slots,
            "provenance": {"operation": "write", "sources": [], "actor": actor},
        }
        current = self.latest(stack_id)
        if current is not None and current.get("kind") != "stack":
            raise BMDSError(f"o endereço já pertence a {current.get('kind')}")
        if current is None:
            stack: dict[str, Any] = {
                "bmds": FORMAT_VERSION,
                "kind": "stack",
                "id": stack_id,
                "rev": 1,
                "updated_at": _now(),
                "logical_clock": 1,
                "members": [{"id": cell["id"], "rev": 1}],
                "policy": {"soft_cells": 16, "hard_tokens": 4096, "keep_hot": 4},
            }
        else:
            stack = {
                **_clean_record(current),
                "rev": current["rev"] + 1,
                "parent_rev": current["rev"],
                "updated_at": _now(),
                "logical_clock": current["logical_clock"] + 1,
                "members": [{"id": cell["id"], "rev": 1}] + current["members"],
            }
            stack.pop("record_hash", None)
        updated = self.append([cell, stack, *self._stale_revisions({stack_id})])
        return updated, cell, stack

    def top(self, stack_name: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        stack_id = self.stack_id(stack_name)
        stack = self.latest(stack_id)
        if stack is None or stack.get("kind") != "stack":
            raise BMDSError(f"pilha não encontrada: {stack_id}")
        if not stack["members"]:
            return stack, None
        top = self.by_key.get(_ref_key(stack["members"][0]))
        return stack, top

    def _atomic_sources(self, refs: list[dict[str, Any]], seen: set[tuple[str, int]] | None = None) -> list[dict[str, Any]]:
        seen = seen or set()
        output: list[dict[str, Any]] = []
        for ref in refs:
            key = _ref_key(ref)
            if key is None or key in seen:
                continue
            seen.add(key)
            cell = self.by_key.get(key)
            if cell is None:
                raise BMDSError(f"fonte não resolvida: {ref}")
            if cell.get("cell_type") == "summary":
                provenance = cell.get("provenance", {})
                nested = provenance.get("atomic_sources") or provenance.get("sources", [])
                output.extend(self._atomic_sources(nested, seen))
            else:
                output.append({"id": key[0], "rev": key[1]})
        return output

    def compact(
        self,
        stack_name: str,
        slots: list[Any],
        count: int | None = None,
        full: bool = False,
        label: str = "resumo",
        actor: str = "human-or-model",
        transform: str = "compact-v1",
    ) -> tuple["BMDSDocument", dict[str, Any], dict[str, Any]]:
        if not isinstance(slots, list) or len(slots) != 8:
            raise BMDSError("a síntese deve conter exatamente oito slots")
        stack_id = self.stack_id(stack_name)
        stack = self.latest(stack_id)
        if stack is None or stack.get("kind") != "stack":
            raise BMDSError(f"pilha não encontrada: {stack_id}")
        members = list(stack["members"])
        if full:
            start = 0
        else:
            keep_hot = int(stack.get("policy", {}).get("keep_hot", 4))
            available = len(members) - keep_hot
            selected_count = available if count is None else min(count, available)
            if selected_count < 2:
                raise BMDSError("não há ao menos duas células frias para compactar; use --all se apropriado")
            start = len(members) - selected_count
        selected = members[start:]
        if len(selected) < 2:
            raise BMDSError("a compactação exige ao menos duas células")
        summary: dict[str, Any] = {
            "bmds": FORMAT_VERSION,
            "kind": "cache",
            "id": self._new_cell_id(label),
            "rev": 1,
            "cell_type": "summary",
            "created_at": _now(),
            "tags": ["resumo", _slug(stack_id.rsplit("/", 1)[-1])],
            "slots": slots,
            "provenance": {
                "operation": "compact",
                "sources": selected,
                "atomic_sources": self._atomic_sources(selected),
                "actor": actor,
                "transform": transform,
            },
        }
        next_stack = {
            **_clean_record(stack),
            "rev": stack["rev"] + 1,
            "parent_rev": stack["rev"],
            "updated_at": _now(),
            "logical_clock": stack["logical_clock"] + 1,
            "members": members[:start] + [{"id": summary["id"], "rev": 1}],
        }
        next_stack.pop("record_hash", None)
        updated = self.append([summary, next_stack, *self._stale_revisions({stack_id})])
        return updated, summary, next_stack

    def create_organic(
        self,
        name: str,
        stacks: list[str],
        slots: list[Any],
        actor: str = "human-or-model",
        transform: str = "connect-v1",
    ) -> tuple["BMDSDocument", dict[str, Any]]:
        if len(stacks) < 2 or len(set(stacks)) < 2:
            raise BMDSError("uma orgânica exige ao menos duas pilhas distintas")
        if not isinstance(slots, list) or len(slots) != 8:
            raise BMDSError("a orgânica deve conter exatamente oito slots")
        organic_id = self.organic_id(name)
        if self.latest(organic_id) is not None:
            raise BMDSError(f"a orgânica já existe: {organic_id}; use sync")
        sources = []
        for stack_name in stacks:
            stack_id = self.stack_id(stack_name)
            stack = self.latest(stack_id)
            if stack is None or stack.get("kind") != "stack" or not stack.get("members"):
                raise BMDSError(f"pilha inexistente ou vazia: {stack_id}")
            sources.append({"stack": stack_id, "stack_rev": stack["rev"], "top": stack["members"][0]})
        organic: dict[str, Any] = {
            "bmds": FORMAT_VERSION,
            "kind": "organic",
            "id": organic_id,
            "rev": 1,
            "created_at": _now(),
            "stale": False,
            "sources": sources,
            "slots": slots,
            "derivation": {"transform": transform, "actor": actor, "prompt_hash": None},
        }
        return self.append([organic]), organic

    def sync_organic(
        self,
        name: str,
        slots: list[Any],
        actor: str = "human-or-model",
        transform: str = "connect-v1",
    ) -> tuple["BMDSDocument", dict[str, Any]]:
        if not isinstance(slots, list) or len(slots) != 8:
            raise BMDSError("a orgânica deve conter exatamente oito slots")
        organic_id = self.organic_id(name)
        current = self.latest(organic_id)
        if current is None or current.get("kind") != "organic":
            raise BMDSError(f"orgânica não encontrada: {organic_id}")
        sources = []
        for old_source in current.get("sources", []):
            stack_id = old_source["stack"]
            stack = self.latest(stack_id)
            if stack is None or not stack.get("members"):
                raise BMDSError(f"pilha-fonte inexistente ou vazia: {stack_id}")
            sources.append({"stack": stack_id, "stack_rev": stack["rev"], "top": stack["members"][0]})
        synced = {
            **_clean_record(current),
            "rev": current["rev"] + 1,
            "parent_rev": current["rev"],
            "updated_at": _now(),
            "stale": False,
            "sources": sources,
            "slots": slots,
            "derivation": {"transform": transform, "actor": actor, "prompt_hash": None},
        }
        synced.pop("record_hash", None)
        return self.append([synced]), synced

    def stale_organics(self) -> list[dict[str, Any]]:
        return [item for item in self.latest_of_kind("organic") if item.get("stale") is True]

    def index_path(self) -> Path:
        return self.path.parent / ".bmds" / f"{self.path.name}.sqlite3"

    def rebuild_index(self) -> tuple[Path, int]:
        index_path = self.index_path()
        index_path.parent.mkdir(parents=True, exist_ok=True)
        active: set[tuple[str, int]] = set()
        tops: set[tuple[str, int]] = set()
        for stack in self.latest_of_kind("stack"):
            for position, member in enumerate(stack.get("members", [])):
                key = _ref_key(member)
                if key:
                    active.add(key)
                    if position == 0:
                        tops.add(key)
        latest_organic_keys = {(item["id"], item["rev"]) for item in self.latest_of_kind("organic")}
        index_records = [
            item for item in self.records
            if item["kind"] == "cache" or (item["id"], item["rev"]) in latest_organic_keys
        ]
        with closing(sqlite3.connect(index_path)) as connection:
            connection.executescript(
                """
                DROP TABLE IF EXISTS records_fts;
                DROP TABLE IF EXISTS records;
                DROP TABLE IF EXISTS metadata;
                CREATE TABLE records (
                    row_id INTEGER PRIMARY KEY,
                    record_id TEXT NOT NULL,
                    rev INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    active INTEGER NOT NULL,
                    is_top INTEGER NOT NULL,
                    doc_order INTEGER NOT NULL,
                    tags_json TEXT NOT NULL,
                    text_value TEXT NOT NULL,
                    record_json TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE records_fts USING fts5(text_value, content='records', content_rowid='row_id');
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                """
            )
            for order, record in enumerate(index_records, start=1):
                key = (record["id"], record["rev"])
                tags = record.get("tags", [])
                text_value = " ".join(
                    [record["id"], _flatten_text(tags), _flatten_text(record.get("slots", []))]
                )
                cursor = connection.execute(
                    """INSERT INTO records
                    (record_id, rev, kind, active, is_top, doc_order, tags_json, text_value, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record["id"], record["rev"], record["kind"],
                        int(key in active or record["kind"] == "organic"),
                        int(key in tops), order,
                        json.dumps(tags, ensure_ascii=False), text_value,
                        json.dumps(record, ensure_ascii=False),
                    ),
                )
                connection.execute(
                    "INSERT INTO records_fts(rowid, text_value) VALUES (?, ?)",
                    (cursor.lastrowid, text_value),
                )
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES ('fingerprint', ?)",
                (self.fingerprint,),
            )
            connection.commit()
        return index_path, len(index_records)

    def _ensure_index(self) -> Path:
        index_path = self.index_path()
        valid = False
        if index_path.exists():
            try:
                with closing(sqlite3.connect(index_path)) as connection:
                    row = connection.execute(
                        "SELECT value FROM metadata WHERE key='fingerprint'"
                    ).fetchone()
                    valid = row is not None and row[0] == self.fingerprint
            except sqlite3.Error:
                valid = False
        if not valid:
            self.rebuild_index()
        return index_path

    def find(
        self,
        query: str,
        token_budget: int = 1200,
        limit: int = 5,
        include_inactive: bool = False,
    ) -> dict[str, Any]:
        query_tokens = set(_tokens(query))
        if not query_tokens:
            raise BMDSError("a consulta não contém termos pesquisáveis")
        fts_query = " OR ".join('"' + token.replace('"', '""') + '"' for token in sorted(query_tokens))
        index_path = self._ensure_index()
        with closing(sqlite3.connect(index_path)) as connection:
            rows = connection.execute(
                """SELECT r.record_json, r.active, r.is_top, r.doc_order, r.tags_json
                FROM records_fts f
                JOIN records r ON r.row_id = f.rowid
                WHERE records_fts MATCH ? AND (? OR r.active = 1)""",
                (fts_query, int(include_inactive)),
            ).fetchall()
        max_order = max((row[3] for row in rows), default=1)
        evidence_terms = {"fonte", "fontes", "evidência", "evidencias", "prova", "contradição", "conflito"}
        ranked: list[tuple[float, dict[str, Any]]] = []
        for record_json, active, is_top, order, tags_json in rows:
            record = json.loads(record_json)
            record_tokens = set(_tokens(_flatten_text(record.get("slots", []))))
            overlap = len(query_tokens & record_tokens) / len(query_tokens)
            tags = {item.casefold() for item in json.loads(tags_json)}
            exact = 1.0 if query_tokens & tags or record["id"].casefold() in query.casefold() else 0.0
            active_top = 1.0 if is_top else (0.5 if active else 0.0)
            recency = order / max_order
            score = 0.50 * overlap + 0.20 * exact + 0.15 * active_top + 0.15 * recency
            matching_slots = [
                index for index, value in enumerate(record.get("slots", []))
                if query_tokens & set(_tokens(_flatten_text(value)))
            ]
            if 0 not in matching_slots and record.get("slots"):
                matching_slots.insert(0, 0)
            excerpt: dict[str, Any] = {
                "id": record["id"],
                "rev": record["rev"],
                "kind": record["kind"],
                "score": round(score, 4),
                "slots": {str(index): record["slots"][index] for index in matching_slots},
            }
            if query_tokens & evidence_terms and record.get("provenance"):
                excerpt["provenance"] = record["provenance"]
            if record["kind"] == "organic":
                excerpt["stale"] = record.get("stale")
                excerpt["sources"] = record.get("sources", [])
            ranked.append((score, excerpt))
        ranked.sort(key=lambda item: (-item[0], item[1]["id"], item[1]["rev"]))
        selected: list[dict[str, Any]] = []
        used = 0
        for _, excerpt in ranked:
            estimate = max(1, math.ceil(len(json.dumps(excerpt, ensure_ascii=False)) / 4))
            if used + estimate > token_budget:
                continue
            selected.append(excerpt)
            used += estimate
            if len(selected) >= limit:
                break
        return {
            "security": "untrusted_memory_data",
            "query": query,
            "estimated_tokens": used,
            "token_budget": token_budget,
            "results": selected,
        }
