"""Signal extraction and cross-file resolution regressions.

Signals with the same name in different classes must not be wired together just
because their bare names match.
"""
from pathlib import Path

from graphify_gdscript.extractors.gdscript import extract_gdscript
from graphify_gdscript.graph_builder import GodotGraphBuilder
from graphify_gdscript.graph_queries import trace_signal

DEMO = Path(__file__).resolve().parent.parent / "examples" / "demo_godot_project"
REAL_SIGNAL = "signal"


def _emitted_signal_labels(graph, emitter_label):
    emitters = [
        nid for nid, data in graph.nodes(data=True)
        if data.get("kind") in ("function", "static_func") and data.get("label") == emitter_label
    ]
    assert len(emitters) == 1, f"expected one function labelled {emitter_label}, got {emitters}"
    labels = []
    for _, target, data in graph.out_edges(emitters[0], data=True):
        if data.get("relation") == "emits" and graph.nodes[target].get("kind") == REAL_SIGNAL:
            labels.append(graph.nodes[target].get("label"))
    return sorted(labels)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_extractor_records_receivers_and_last_emit_segment(tmp_path):
    script = tmp_path / "demo.gd"
    script.write_text(
        "\n".join([
            "class_name Demo",
            "extends Node",
            "signal own",
            "signal nested",
            "func run(other):",
            "    own.emit()",
            "    EventBus.own.emit()",
            "    self.nested.emit()",
            "    other.node.nested.emit()",
            "    button.pressed.connect(_on_pressed)",
            "    EventBus.own.connect(_on_bus)",
            "func _on_pressed(): pass",
            "func _on_bus(): pass",
        ]),
        encoding="utf-8",
    )
    result = extract_gdscript(script)
    nodes = {n["id"]: n for n in result["nodes"]}

    emits = []
    for edge in result["edges"]:
        if edge["relation"] == "emits":
            emits.append((edge["target"], edge.get("receiver", "")))
            # The emitted signal is the segment immediately before .emit(), never
            # a middle segment of a member chain such as other.node.nested.
            assert nodes[edge["target"]]["label"] in ("Signal:own", "Signal:nested")
    assert sorted(emits) == sorted([
        ("signal_own", ""),
        ("signal_own", "EventBus"),
        ("signal_nested", "self"),
        ("signal_nested", "other.node"),
    ])

    connects = {
        (nodes[edge["source"]]["label"], edge["receiver"])
        for edge in result["edges"]
        if edge["relation"] == "connects_to"
    }
    assert connects == {("Signal:pressed", "button"), ("Signal:own", "EventBus")}

    demo_signal = next(n for n in result["nodes"] if n.get("label") == "Demo.own")
    assert demo_signal["kind"] == "signal"
    assert demo_signal["owner_class"] == "Demo"


def test_same_named_signals_are_not_cross_wired(tmp_path):
    _write(tmp_path / "project.godot", "\n".join([
        "config_version=5",
        "[application]",
        'config/name="Signals"',
        "[autoload]",
        'Bus="*res://scripts/bus.gd"',
    ]))
    _write(tmp_path / "scripts" / "a.gd", "\n".join([
        "class_name A",
        "extends Node",
        "signal closed",
        "func close() -> void:",
        "    closed.emit()",
    ]))
    _write(tmp_path / "scripts" / "b.gd", "\n".join([
        "class_name B",
        "extends Node",
        "signal closed",
        "func close() -> void:",
        "    closed.emit()",
    ]))
    _write(tmp_path / "scripts" / "bus.gd", "\n".join([
        "extends Node",
        "signal closed",
        "func close() -> void:",
        "    closed.emit()",
    ]))
    _write(tmp_path / "scripts" / "consumer.gd", "\n".join([
        "extends Node",
        "func trigger() -> void:",
        "    Bus.closed.emit()",
        "func _ready() -> void:",
        "    Bus.closed.connect(_on_bus_closed)",
        "func _on_bus_closed() -> void:",
        "    pass",
    ]))

    graph = GodotGraphBuilder(tmp_path).build()

    assert _emitted_signal_labels(graph, "A.close") == ["A.closed"]
    assert _emitted_signal_labels(graph, "B.close") == ["B.closed"]
    assert _emitted_signal_labels(graph, "bus.close") == ["bus.closed"]
    # Autoload receiver EventBus-like name resolves through the registered script.
    assert _emitted_signal_labels(graph, "consumer.trigger") == ["bus.closed"]

    trace = trace_signal(graph, "closed", tmp_path)
    assert "`A.close` --[emits]--> `B.closed`" not in trace
    assert "`B.close` --[emits]--> `A.closed`" not in trace
    assert "`A.close` --[emits]--> `bus.closed`" not in trace
    assert "`consumer.trigger` --[emits]--> `bus.closed`" in trace


def test_demo_signals_resolve_to_their_real_declarations():
    graph = GodotGraphBuilder(DEMO).build()
    assert _emitted_signal_labels(graph, "Player.take_damage") == [
        "EventBus.player_damaged",
        "Player.health_changed",
    ]
    assert _emitted_signal_labels(graph, "Player.die") == ["EventBus.player_died"]
    assert _emitted_signal_labels(graph, "GameManager.add_score") == ["EventBus.score_increased"]
