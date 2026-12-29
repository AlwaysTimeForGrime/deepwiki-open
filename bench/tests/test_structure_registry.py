"""Registry detection used to derive dispatch edges.

The graph links a factory to the classes it can return by recognising the
self-registration idiom, not by name: ``__init_subclass__`` stores the subclass
in a class-level mapping under one of its attributes, and a sibling method reads
that same mapping. These cover the detection, including the trap that the mapping
write is also a subscript and must not be mistaken for the factory.
"""

from __future__ import annotations

import ast

from cerberus_bench.reflex.helpers.structure import class_literal, subclass_registry

REGISTRY = '''
from abc import ABC


class Streamer(ABC):
    _registry = {}
    provider: str

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if name := getattr(cls, "provider", None):
            Streamer._registry[name] = cls

    @classmethod
    def create(cls, provider):
        registered = Streamer._registry.get(provider, None)
        return registered


class Alpha(Streamer):
    provider = "alpha"


class Beta(Streamer):
    provider = "beta"
'''


def _classes(source: str) -> dict[str, ast.ClassDef]:
    return {
        node.name: node
        for node in ast.parse(source).body
        if isinstance(node, ast.ClassDef)
    }


def test_factory_is_the_method_that_reads_the_registry() -> None:
    found = subclass_registry(_classes(REGISTRY)["Streamer"])

    assert found is not None
    factory, line, attribute, registry = found
    assert factory == "create"
    assert line > 1
    assert attribute == "provider"
    assert registry == "_registry"


def test_class_without_registration_is_not_a_dispatch_base() -> None:
    classes = _classes(REGISTRY)

    assert subclass_registry(classes["Alpha"]) is None


def test_class_literal_reads_only_string_attributes() -> None:
    classes = _classes(REGISTRY)

    assert class_literal(classes["Alpha"], "provider") == "alpha"
    assert class_literal(classes["Alpha"], "missing") is None


def test_registry_name_is_not_assumed() -> None:
    source = '''
class Plugin:
    _providers = {}

    def __init_subclass__(subcls, **kwargs):
        super().__init_subclass__(**kwargs)
        if kind := getattr(subcls, "kind", None):
            Plugin._providers[kind] = subcls

    @classmethod
    def create(cls, kind):
        return Plugin._providers[kind]
'''
    found = subclass_registry(_classes(source)["Plugin"])

    assert found is not None
    factory, _, attribute, registry = found
    assert factory == "create"
    assert attribute == "kind"
    assert registry == "_providers"


def test_registry_read_on_another_object_is_not_the_factory() -> None:
    source = '''
class Helper:
    _registry = {}


class Base:
    _registry = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if name := getattr(cls, "provider", None):
            Base._registry[name] = cls

    @classmethod
    def create(cls, provider):
        return Helper._registry.get(provider)
'''
    found = subclass_registry(_classes(source)["Base"])

    assert found is None


def test_registry_read_through_cls_is_the_factory() -> None:
    source = '''
class Base:
    _registry = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if name := getattr(cls, "provider", None):
            cls._registry[name] = cls

    @classmethod
    def create(cls, provider):
        return cls._registry[provider]
'''
    found = subclass_registry(_classes(source)["Base"])

    assert found is not None
    factory, _, _, registry = found
    assert factory == "create"
    assert registry == "_registry"


def test_unconditional_registration_has_no_attribute_guard() -> None:
    source = '''
class Base:
    _registry = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        Base._registry[cls.__name__] = cls

    def build(self, name):
        return Base._registry[name]
'''
    found = subclass_registry(_classes(source)["Base"])

    assert found is not None
    factory, _, attribute, registry = found
    assert factory == "build"
    assert attribute == ""
    assert registry == "_registry"
