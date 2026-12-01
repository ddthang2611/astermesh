from dataclasses import dataclass, field


# static import specification container
@dataclass(slots=True)
class ImportSpec:
    local_name: str | None
    raw_specifier: str
    imported_symbol: str | None = None
    is_default: bool = False
    is_namespace: bool = False
    is_side_effect: bool = False


# barrel re-export specification container
@dataclass(slots=True)
class ReexportSpec:
    raw_specifier: str
    exported_name: str | None = None
    source_symbol: str | None = None
    is_star: bool = False
    is_namespace: bool = False


# method call site metadata
@dataclass(slots=True)
class CallSite:
    raw_name: str
    arity: int = 0
    receiver_var: str | None = None
    chain: tuple[tuple[str, int], ...] = ()
    arg_types: tuple[str, ...] = ()


# raw entity extracted from ast
@dataclass(slots=True)
class RawEntity:
    name: str
    fqn: str
    kind: str
    line_start: int
    line_end: int
    parent_fqn: str | None = None
    parameters: list[str] = field(default_factory=list)
    bases: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    renders: list[str] = field(default_factory=list)
    injects: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    # names declared inside the callable scope (params, local const/let, inner fns)
    local_names: set[str] = field(default_factory=set)
    is_async: bool = False
    is_method: bool = False
    is_exported: bool = False
    language_family: str = ""
    namespace_fqn: str = ""
    return_type: str | None = None
    inner_return_type: str | None = None
    param_types: list[str] = field(default_factory=list)
    var_types: dict[str, str] = field(default_factory=dict)
    field_types: dict[str, str] = field(default_factory=dict)
    call_sites: list[CallSite] = field(default_factory=list)
    annotations: list[str] = field(default_factory=list)
    modifiers: set[str] = field(default_factory=set)


# file parsing outcome container
@dataclass(slots=True)
class FileParseResult:
    file_path: str
    module_fqn: str
    entities: list[RawEntity] = field(default_factory=list)
    imports: dict[str, str] = field(default_factory=dict)
    raw_import_specs: list[ImportSpec] = field(default_factory=list)
    # names exported via `export { a }` / `export default a` after their declaration
    exported_names: set[str] = field(default_factory=set)
    export_aliases: dict[str, str] = field(default_factory=dict)
    reexports: list[ReexportSpec] = field(default_factory=list)
    language: str = "unknown"
    language_family: str = ""
    namespace_fqn: str = ""
    wildcard_imports: list[str] = field(default_factory=list)
    static_imports: dict[str, str] = field(default_factory=dict)
    static_wildcards: list[str] = field(default_factory=list)
    type_aliases: dict[str, str] = field(default_factory=dict)
    link_pruned: bool = False
