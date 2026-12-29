from collections.abc import Iterable
from google.protobuf.descriptor import FileDescriptor
from google.protobuf.internal.containers import (
    RepeatedCompositeFieldContainer,
    RepeatedScalarFieldContainer,
)
from google.protobuf.message import Message

DESCRIPTOR: FileDescriptor

UnspecifiedProtocolVersion: int
UnspecifiedTextEncoding: int
UTF8: int
UTF16: int
UnspecifiedPositionEncoding: int
UTF8CodeUnitOffsetFromLineStart: int
UTF16CodeUnitOffsetFromLineStart: int
UTF32CodeUnitOffsetFromLineStart: int
UnspecifiedSymbolRole: int
Definition: int
Import: int
WriteAccess: int
ReadAccess: int
Generated: int
Test: int
ForwardDefinition: int
UnspecifiedSyntaxKind: int
Comment: int
PunctuationDelimiter: int
PunctuationBracket: int
Keyword: int
IdentifierKeyword: int
IdentifierOperator: int
Identifier: int
IdentifierBuiltin: int
IdentifierNull: int
IdentifierConstant: int
IdentifierMutableGlobal: int
IdentifierParameter: int
IdentifierLocal: int
IdentifierShadowed: int
IdentifierNamespace: int
IdentifierModule: int
IdentifierFunction: int
IdentifierFunctionDefinition: int
IdentifierMacro: int
IdentifierMacroDefinition: int
IdentifierType: int
IdentifierBuiltinType: int
IdentifierAttribute: int
RegexEscape: int
RegexRepeated: int
RegexWildcard: int
RegexDelimiter: int
RegexJoin: int
StringLiteral: int
StringLiteralEscape: int
StringLiteralSpecial: int
StringLiteralKey: int
CharacterLiteral: int
NumericLiteral: int
BooleanLiteral: int
Tag: int
TagAttribute: int
TagDelimiter: int
UnspecifiedSeverity: int
Error: int
Warning: int
Information: int
Hint: int
UnspecifiedDiagnosticTag: int
Unnecessary: int
Deprecated: int
UnspecifiedLanguage: int
ABAP: int
Apex: int
APL: int
Ada: int
Agda: int
AsciiDoc: int
Assembly: int
Awk: int
Bat: int
BibTeX: int
C: int
COBOL: int
CPP: int
CSS: int
CSharp: int
Clojure: int
Coffeescript: int
CommonLisp: int
Coq: int
CUDA: int
Dart: int
Delphi: int
Diff: int
Dockerfile: int
Dyalog: int
Elixir: int
Erlang: int
FSharp: int
Fish: int
Flow: int
Fortran: int
Git_Commit: int
Git_Config: int
Git_Rebase: int
Go: int
GraphQL: int
Groovy: int
HTML: int
Hack: int
Handlebars: int
Haskell: int
Idris: int
Ini: int
J: int
JSON: int
Java: int
JavaScript: int
JavaScriptReact: int
Jsonnet: int
Julia: int
Justfile: int
Kotlin: int
LaTeX: int
Lean: int
Less: int
Lua: int
Luau: int
Makefile: int
Markdown: int
Matlab: int
Nickel: int
Nix: int
OCaml: int
Objective_C: int
Objective_CPP: int
Odin: int
Pascal: int
PHP: int
PLSQL: int
Perl: int
PowerShell: int
Prolog: int
Protobuf: int
Python: int
R: int
Racket: int
Raku: int
Razor: int
Repro: int
ReST: int
Ruby: int
Rust: int
SAS: int
SCSS: int
SML: int
SQL: int
Sass: int
Scala: int
Scheme: int
ShellScript: int
Skylark: int
Slang: int
Solidity: int
Svelte: int
Swift: int
Tcl: int
TOML: int
TeX: int
Thrift: int
TypeScript: int
TypeScriptReact: int
Verilog: int
VHDL: int
VisualBasic: int
Vue: int
Wolfram: int
XML: int
XSL: int
YAML: int
Zig: int


