"""Graph operation validation and Cypher-compatible property semantics."""

from typing import Any, cast

import pytest

from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import NodeKey

FIRST = ("File", "first.py")
SECOND = ("File", "second.py")
LABELS = frozenset({"File"})


@pytest.mark.parametrize(
    "value",
    [None, {}, [None], [[1]], [True, 1], [1, 1.0],
     float("nan"), float("inf"), [float("-inf")], 2**63],
)
def test_invalid_property_values_are_rejected(value: Any) -> None:
    with pytest.raises(ValueError, match="property value"):
        SetProp(FIRST, "value", value)
    with pytest.raises(ValueError, match="property value"):
        UpsertNode(FIRST, LABELS, {"value": value})
    with pytest.raises(ValueError, match="property value"):
        UpsertEdge(("edge",), "LINKS", FIRST, SECOND, {"value": value})
    with pytest.raises(ValueError, match="property value"):
        DeleteEdges("LINKS", {"value": value})


@pytest.mark.parametrize("value", [True, 1, 1.5, "é", "", [], [False], [2], [2.5], ["é"]])
def test_valid_property_values_survive_replay(value: Any) -> None:
    view = GraphView.empty().apply(
        UpsertNode(FIRST, LABELS, {}),
        SetProp(FIRST, "value", value),
    )
    actual = view.nodes()[FIRST].props["value"]
    assert type(actual) is type(value)
    assert actual == value
    assert "value" not in view.apply(RemoveProp(FIRST, "value")).nodes()[FIRST].props


def test_operation_property_containers_cannot_change_after_validation() -> None:
    values = [1]
    props = {"values": values}
    set_prop = SetProp(FIRST, "values", values)
    upsert = UpsertNode(FIRST, LABELS, props)
    values.append(2)
    props["extra"] = []
    cast(Any, set_prop.value).append(None)
    cast(Any, upsert.props["values"]).append(None)
    assert set_prop.value == [1]
    assert dict(upsert.props) == {"values": [1]}


def test_validate_labels_relationship_types_and_property_names() -> None:
    with pytest.raises(ValueError, match="identifier"):
        UpsertNode(FIRST, frozenset({"File`"}), {})
    with pytest.raises(ValueError, match="identifier"):
        DeleteEdges("REL-TYPE")
    with pytest.raises(ValueError, match="identifier"):
        RemoveProp(FIRST, "not a property identifier")


@pytest.mark.parametrize("key", [(), ("File", ""), ("File", None), ("File", False), ("File", 0.0)])
def test_node_keys_reject_missing_and_ambiguous_components(key: NodeKey) -> None:
    with pytest.raises(ValueError, match="key"):
        DeleteNode(key)


def test_edge_keys_require_identity_and_keep_explicit_unknown_call_column() -> None:
    for invalid in ((), ("link", None), ("link", True)):
        with pytest.raises(ValueError, match="key"):
            UpsertEdge(invalid, "LINKS", FIRST, SECOND, {})
    key = ("CALLS_EXTERNAL", FIRST, SECOND, 4, None, "lsp")
    assert UpsertEdge(key, "CALLS_EXTERNAL", FIRST, SECOND, {}).key == key


@pytest.mark.parametrize(("boolean", "integer"), [(True, 1), ([True], [1])])
def test_delete_edges_distinguishes_boolean_and_integer_properties(
    boolean: Any, integer: Any
) -> None:
    view = GraphView.empty().apply(
        UpsertNode(FIRST, LABELS, {}),
        UpsertNode(SECOND, LABELS, {}),
        UpsertEdge(("boolean",), "LINKS", FIRST, SECOND, {"value": boolean}),
        UpsertEdge(("integer",), "LINKS", FIRST, SECOND, {"value": integer}),
    )
    assert set(view.edges()) == {("boolean",), ("integer",)}
    assert set(view.apply(DeleteEdges("LINKS", {"value": boolean})).edges()) == {("integer",)}
