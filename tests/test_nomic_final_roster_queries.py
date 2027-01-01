import hashlib
import re
from contextlib import closing

from local_ai_hub.nomic_shadow_finalizer import build_final_nomic_candidate_index_set
from tests.test_nomic_shadow_finalizer import _CandidateStore, _SourceStore, _owner_identity


def _build_with_trace(tmp_path, monkeypatch, workspace_count):
    entries = []
    stores = {}
    statements = []
    for i in range(workspace_count):
        workspace = f"workspace-{i}"
        root = tmp_path / f"repo-{i}"
        root.mkdir()
        source = _SourceStore(tmp_path / f"source-{i}.sqlite3", None, workspace)
        stores[workspace] = source
        with closing(source._connect()) as con:
            for j in range(3):
                path = f"src/file-{j}.py"
                digest = hashlib.sha1(f"{workspace}/{path}".encode(), usedforsecurity=False).hexdigest()
                con.execute("INSERT INTO files VALUES(?,?,?,?,?)", (workspace, path, digest, "python", 1))
                con.execute("INSERT INTO chunks VALUES(?,?,?)", (workspace, path, 0))
                con.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)", (workspace, path, digest, "python", "legacy"))
                con.execute("INSERT INTO project_file_owners VALUES(?,?,?)", (workspace, str(root), path))
            con.commit()
        entries.append({"workspace": workspace, "root": str(root), "source_store": source,
                        "source_snapshots": []})

    connect = _CandidateStore._connect

    def traced_connect(self):
        con = connect(self)
        con.set_trace_callback(lambda sql: statements.append(" ".join(sql.lower().split())))
        return con

    monkeypatch.setattr(_CandidateStore, "_connect", traced_connect)

    def factory(config, *, services):
        return _CandidateStore(config, services, stores)

    result = build_final_nomic_candidate_index_set(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        workspace_entries=entries, owner_identity=_owner_identity(),
        services=object(), store_factory=factory,
    )
    assert result["success"], result
    assert result["activation_allowed"] is False
    return statements


def test_final_roster_map_reads_do_not_scale_with_workspaces(tmp_path, monkeypatch):
    map_reads = []
    for count in (1, 3):
        case = tmp_path / str(count)
        case.mkdir()
        with monkeypatch.context() as scoped:
            statements = _build_with_trace(case, scoped, count)
        reads = [sql for sql in statements
                 if sql.startswith("select ") and re.search(r"\bfrom nomic_shadow_final_source_map\b", sql)]
        assert 1 <= len(reads) <= 2, reads
        per_file_counts = [sql for sql in statements if re.match(
            r"select count\(\*\) from chunks where workspace\s*=.*\band path\s*=", sql)]
        assert not per_file_counts, per_file_counts
        # The same private stage snapshot must cover validation through the
        # roster digest write, even with multiple retained source stores.
        assert statements.count("begin") == statements.count("commit") == 1
        write, = [i for i, sql in enumerate(statements)
                  if sql.startswith("insert or replace into rag_meta") and "nomic_shadow_final_source_roster_sha256" in sql]
        assert statements.index("begin") < statements.index(reads[0]) < write < statements.index("commit")
        map_reads.append(len(reads))
    assert map_reads[0] == map_reads[1], map_reads