class _ScipMessage(Message):
    def ParseFromString(self, serialized: bytes | bytearray | memoryview) -> int: ...
    def SerializeToString(self, *, deterministic: bool = ...) -> bytes: ...


class ToolInfo(_ScipMessage):
    name: str
    version: str
    arguments: RepeatedScalarFieldContainer[str]
    def __init__(
        self,
        *,
        name: str = ...,
        version: str = ...,
        arguments: Iterable[str] = ...,
    ) -> None: ...


class Metadata(_ScipMessage):
    version: int
    tool_info: ToolInfo
    project_root: str
    text_document_encoding: int
    def __init__(
        self,
        *,
        version: int = ...,
        tool_info: ToolInfo | None = ...,
        project_root: str = ...,
        text_document_encoding: int = ...,
    ) -> None: ...


class Package(_ScipMessage):
    manager: str
    name: str
    version: str
    def __init__(
        self,
        *,
        manager: str = ...,
        name: str = ...,
        version: str = ...,
    ) -> None: ...


class Descriptor(_ScipMessage):
    class Suffix:
        UnspecifiedSuffix: int
        Namespace: int
        Package: int
        Type: int
        Term: int
        Method: int
        TypeParameter: int
        Parameter: int
        Meta: int
        Local: int
        Macro: int
    name: str
    disambiguator: str
    suffix: int
    def __init__(
        self,
        *,
        name: str = ...,
        disambiguator: str = ...,
        suffix: int = ...,
    ) -> None: ...


class Symbol(_ScipMessage):
    scheme: str
    package: Package
    descriptors: RepeatedCompositeFieldContainer[Descriptor]
    def __init__(
        self,
        *,
        scheme: str = ...,
        package: Package | None = ...,
        descriptors: Iterable[Descriptor] = ...,
    ) -> None: ...


class Relationship(_ScipMessage):
    symbol: str
    is_reference: bool
    is_implementation: bool
    is_type_definition: bool
    is_definition: bool
    def __init__(
        self,
        *,
        symbol: str = ...,
        is_reference: bool = ...,
        is_implementation: bool = ...,
        is_type_definition: bool = ...,
        is_definition: bool = ...,
    ) -> None: ...


class SingleLineRange(_ScipMessage):
    line: int
    start_character: int
    end_character: int
    def __init__(
        self,
        *,
        line: int = ...,
        start_character: int = ...,
        end_character: int = ...,
    ) -> None: ...


class MultiLineRange(_ScipMessage):
    start_line: int
    start_character: int
    end_line: int
    end_character: int
    def __init__(
        self,
        *,
        start_line: int = ...,
        start_character: int = ...,
        end_line: int = ...,
        end_character: int = ...,
    ) -> None: ...


class Diagnostic(_ScipMessage):
    severity: int
    code: str
    message: str
    source: str
    tags: RepeatedScalarFieldContainer[int]
    def __init__(
        self,
        *,
        severity: int = ...,
        code: str = ...,
        message: str = ...,
        source: str = ...,
        tags: Iterable[int] = ...,
    ) -> None: ...


class Occurrence(_ScipMessage):
    range: RepeatedScalarFieldContainer[int]
    single_line_range: SingleLineRange
    multi_line_range: MultiLineRange
    symbol: str
    symbol_roles: int
    override_documentation: RepeatedScalarFieldContainer[str]
    syntax_kind: int
    diagnostics: RepeatedCompositeFieldContainer[Diagnostic]
    enclosing_range: RepeatedScalarFieldContainer[int]
    single_line_enclosing_range: SingleLineRange
    multi_line_enclosing_range: MultiLineRange
    def __init__(
        self,
        *,
        range: Iterable[int] = ...,
        single_line_range: SingleLineRange | None = ...,
        multi_line_range: MultiLineRange | None = ...,
        symbol: str = ...,
        symbol_roles: int = ...,
        override_documentation: Iterable[str] = ...,
        syntax_kind: int = ...,
        diagnostics: Iterable[Diagnostic] = ...,
        enclosing_range: Iterable[int] = ...,
        single_line_enclosing_range: SingleLineRange | None = ...,
        multi_line_enclosing_range: MultiLineRange | None = ...,
    ) -> None: ...


