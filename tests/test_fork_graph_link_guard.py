"""Fork-only: mnemosyne_graph_link refuses endpoints that are not live memories.

See the comment in mcp_tools._handle_graph_link and FORK.md.
"""

from mnemosyne.mcp_tools import _create_instance, handle_tool_call


def _store(content):
    r = handle_tool_call("mnemosyne_remember", {"content": content, "source": "test"})
    assert r["status"] == "stored"
    return r["memory_id"]


def _edge_count(source, target):
    mem = _create_instance(bank="default")
    return mem.beam.conn.execute(
        "SELECT COUNT(*) FROM graph_edges WHERE source = ? AND target = ?",
        (source, target),
    ).fetchone()[0]


def test_link_between_live_memories_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    a = _store("graph guard: first memory")
    b = _store("graph guard: second memory")
    r = handle_tool_call("mnemosyne_graph_link", {"source_id": a, "target_id": b, "relationship": "extends"})
    assert r["status"] == "linked"
    assert _edge_count(a, b) == 1


def test_placeholder_target_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    a = _store("graph guard: real source")
    r = handle_tool_call("mnemosyne_graph_link", {"source_id": a, "target_id": "PLACEHOLDER", "relationship": "extends"})
    assert "error" in r
    assert r["missing_ids"] == ["PLACEHOLDER"]
    assert _edge_count(a, "PLACEHOLDER") == 0


def test_opt_out_restores_upstream_behaviour(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MNEMOSYNE_GRAPH_LINK_ALLOW_UNKNOWN", "1")
    a = _store("graph guard: opt-out source")
    r = handle_tool_call("mnemosyne_graph_link", {"source_id": a, "target_id": "entity:anything", "relationship": "mentions"})
    assert r["status"] == "linked"
    assert _edge_count(a, "entity:anything") == 1
