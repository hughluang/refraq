from importlib import import_module

import pytest

migration = import_module("backend.alembic.versions.0132_channel_order")


def tied(parent=None):
    return {
        "nodes": [
            {"id": key, "parent": parent, "position": {"x": 2, "y": 1}}
            for key in ("a", "z")
        ],
        "edges": [
            {"source": {"node_id": "start"}, "target": {"node_id": key}}
            for key in ("a", "z")
        ],
    }


def test_stack_order_and_explicit_priorities():
    graph = tied()
    graph["nodes"].append({"id": "explicit", "execution_order": 7})
    conflicts = {}
    assert migration.priorities(graph, "channel", {}, conflicts) == {
        "explicit": 7,
        "z": 8,
        "a": 9,
    }
    assert conflicts == {}
    graph["nodes"][-1]["execution_order"] = migration.MAX_ORDER
    assert migration.priorities(graph, "channel", {}, conflicts) == {
        "explicit": 0,
        "z": 1,
        "a": 2,
    }


def test_ambiguous_container_requires_complete_permutation():
    graph = tied("start")
    conflicts = {}
    migration.priorities(graph, "channel", {}, conflicts)
    (token,) = conflicts
    for chosen in (["a"], ["a", "a"], ["a", "other"]):
        blocked = {}
        migration.priorities(graph, "channel", {token: chosen}, blocked)
        assert blocked
    resolved = {}
    assert migration.priorities(graph, "channel", {token: ["z", "a"]}, resolved) == {
        "z": 0,
        "a": 1,
    }
    assert not resolved


def test_disconnected_and_mixed_positions():
    graph = tied()
    graph["edges"] = []
    graph["nodes"].extend(
        [
            {"id": "first", "position": {"y": -1, "x": 0}},
            {"id": "second", "position": {"y": 1, "x": 1}},
        ]
    )
    assert migration.priorities(graph, "channel", {}, {}) == {
        "first": 0,
        "second": 1,
        "a": 2,
        "z": 3,
    }
    graph["nodes"].append({"id": "second", "execution_order": 7})
    with pytest.raises(ValueError, match="Duplicate node id"):
        migration.priorities(graph, "channel", {}, {})


@pytest.mark.parametrize(
    "position", [None, {"x": 0}, {"x": False, "y": 0}, {"x": 0, "y": None}]
)
def test_invalid_legacy_geometry_cannot_silently_set_priority(position):
    graph = tied()
    graph["nodes"][0]["position"] = position
    with pytest.raises(ValueError, match="Invalid position for a"):
        migration.priorities(graph, "channel", {}, {})


def test_order_file_requires_a_decision_map(tmp_path):
    assert migration.read_decisions(None) == {}
    path = tmp_path / "orders.json"
    path.write_text('["a", "z"]')
    with pytest.raises(ValueError, match="JSON object"):
        migration.read_decisions(path)
    path.write_text('{"group": ["a", "z"]}')
    assert migration.read_decisions(path) == {"group": ["a", "z"]}


@pytest.mark.integration
def test_postgres_converts_documents_atomically(tmp_path, monkeypatch):
    import json
    import os
    import sqlalchemy as sa

    url = os.environ.get("REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL")
    if not url:
        pytest.skip("Set REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL for PostgreSQL")
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TEMP TABLE channels(id text, draft_revision int, draft_graph jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TEMP TABLE channel_versions(channel_id text, number int, graph jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TEMP TABLE channel_runs(channel_id text, job_id text, graph jsonb)"
            )
        )
        conn.execute(sa.text("SET LOCAL search_path TO pg_temp"))
        draft = {
            **tied(),
            "layout": {"mode": "manual"},
            "notes": [{"position": {"x": 5, "y": 9}}],
        }
        for table in ["channels", "channel_versions"]:
            conn.execute(
                sa.text(f"INSERT INTO {table} VALUES ('c', 5, :doc)"),
                dict(doc=json.dumps(draft)),
            )
        blocked = tied("start")
        conn.execute(
            sa.text(
                "INSERT INTO channel_runs VALUES ('c','job',:doc), ('c','pending',null),('c','empty','null')"
            ),
            dict(doc=json.dumps(blocked)),
        )
        monkeypatch.delenv("CHANNEL_ORDER_FILE", raising=False)
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        with pytest.raises(RuntimeError, match="ambiguous"), conn.begin_nested():
            migration.upgrade()
        assert conn.scalar(sa.text("SELECT draft_graph FROM channels")) == draft
        conflicts = {}
        migration.priorities(blocked, "c", {}, conflicts)
        file = tmp_path / "orders.json"
        file.write_text(json.dumps({next(iter(conflicts)): ["a", "z"]}))
        monkeypatch.setenv("CHANNEL_ORDER_FILE", str(file))
        migration.scan(conn, migration.read_decisions(file))
        assert conn.scalar(sa.text("SELECT draft_graph FROM channels")) == draft
        migration.upgrade()
        migration.upgrade()
        result = conn.scalar(
            sa.text("SELECT draft_graph FROM channels WHERE draft_revision=5")
        )
        assert result == conn.scalar(
            sa.text("SELECT graph FROM channel_versions WHERE number=5")
        )
        assert result["notes"] == draft["notes"]
        assert "layout" not in result and all(
            "position" not in n for n in result["nodes"]
        )
        assert [n["execution_order"] for n in result["nodes"]] == [1, 0]
        snapshot = conn.scalar(
            sa.text("SELECT graph FROM channel_runs WHERE job_id='job'")
        )
        assert [n["execution_order"] for n in snapshot["nodes"]] == [0, 1]
        assert (
            conn.scalar(
                sa.text(
                    "SELECT count(*) FROM channel_runs WHERE graph IS NULL OR graph='null'::jsonb"
                )
            )
            == 2
        )
    engine.dispose()