class Signature(_ScipMessage):
    language: str
    text: str
    occurrences: RepeatedCompositeFieldContainer[Occurrence]
    def __init__(
        self,
        *,
        language: str = ...,
        text: str = ...,
        occurrences: Iterable[Occurrence] = ...,
    ) -> None: ...


class SymbolInformation(_ScipMessage):
    class Kind:
        UnspecifiedKind: int
        AbstractMethod: int
        Accessor: int
        Array: int
        Assertion: int
        AssociatedType: int
        Attribute: int
        Axiom: int
        Boolean: int
        Class: int
        Concept: int
        Constant: int
        Constructor: int
        Contract: int
        DataFamily: int
        Delegate: int
        Enum: int
        EnumMember: int
        Error: int
        Event: int
        Extension: int
        Fact: int
        Field: int
        File: int
        Function: int
        Getter: int
        Grammar: int
        Instance: int
        Interface: int
        Key: int
        Lang: int
        Lemma: int
        Library: int
        Macro: int
        Method: int
        MethodAlias: int
        MethodReceiver: int
        MethodSpecification: int
        Message: int
        Mixin: int
        Modifier: int
        Module: int
        Namespace: int
        Null: int
        Number: int
        Object: int
        Operator: int
        Package: int
        PackageObject: int
        Parameter: int
        ParameterLabel: int
        Pattern: int
        Predicate: int
        Property: int
        Protocol: int
        ProtocolMethod: int
        PureVirtualMethod: int
        Quasiquoter: int
        SelfParameter: int
        Setter: int
        Signature: int
        SingletonClass: int
        SingletonMethod: int
        StaticDataMember: int
        StaticEvent: int
        StaticField: int
        StaticMethod: int
        StaticProperty: int
        StaticVariable: int
        String: int
        Struct: int
        Subscript: int
        Tactic: int
        Theorem: int
        ThisParameter: int
        Trait: int
        TraitMethod: int
        Type: int
        TypeAlias: int
        TypeClass: int
        TypeClassMethod: int
        TypeFamily: int
        TypeParameter: int
        Union: int
        Value: int
        Variable: int
    symbol: str
    documentation: RepeatedScalarFieldContainer[str]
    relationships: RepeatedCompositeFieldContainer[Relationship]
    kind: int
    display_name: str
    signature_documentation: Signature
    enclosing_symbol: str
    def __init__(
        self,
        *,
        symbol: str = ...,
        documentation: Iterable[str] = ...,
        relationships: Iterable[Relationship] = ...,
        kind: int = ...,
        display_name: str = ...,
        signature_documentation: Signature | None = ...,
        enclosing_symbol: str = ...,
    ) -> None: ...


class Document(_ScipMessage):
    language: str
    relative_path: str
    occurrences: RepeatedCompositeFieldContainer[Occurrence]
    symbols: RepeatedCompositeFieldContainer[SymbolInformation]
    text: str
    position_encoding: int
    def __init__(
        self,
        *,
        language: str = ...,
        relative_path: str = ...,
        occurrences: Iterable[Occurrence] = ...,
        symbols: Iterable[SymbolInformation] = ...,
        text: str = ...,
        position_encoding: int = ...,
    ) -> None: ...


class Index(_ScipMessage):
    metadata: Metadata
    documents: RepeatedCompositeFieldContainer[Document]
    external_symbols: RepeatedCompositeFieldContainer[SymbolInformation]
    def __init__(
        self,
        *,
        metadata: Metadata | None = ...,
        documents: Iterable[Document] = ...,
        external_symbols: Iterable[SymbolInformation] = ...,
    ) -> None: ...
