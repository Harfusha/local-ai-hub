"""Check real synthetic catalog responses against the desktop Rust validators.

Requires rustc and an existing desktop debug build cache. Never starts Cargo.
"""
import argparse
import json
import pathlib
import sqlite3
import subprocess
import tempfile
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import registered_operation_inventory as operations
from local_ai_hub import registered_plan_catalog as plans
from tests.test_registered_operation_inventory import _app, _fixture, _snapshot


_CATALOG_LIBRARY_PACKAGES = ("itoa", "memchr", "ryu", "serde", "serde_core", "serde_json", "zmij")


def _cached_catalog_libraries(build_cache: pathlib.Path, *, canonical_project_cache: bool) -> dict[str, list[pathlib.Path]]:
    libraries: dict[str, list[pathlib.Path]] = {}
    # Cargo 1.100 stores a build unit in build/<package-name>/<unit-hash>/out.
    # The canonical Hub lock's serde-family packages have matching package
    # and library names. Avoid walking every unrelated desktop dependency.
    # Explicit alternate cache roots retain the original generic discovery.
    searches = (
        ((package, "*/out/lib*.rlib") for package in build_cache.glob("*")
         if package.name.casefold() in _CATALOG_LIBRARY_PACKAGES)
        if canonical_project_cache else ((build_cache, "*/*/out/lib*.rlib"),)
    )
    for directory, pattern in searches:
        for path in directory.glob(pattern):
            name = path.name.split("-")[0][3:]
            if name in _CATALOG_LIBRARY_PACKAGES:
                libraries.setdefault(name, []).append(path.resolve())
    return libraries


