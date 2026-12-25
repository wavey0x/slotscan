"""Describe Vyper storage types from verified source.

Vyper's compiler reports where a variable lives but not what a struct contains,
so member names, constants, and interfaces come from the source.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
import operator
import re

from app.models.domain import StorageType, StorageVariable
from app.utils.vyper import LEGACY_HASHED_STORAGE, VyperStoragePolicy

_IDENTIFIER = re.compile(r"[A-Za-z_]\w*\Z")
_MODULE_PREFIX = re.compile(r"\A(?:[A-Za-z_]\w*\.)+")
# Vyper 0.4 names an imported interface by its path in the compile directory.
_INTERFACE_FILE = re.compile(r"(?:interface\s+)?(?:[^\s\[\],]*/)?(\w+)\.vyi?\b")
# Vyper 0.4.0 prints flags as ``flag Role('ADMIN','MINTER')``.
_KIND_PREFIX = re.compile(r"\A(?:flag|enum|interface|struct)\s+([A-Za-z_][\w.]*)(?:\(.*\))?\Z")
_CONSTANT = re.compile(
    r"^([A-Za-z_]\w*)\s*:\s*(?:public\(\s*)?constant\([^\n=]+\)\s*=\s*(.+?)\s*$",
    re.MULTILINE,
)
_BLOCK = re.compile(r"^(struct|enum|flag|interface)\s+(\w+)\s*:\s*$")
_FIELD = re.compile(r"^\s+([A-Za-z_]\w*)\s*:\s*(.+?)\s*$")
_IMPORT = re.compile(
    r"^(?:from\s+\S+\s+)?import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$", re.MULTILINE
)
_INTEGER = re.compile(r"u?int(\d+)\Z")
_FIXED_BYTES = re.compile(r"bytes(\d+)\Z")
# Spellings from Vyper 0.1, which also wrote mappings as ``map(key, value)``.
_LEGACY_NAMES = {
    "string": "String",
    "bytes": "Bytes",
    "timestamp": "uint256",
    "timedelta": "uint256",
}
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
}


def strip_vyper_comments(source: str) -> str:
    return re.sub(r"#[^\n]*", "", source)


def unwrap_vyper_public(type_name: str) -> str:
    normalized = type_name.strip()
    while normalized.startswith("public(") and normalized.endswith(")"):
        normalized = normalized[7:-1].strip()
    return normalized


def _evaluate(expression: str, constants: dict[str, int]) -> int:
    """Evaluate the integer arithmetic allowed in a Vyper length."""

    def visit(node: ast.AST) -> int:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.Name) and node.id in constants:
            return constants[node.id]
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if type(node.op) in _OPERATORS:
                return _OPERATORS[type(node.op)](left, right)
            if isinstance(node.op, ast.Div) and right and left % right == 0:
                return left // right  # Integer division before Vyper 0.4.
            if isinstance(node.op, ast.Pow) and 0 <= right <= 256 and abs(left) < 2**256:
                return left**right
        raise ValueError(f"Unsupported Vyper length: {expression!r}")

    try:
        return visit(ast.parse(expression.strip(), mode="eval").body)
    except (SyntaxError, ZeroDivisionError) as exc:
        raise ValueError(f"Unsupported Vyper length: {expression!r}") from exc


def _split_arguments(text: str) -> tuple[str, str]:
    depth = 0
    for position, character in enumerate(text):
        depth += (character in "[(") - (character in "])")
        if character == "," and depth == 0:
            return text[:position].strip(), text[position + 1 :].strip()
    raise ValueError(f"Malformed Vyper type arguments: {text!r}")


def _split_subscript(type_name: str) -> tuple[str, str] | None:
    """Split ``base[inner]`` at the bracket that closes the type."""
    if not type_name.endswith("]"):
        return None
    depth = 0
    for position in range(len(type_name) - 1, -1, -1):
        depth += (type_name[position] == "]") - (type_name[position] == "[")
        if depth == 0:
            return type_name[:position].strip(), type_name[position + 1 : -1].strip()
    raise ValueError(f"Malformed Vyper type: {type_name!r}")


def name_interfaces(type_name: str) -> str:
    """Replace the file path of each imported interface with its name."""
    return _INTERFACE_FILE.sub(r"\1", type_name)


class VyperTypeBuilder:
    """Build ``StorageType`` entries, sharing one registry across variables."""

    def __init__(self, sources: Iterable[str], policy: VyperStoragePolicy):
        self.types: dict[str, StorageType] = {}
        self.constants: dict[str, int] = {}
        self._legacy = policy.storage_scheme == LEGACY_HASHED_STORAGE
        # Hashed layouts store the length at keccak(base) followed by payload
        # words. Sequential 0.2.x uses two metadata words, and 0.3.x and newer
        # use one.
        self._bytes_header_slots = (
            2
            if not self._legacy
            and policy.version is not None
            and policy.version < (0, 3, 0)
            else 1
        )
        # None marks a name that different modules define differently.
        self._structs: dict[str, tuple[tuple[str, str], ...] | None] = {}
        self._flags: set[str] = set()
        self._interfaces: set[str] = set()
        for source in sources:
            self._read(strip_vyper_comments(source))

    def _read(self, source: str) -> None:
        constants: dict[str, int] = {}
        for name, expression in _CONSTANT.findall(source):
            # ``public(constant(uint256))`` closes one more parenthesis.
            try:
                constants[name] = _evaluate(expression, constants)
            except ValueError:
                continue
        self.constants.update(constants)

        for name, alias in _IMPORT.findall(source):
            self._interfaces.add(alias or name.rsplit(".", 1)[-1])

        lines = source.splitlines()
        for index, line in enumerate(lines):
            match = _BLOCK.match(line)
            if not match:
                continue
            kind, name = match.groups()
            if kind == "interface":
                self._interfaces.add(name)
            elif kind != "struct":
                self._flags.add(name)
            else:
                fields = []
                for body in lines[index + 1 :]:
                    if body.strip() and not body[0].isspace():
                        break
                    if field := _FIELD.match(body):
                        fields.append(
                            (field[1], self._canonical_field(field[2], constants))
                        )
                known = self._structs.setdefault(name, tuple(fields))
                if known != tuple(fields):
                    self._structs[name] = None

    def _canonical_field(self, type_name: str, constants: dict[str, int]) -> str:
        try:
            return self.canonical(type_name, constants)
        except ValueError:
            return type_name  # Reported if a stored variable needs it.

    def canonical(
        self,
        type_name: str,
        constants: dict[str, int] | None = None,
    ) -> str:
        """Spell a type the way the compiler does, with literal lengths."""
        constants = self.constants if constants is None else constants
        type_name = unwrap_vyper_public(type_name)
        if type_name.startswith("map(") and type_name.endswith(")"):
            type_name = f"HashMap[{type_name[4:-1]}]"
        subscript = _split_subscript(type_name)
        if subscript is None:
            if named := _KIND_PREFIX.match(type_name):
                type_name = named[1]
            type_name = _MODULE_PREFIX.sub("", type_name)
            return _LEGACY_NAMES.get(type_name, type_name)
        base, inner = subscript
        base = _LEGACY_NAMES.get(base, base)
        if base == "HashMap":
            key, value = _split_arguments(inner)
            key = self.canonical(key, constants)
            return f"HashMap[{key}, {self.canonical(value, constants)}]"
        if base == "DynArray":
            element, length = _split_arguments(inner)
            element = self.canonical(element, constants)
            return f"DynArray[{element}, {_evaluate(length, constants)}]"
        if base not in {"String", "Bytes"}:
            base = self.canonical(base, constants)
        return f"{base}[{_evaluate(inner, constants)}]"

    def is_known(self, name: str) -> bool:
        """Whether a bare type name is fully described by the sources."""
        return bool(
            self._structs.get(name)
            or name in self._flags
            or name in self._interfaces
            or name in {"address", "bool", "decimal"}
            or _INTEGER.match(name)
            or _FIXED_BYTES.match(name)
        )

    def add(self, type_name: str, *, strict: bool = False) -> tuple[str, int]:
        """Register a type and return its id and width in slots.

        ``strict`` raises for names the sources do not explain instead of
        treating them as a single word.
        """
        registered = dict(self.types)
        try:
            return self._add(self.canonical(type_name), strict)
        except ValueError:
            self.types = registered
            raise

    def _add(self, type_name: str, strict: bool) -> tuple[str, int]:
        if known := self.types.get(type_name):
            return type_name, max(1, (known.num_bytes or 32) // 32)

        subscript = _split_subscript(type_name)
        if subscript is None:
            return self._add_named(type_name, strict)
        base, inner = subscript
        if base == "HashMap":
            key, value = _split_arguments(inner)
            return self._register(
                type_name,
                "mapping",
                "mapping",
                1,
                key_type=self._add(key, strict)[0],
                value_type=self._add(value, strict)[0],
            )
        if base in {"String", "Bytes"}:
            slots = self._bytes_header_slots + (int(inner) + 31) // 32
            return self._register(type_name, "value", "bytes", slots)

        dynamic = base == "DynArray"
        element, length_text = _split_arguments(inner) if dynamic else (base, inner)
        element, element_slots = self._add(element, strict)
        length = int(length_text)
        return self._register(
            type_name,
            "array",
            "dynamic_array" if dynamic else "inplace",
            length * element_slots + dynamic,
            element_type=element,
            array_length=length,
        )

    def _add_named(self, name: str, strict: bool) -> tuple[str, int]:
        if name in self._structs:
            return self._add_struct(name, strict)
        if strict and not self.is_known(name):
            raise ValueError(f"Unknown Vyper type: {name!r}")
        size, kind = 32, "value"
        if name in self._interfaces and name not in self._flags:
            size, kind = 20, "contract"
        elif name in {"address", "bool"}:
            size = 20 if name == "address" else 1
        elif match := _INTEGER.match(name):
            size = int(match[1]) // 8
        elif match := _FIXED_BYTES.match(name):
            size = int(match[1])
        self.types[name] = StorageType(name, name, kind, "inplace", num_bytes=size)
        return name, 1

    def _add_struct(self, name: str, strict: bool) -> tuple[str, int]:
        fields = self._structs[name]
        if fields is None:
            raise ValueError(f"Vyper struct {name} has conflicting definitions")
        struct = StorageType(
            name, f"struct {name}", "struct", "inplace", num_bytes=32, members=[]
        )
        self.types[name] = struct  # Stops recursive source types.
        members = []
        slot = 0
        for field_name, field_type in fields:
            type_id, slots = self._add(self.canonical(field_type), strict)
            members.append(
                StorageVariable(
                    name=field_name,
                    slot=slot,
                    offset=0,
                    size=slots * 32,
                    type_id=type_id,
                    label=type_id,
                    provenance="source_inference",
                    confidence="inferred",
                )
            )
            slot += 1 if self._legacy else slots
        struct.members = members
        struct.num_bytes = max(1, slot) * 32
        return name, max(1, slot)

    def _register(
        self,
        type_name: str,
        kind: str,
        encoding: str,
        slots: int,
        **fields,
    ) -> tuple[str, int]:
        # Every subscripted type starts a word of its own, even an empty array.
        slots = max(1, slots)
        self.types[type_name] = StorageType(
            type_name, type_name, kind, encoding, num_bytes=slots * 32, **fields
        )
        return type_name, slots
