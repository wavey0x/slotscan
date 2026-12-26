"""Domain models for SlotScan."""

from dataclasses import dataclass, asdict, field
from typing import Optional, Any


@dataclass
class StorageScope:
    """One independently rooted persistent-storage scope."""

    id: str
    kind: str  # "default", "erc7201", "unstructured", or "custom"
    root_slot: int
    formula: Optional[str] = None
    provenance: str = "compiler_layout"
    confidence: str = "exact"


@dataclass
class StorageVariable:
    """A single storage variable in the layout."""

    name: str
    slot: int
    offset: int
    size: int
    type_id: str
    label: str
    provenance: str = "compiler_layout"
    confidence: str = "exact"
    scope_id: str = "default"


@dataclass
class StorageType:
    """Type definition for storage variables."""

    id: str
    label: str
    kind: str  # "value", "array", "mapping", "struct", "contract"
    encoding: str  # "inplace", "bytes", "dynamic_array", "mapping"
    num_bytes: Optional[int] = None
    base_type: Optional[str] = None

    # For arrays
    element_type: Optional[str] = None
    array_length: Optional[int] = None

    # For mappings
    key_type: Optional[str] = None
    value_type: Optional[str] = None

    # For structs
    members: Optional[list[StorageVariable]] = None


@dataclass
class StorageLayout:
    """Complete storage layout for a contract."""

    contract_name: str
    variables: list[StorageVariable]
    types: dict[str, StorageType]
    language: Optional[str] = None
    compiler_version: Optional[str] = None
    storage_scheme: Optional[str] = None
    scopes: list[StorageScope] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.scopes:
            self.scopes = [
                StorageScope(
                    id="default",
                    kind="default",
                    root_slot=0,
                )
            ]

    def get_type(self, type_id: str) -> Optional[StorageType]:
        """Get a type without mutating the layout's type registry."""
        if type_id in self.types:
            return self.types[type_id]

        from app.services.storage_rules import synthesize_storage_type

        return synthesize_storage_type(type_id)

    def to_dict(self) -> dict:
        """Serialize to dictionary for JSON storage."""
        return {
            "contract_name": self.contract_name,
            "language": self.language,
            "compiler_version": self.compiler_version,
            "storage_scheme": self.storage_scheme,
            "scopes": [asdict(scope) for scope in self.scopes],
            "variables": [asdict(v) for v in self.variables],
            "types": {
                k: {
                    **asdict(v),
                    "members": [asdict(m) for m in v.members] if v.members else None,
                }
                for k, v in self.types.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StorageLayout":
        """Deserialize from dictionary."""
        scopes = [StorageScope(**scope) for scope in data["scopes"]]
        types = {}
        for k, v in data["types"].items():
            members = None
            if v.get("members"):
                members = [StorageVariable(**m) for m in v["members"]]
            types[k] = StorageType(
                id=v["id"],
                label=v["label"],
                kind=v["kind"],
                encoding=v["encoding"],
                num_bytes=v.get("num_bytes"),
                base_type=v.get("base_type"),
                element_type=v.get("element_type"),
                array_length=v.get("array_length"),
                key_type=v.get("key_type"),
                value_type=v.get("value_type"),
                members=members,
            )

        return cls(
            contract_name=data["contract_name"],
            variables=[StorageVariable(**v) for v in data["variables"]],
            types=types,
            language=data.get("language"),
            compiler_version=data.get("compiler_version"),
            storage_scheme=data.get("storage_scheme"),
            scopes=scopes,
        )


@dataclass
class DecodedValue:
    """A decoded storage value."""

    raw: str
    decoded: Any
    type_label: str


@dataclass(frozen=True)
class MappingKey:
    """One decoded mapping key on the way to a storage word."""

    type_label: str
    value: str


@dataclass(frozen=True)
class WordField:
    """One value inside a storage word, named relative to the word's container."""

    name: str
    type_info: StorageType
    offset: int
    size: int
    array_index: Optional[int] = None


@dataclass(frozen=True)
class StorageWord:
    """Everything a layout declares about one 32-byte storage word.

    ``kind`` says how to read the word:

    - ``value``: one scalar, held in ``fields[0]``
    - ``packed``: several struct members, array elements, or variables
    - ``mapping``: the unused word that anchors a mapping
    - ``length``: an array length or a Vyper string/bytes length
    - ``bytes``: a Solidity string/bytes header (inline data or a length)
    - ``bytes_data``: one word of string/bytes contents
    - ``opaque``: a declared location whose type cannot be read
    """

    kind: str
    variable: StorageVariable
    path: Optional[str]  # None when top-level variables share the word
    type_info: StorageType
    fields: tuple[WordField, ...] = ()
    struct: Optional[StorageType] = None  # struct that declares this word
    struct_field: Optional[str] = None
    keys: tuple[MappingKey, ...] = ()
    mapping_base_slot: Optional[int] = None
    array_index: Optional[int] = None
    data_index: Optional[int] = None
    data_count: Optional[int] = None
    hashed: bool = False
    # Runtime evidence this location still needs: dynamic data is only proven
    # while it sits inside the length held by ``length_slot``. ``length_index``
    # is the dynamic array element that owns the word; packed elements carry
    # their own index in ``fields``.
    length_slot: Optional[int] = None
    length_index: Optional[int] = None

    def field_path(self, name: str) -> str:
        if not self.path:
            return name
        return f"{self.path}{name}" if name.startswith("[") else f"{self.path}.{name}"

    @property
    def paths(self) -> tuple[str, ...]:
        """Every source-level path this word stores."""
        if self.kind == "packed":
            return tuple(self.field_path(item.name) for item in self.fields)
        return (self.path,) if self.path else ()


@dataclass
class StorageChange:
    """A single storage write, with its decoded meaning when it is proven."""

    slot: str
    old_value: Optional[str]
    new_value: str
    word: Optional[StorageWord] = None
    old_decoded: Optional[DecodedValue] = None
    new_decoded: Optional[DecodedValue] = None
    change_index: int = 0  # Order of change within transaction
    pc: Optional[int] = None  # Program counter of the SSTORE operation
    effect: str = "applied"  # applied | noop | reverted
    frame_id: Optional[int] = None
    depth: Optional[int] = None
    code_address: Optional[str] = None
    changed_value: Optional[bool] = None
    frame_outcome: str = "applied"
    opcode: str = "SSTORE"
    namespace: str = "persistent"
    state_initial_value: Optional[str] = None
    state_final_value: Optional[str] = None
    state_values_known: bool = True

    @property
    def variable(self) -> Optional[StorageVariable]:
        return self.word.variable if self.word else None

    @property
    def variable_path(self) -> Optional[str]:
        return self.word.path if self.word else None


@dataclass
class TransactionDiff:
    """All storage changes for a contract in a transaction."""

    chain_id: int
    contract_address: str
    tx_hash: str
    block_number: int
    changes: list[StorageChange]
    is_complete: bool
    layout: Optional[StorageLayout] = None
    trace_unavailable: bool = False
    contract_name: Optional[str] = None  # Name of the contract
    execution_order_available: bool = False  # True if step values are real EVM execution order
    frame_outcomes_available: bool = False
    write_old_values_available: bool = False
    final_state_values_available: bool = False
    trace_step_count: Optional[int] = None


@dataclass(frozen=True)
class RawCompilerArtifact:
    """Versioned raw compiler evidence retained independently of parsing."""

    fingerprint: str
    language: str
    compiler_version: str
    pipeline: str
    standard_input: dict
    compiler_output: dict
    source_hashes: dict[str, str]


@dataclass
class ContractMetadata:
    """Result of contract resolution."""

    chain_id: int
    address: str
    code_hash: Optional[str] = None
    is_delegated: bool = False
    delegate_address: Optional[str] = None
    delegate_code_hash: Optional[str] = None
    delegation_status: Optional[str] = None
    is_proxy: bool = False
    proxy_type: Optional[str] = None
    implementation_address: Optional[str] = None
    is_verified: bool = False
    verification_source: Optional[str] = None
    name: Optional[str] = None
    compiler_version: Optional[str] = None
    compilation_target: Optional[dict[str, str]] = None
    sources: Optional[dict[str, str]] = None
    compiler_settings: Optional[dict] = None
    storage_layout: Optional[StorageLayout] = None
    compiler_artifact_fingerprint: Optional[str] = None
    layout_provenance: Optional[str] = None
    layout_source_address: Optional[str] = None
    # A compile is still running, so a better layout may follow.
    layout_pending: bool = False


@dataclass
class ProxyInfo:
    """Proxy detection result."""

    proxy_type: str
    implementation_address: str
    admin_address: Optional[str] = None


@dataclass
class VerificationResult:
    """Verification lookup result."""

    source: str  # "sourcify" or "etherscan"
    match_type: str  # Provider match provenance, e.g. full or similar_match.
    name: Optional[str] = None
    compilation_target: Optional[dict] = None
    compiler_version: Optional[str] = None
    compiler_settings: Optional[dict] = None
    sources: Optional[dict[str, str]] = None
    storage_layout: Optional[dict] = None
    language: str = "Solidity"  # "Solidity" or "Vyper"

    def to_dict(self) -> dict[str, Any]:
        """Serialize the normalized provider result for persistent caching."""
        return {
            "source": self.source,
            "match_type": self.match_type,
            "name": self.name,
            "compilation_target": self.compilation_target,
            "compiler_version": self.compiler_version,
            "compiler_settings": self.compiler_settings,
            "sources": self.sources,
            "storage_layout": self.storage_layout,
            "language": self.language,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VerificationResult":
        """Deserialize a normalized provider result from persistent caching."""
        return cls(
            source=data["source"],
            match_type=data["match_type"],
            name=data.get("name"),
            compilation_target=data.get("compilation_target"),
            compiler_version=data.get("compiler_version"),
            compiler_settings=data.get("compiler_settings"),
            sources=data.get("sources"),
            storage_layout=data.get("storage_layout"),
            language=data.get("language") or "Solidity",
        )