def main() -> None:
    root = pathlib.Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-cache", type=pathlib.Path)
    args = parser.parse_args()
    canonical_project_cache = args.build_cache is None
    build_cache = root / "desktop/target/debug/build" if canonical_project_cache else args.build_cache
    libraries = _cached_catalog_libraries(build_cache, canonical_project_cache=canonical_project_cache)
    if not libraries.get("serde_json"):
        parser.error("Cached serde_json not found; supply the matching debug build cache")
    with tempfile.TemporaryDirectory() as temporary:
        temp = pathlib.Path(temporary)
        project = temp / "project"
        project.mkdir()
        registry = temp / "registry.sqlite"
        with closing(sqlite3.connect(registry)) as con:
            con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
            con.execute("INSERT INTO projects VALUES (?,?)", (str(project), 1.0))
            con.commit()
        pre = SimpleNamespace(_read_connection=lambda **kwargs: sqlite3.connect(registry))
        with patch.object(plans, "RepoPlanWorkspace", side_effect=RuntimeError("fixture unavailable")):
            status, catalog = plans.build_plan_catalog({}, pre)
        assert status == 200 and catalog["projects"][0]["has_more_plans"] is None
        directory = project / ".local-ai-hub" / "plans"
        directory.mkdir(parents=True)
        for index in range(3):
            name = f"plan_{index}"
            (directory / f"{name}.plan.json").write_text(json.dumps({
                "schema_version": 1, "id": name, "title": name,
                "lifecycle": "active", "tasks": {},
            }), encoding="utf-8")
        status, first = plans.build_plan_catalog({}, pre, page_size=2)
        assert status == 200 and first["next_plan_offset"] == 2 and first["next_root_offset"] == 0
        status, second = plans.build_plan_catalog(
            {}, pre, page_size=2, root_offset=first["next_root_offset"],
            registry_revision=first["registry_revision"], plan_offset=first["next_plan_offset"],
            plan_revision=first["next_plan_revision"])
        assert status == 200 and second["next_plan_offset"] is None
        assert len({plan["id"] for page in (first, second) for plan in page["projects"][0]["plans"]}) == 3
        (directory / "new.plan.json").write_text("{}", encoding="utf-8")
        status, changed = plans.build_plan_catalog(
            {}, pre, page_size=2, root_offset=first["next_root_offset"],
            registry_revision=first["registry_revision"], plan_offset=first["next_plan_offset"],
            plan_revision=first["next_plan_revision"])
        assert status == 409 and changed["error_code"] == "catalog_changed"
        snapshot = _snapshot(roots=[str(project)], total=1)
        snapshot.revision = "a" * 64

        @contextmanager
        def connect(kind, **kwargs):
            con = _fixture(kind)
            try:
                if kind == "async_jobs":
                    for job, raw in con.execute("SELECT job_id,payload_json FROM async_jobs").fetchall():
                        try:
                            data = json.loads(raw)
                        except ValueError:
                            continue
                        if data.get("root") == "/fixture/a":
                            data["root"] = str(project)
                            con.execute("UPDATE async_jobs SET payload_json=? WHERE job_id=?", (json.dumps(data), job))
                else:
                    table = "work_orders" if kind == "work_orders" else "agent_swarms"
                    con.execute(f"UPDATE {table} SET root=? WHERE root=?", (str(project), "/fixture/a"))
                if kind == "work_orders":
                    row = con.execute("SELECT * FROM work_orders WHERE work_id='work-a'").fetchone()
                    for index in range(50):
                        values = list(row)
                        values[0] = f"work-extra-{index:03}"
                        con.execute("INSERT INTO work_orders VALUES (" + ",".join("?" for _ in values) + ")", values)
                con.commit()
                yield con
            finally:
                con.close()

        with (patch.object(operations, "registered_project_roots", return_value=snapshot),
              patch.object(operations, "authorized_repository_root", side_effect=lambda config, path: path),
              patch.object(operations, "_read_store_connection", connect)):
            pages = [operations.read_registered_operation_inventory(
                _app(), {"kind": [kind], "limit": ["50"], "offset": [str(offset)]})
                for kind, offset in (("async_jobs", 0), ("work_orders", 0), ("work_orders", 50), ("swarms", 0))]
        assert pages[1]["next_offset"] == 50 and pages[2]["next_offset"] is None
        (temp / "pages.json").write_text(json.dumps([catalog, first, second, *pages]), encoding="utf-8")
        scope = (root / "desktop/src/global_scope.rs").read_text(encoding="utf-8")
        ops = (root / "desktop/src/global_operations.rs").read_text(encoding="utf-8")
        source = ("use serde_json::Value; use std::collections::BTreeSet; const LIMIT:i64=50;\n"
                  + scope[scope.index("fn identity("):scope.index("fn lifecycle_label(")]
                  + ops[ops.index("fn id_field("):ops.index("fn tr(")] + """
#[test]
fn backend_wire_pages() {
    let revision = "a".repeat(64);
    assert!(valid_catalog_cursor(0, 0, None, None));
    assert!(valid_catalog_cursor(0, 2, Some(&revision), Some(&revision)));
    assert!(valid_catalog_cursor(4, 0, Some(&revision), None));
    assert!(!valid_catalog_cursor(0, 2, None, Some(&revision)));
    assert!(!valid_catalog_cursor(0, 2, Some(&revision), None));
    assert!(!valid_catalog_cursor(4097, 0, Some(&revision), None));
    assert!(!valid_catalog_cursor(0, -1, Some(&revision), None));
    let pages: Value = serde_json::from_str(include_str!("pages.json")).unwrap();
    for page in pages.as_array().unwrap().iter().take(3) {
        assert!(plan_catalog_projects(page, 0).is_some());
    }
    for page in pages.as_array().unwrap().iter().skip(3) {
        let kind = page["kind"].as_str().unwrap();
        let offset = page["offset"].as_i64().unwrap();
        assert!(valid_page(page, kind, offset).is_some());
        assert!(valid_page(page, kind, offset + 1).is_none());
    }
}
""")
        (temp / "harness.rs").write_text(source, encoding="utf-8")
        serde = max(libraries["serde_json"], key=lambda path: path.stat().st_mtime_ns)
        command = ["rustc", "--edition=2021", "--test", str(temp / "harness.rs"),
                   "-o", str(temp / "harness.exe"), "--extern", "serde_json=" + str(serde)]
        for directory in sorted({str(path.parent) for paths in libraries.values() for path in paths}):
            command.extend(["-L", "dependency=" + directory])
        subprocess.run(command, check=True)
        subprocess.run([str(temp / "harness.exe")], check=True)


if __name__ == "__main__":
    main()
