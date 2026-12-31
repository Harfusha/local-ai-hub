"""Verify built wheel/sdist contents against source and the desktop cutover.

This offline gate reads archives without installing or extracting them. It catches
stale build-directory modules, omitted runtime assets and incomplete desktop or
provider source bundles before an installed-wheel smoke or release publication.
"""

from __future__ import annotations

import argparse
import ast
import configparser
import json
from collections import Counter
from collections.abc import Callable, Iterable
from importlib.util import resolve_name
from pathlib import Path
import re
import sys
import tarfile
import tomllib
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.check_desktop_cutover import FORBIDDEN_FILES


def required_contents(root: Path) -> tuple[dict[str, bytes], dict[str, bytes]]:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    distribution = project["project"]["name"].replace("-", "_")
    version = project["project"]["version"]
    package = root / "src" / "local_ai_hub"
    runtime = set(package.rglob("*.py"))
    runtime.update(package.glob("grammars/*.gbnf"))
    runtime.update(package.glob("data/*.json"))
    runtime.update((package / "defaults.toml", package / "automation_browser.js",
                    package / "repo_plan" / "repo-plan.v1.schema.json"))
    wheel = {path.relative_to(root / "src").as_posix(): path.read_bytes() for path in runtime}
    source = {path.relative_to(root).as_posix(): path.read_bytes() for path in runtime}
    for destination, paths in project["tool"]["setuptools"].get("data-files", {}).items():
        for name in paths:
            path = root / name
            wheel[f"{distribution}-{version}.data/data/{destination}/{path.name}"] = path.read_bytes()
            source[name] = path.read_bytes()
    for directory, suffixes in (
        ("desktop", {".rs", ".toml", ".lock", ".ttf", ".txt"}),
        ("plugins", {".py", ".json", ".md", ".mdc", ".yaml", ".yml", ".js", ".cjs"}),
    ):
        for path in (root / directory).rglob("*"):
            if path.is_file() and path.suffix in suffixes and "target" not in path.relative_to(root).parts:
                source[path.relative_to(root).as_posix()] = path.read_bytes()
    for name in ("pyproject.toml", "MANIFEST.in", "requirements-core.txt", "LICENSE",
                 "tools/hubctl.py", "tools/recover_config.py", "tools/setup.py",
                 "tools/update_install.py", "tools/release-runtime-constraints.txt",
                 "tools/opencode_local.py", "tools/opencode_pipe_client.cjs", "tools/opencode_policy.py",
                 "tools/opencode_goal/package.json", "tools/opencode_goal/index.js",
                 "tools/opencode_goal/core.js", "tools/opencode_goal/transport.js",
                 "tools/opencode_goal/rpc.js", "tools/opencode_goal/tui.js"):
        source[name] = (root / name).read_bytes()
    return wheel, source


def _compare_contents(
    names: Iterable[str], read: Callable[[str], bytes], required: dict[str, bytes], label: str,
) -> list[str]:
    counts = Counter(iter(names))
    errors: list[str] = []
    for name, count in counts.items():
        canonical = "src/" + name if name.startswith("local_ai_hub/") else name
        if canonical in FORBIDDEN_FILES or canonical.startswith("src/local_ai_hub/ui_static/"):
            errors.append(f"{label}: retired frontend payload: {name}")
        if (name.startswith("local_ai_hub/") and not name.endswith("/")
                or name.startswith("src/local_ai_hub/") and name.endswith(".py")) and name not in required:
            errors.append(f"{label}: unexpected runtime file: {name}")
        if count != 1:
            errors.append(f"{label}: duplicate archive member: {name}")
    for name in required.keys() - counts.keys():
        errors.append(f"{label}: missing build input or runtime asset: {name}")
    # Read in archive order: seeking backwards in a compressed tar archive would
    # repeatedly decompress its prefix for every source file.
    personal_path = re.compile(rb"[\\/]Users[\\/]+" + b"Adam" + rb"\b", re.I)
    for name in counts:
        if name.endswith("/"):
            continue
        payload = read(name)
        if b"users" in payload.lower() and personal_path.search(payload):
            errors.append(f"{label}: personal profile path in {name}")
        if name in required and payload != required[name]:
            errors.append(f"{label}: archived bytes differ from source: {name}")
    return errors


def _check_console_scripts(names: Iterable[str], read: Callable[[str], bytes],
                           expected: dict[str, str], label: str) -> list[str]:
    entries = [name for name in names if name.endswith(".dist-info/entry_points.txt")]
    if not entries and not expected:
        return []
    if len(entries) != 1:
        return [f"{label}: expected one entry_points.txt, found {len(entries)}"]
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read_string(read(entries[0]).decode("utf-8"))
        actual = dict(parser["console_scripts"]) if parser.has_section("console_scripts") else {}
    except (UnicodeError, configparser.Error) as exc:
        return [f"{label}: invalid entry points: {exc}"]
    if actual != expected:
        return [f"{label}: console scripts differ from pyproject.toml: expected {expected}, found {actual}"]
    return []


def _later_binding(statement: ast.stmt, name: str) -> bool:
    """Detect possible module-scope rebinding without entering function bodies."""
    class BindingVisitor(ast.NodeVisitor):
        found = False

        def visit_Name(self, node: ast.Name) -> None:
            if node.id == name and isinstance(node.ctx, (ast.Store, ast.Del)):
                self.found = True

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node.name == name:
                self.found = True

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            if node.name == name:
                self.found = True

        def visit_Import(self, node: ast.Import) -> None:
            if any((alias.asname or alias.name.split(".")[0]) == name for alias in node.names):
                self.found = True

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            if any(alias.name == "*" or (alias.asname or alias.name) == name for alias in node.names):
                self.found = True

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            if node.name == name:
                self.found = True
            self.generic_visit(node)

        def visit_MatchAs(self, node: ast.MatchAs) -> None:
            if node.name == name:
                self.found = True
            self.generic_visit(node)

        def visit_MatchStar(self, node: ast.MatchStar) -> None:
            if node.name == name:
                self.found = True

        def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
            if node.rest == name:
                self.found = True
            self.generic_visit(node)

        def visit_Lambda(self, node: ast.Lambda) -> None:
            pass

    visitor = BindingVisitor()
    visitor.visit(statement)
    return visitor.found


def _check_script_modules(names: Iterable[str], scripts: dict[str, str], label: str,
                          read: Callable[[str], bytes]) -> list[str]:
    members = set(names)
    errors = []
    for script, target in scripts.items():
        module, separator, attribute = target.partition(":")
        path = module.replace(".", "/")
        candidates = [name for name in (path + ".py", path + "/__init__.py") if name in members]
        if not separator or not attribute.isidentifier() or len(candidates) != 1:
            errors.append(f"{label}: missing console script module for {script}: {target}")
            continue
        try:
            tree = ast.parse(read(candidates[0]), filename=candidates[0])
        except (SyntaxError, ValueError, UnicodeError) as exc:
            errors.append(f"{label}: invalid console script module for {script}: {exc}")
            continue
        declarations = [i for i, node in enumerate(tree.body)
                        if isinstance(node, ast.FunctionDef) and node.name == attribute]
        if not declarations:
            errors.append(f"{label}: console script function not declared for {script}: {target}")
        elif any(_later_binding(node, attribute) for node in tree.body[declarations[-1] + 1:]):
            errors.append(f"{label}: console script function may be rebound for {script}: {target}")
    return errors


def _check_import_closure(names: Iterable[str], scripts: dict[str, str], label: str,
                          read: Callable[[str], bytes], *, unresolved: set[str] | None = None) -> list[str]:
    """Check literal and constant dynamic internal imports reachable from entry points."""
    members = set(names)
    roots = {target.partition(":")[0].split(".")[0] for target in scripts.values()}
    pending = [target.partition(":")[0] for target in scripts.values()]
    visited: set[str] = set()
    errors = []

    def member_for(module: str) -> str | None:
        path = module.replace(".", "/")
        matches = [name for name in (path + ".py", path + "/__init__.py") if name in members]
        return matches[0] if len(matches) == 1 else None

    while pending:
        module = pending.pop()
        if module in visited or module.split(".")[0] not in roots:
            continue
        visited.add(module)
        member = member_for(module)
        if member is None:
            errors.append(f"{label}: missing or ambiguous internal module: {module}")
            continue
        parts = module.split(".")
        pending.extend(".".join(parts[:index]) for index in range(1, len(parts)))
        package = module if member.endswith("/__init__.py") else module.rpartition(".")[0]
        try:
            tree = ast.parse(read(member), filename=member)
        except (SyntaxError, ValueError, UnicodeError) as exc:
            errors.append(f"{label}: invalid internal module {member}: {exc}")
            continue
        module_constants: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        module_constants[target.id] = node.value.value
            elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                  and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
                module_constants[node.target.id] = node.value.value

        import_module_names: set[str] = set()
        importlib_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                importlib_names.update(
                    alias.asname or alias.name.partition(".")[0]
                    for alias in node.names if alias.name == "importlib"
                )
            elif isinstance(node, ast.ImportFrom) and node.module == "importlib" and node.level == 0:
                import_module_names.update(
                    alias.asname or alias.name for alias in node.names if alias.name == "import_module"
                )

        def static_string(expression: ast.expr) -> str | None:
            if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
                return expression.value
            if isinstance(expression, ast.Name):
                return module_constants.get(expression.id)
            return None

        def runtime_nodes(node: ast.AST):
            """Include conditional and local imports, excluding known type-only code."""
            yield node
            if isinstance(node, ast.If):
                test = node.test
                condition = test.operand if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) else test
                type_only = (isinstance(condition, ast.Name) and condition.id == "TYPE_CHECKING") or (
                    isinstance(condition, ast.Attribute) and condition.attr == "TYPE_CHECKING"
                    and isinstance(condition.value, ast.Name) and condition.value.id == "typing"
                )
                known = False if type_only else (test.value if isinstance(test, ast.Constant)
                                                 and isinstance(test.value, bool) else None)
                if type_only and isinstance(test, ast.UnaryOp):
                    known = True
                if known is not None:
                    yield from runtime_nodes(test)
                    for child in (node.body if known else node.orelse):
                        yield from runtime_nodes(child)
                    return
            for child in ast.iter_child_nodes(node):
                yield from runtime_nodes(child)

        # native_kernels._load_optional_simhash catches ImportError from this
        # exact probe. A separate import of the same name is still mandatory.
        optional_probe = None
        if module == "local_ai_hub.native_kernels":
            for statement in tree.body:
                if (isinstance(statement, ast.FunctionDef) and statement.name == "_load_package_simhash"
                        and len(statement.body) == 1 and isinstance(statement.body[0], ast.Return)):
                    optional_probe = statement.body[0].value

        reachable_nodes = list(runtime_nodes(tree))
        for node in reachable_nodes:
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                try:
                    base = resolve_name("." * node.level + (node.module or ""), package) if node.level else node.module
                except (ImportError, ValueError):
                    errors.append(f"{label}: invalid relative import in {member}:{node.lineno}")
                    continue
                imports = [base] if base else []
                # Imported names may be attributes. Follow submodules only when present.
                if base and member_for(base) and member_for(base).endswith("/__init__.py"):
                    imports.extend(base + "." + alias.name for alias in node.names
                                   if alias.name != "*" and member_for(base + "." + alias.name))
            else:
                continue
            pending.extend(name for name in imports if name.split(".")[0] in roots)

        for node in reachable_nodes:
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            is_import_module = (
                isinstance(function, ast.Name) and function.id in import_module_names
            ) or (
                isinstance(function, ast.Attribute) and function.attr == "import_module"
                and isinstance(function.value, ast.Name) and function.value.id in importlib_names
            ) or (isinstance(function, ast.Name) and function.id == "__import__")
            if not is_import_module:
                continue
            module_expression = node.args[0] if node.args else next(
                (keyword.value for keyword in node.keywords if keyword.arg == "name"), None
            )
            module_name = static_string(module_expression) if module_expression is not None else None
            complex_builtin = (isinstance(function, ast.Name) and function.id == "__import__"
                               and (len(node.args) > 1 or bool(node.keywords)))
            if module_name is None or complex_builtin:
                if unresolved is not None:
                    unresolved.add(f"{member}:{node.lineno}")
                continue
            package_expression = node.args[1] if len(node.args) > 1 else next(
                (keyword.value for keyword in node.keywords if keyword.arg == "package"), None
            )
            package_name = static_string(package_expression) if package_expression is not None else None
            if isinstance(package_expression, ast.Name) and package_expression.id == "__package__":
                package_name = package
            if module_name.startswith("."):
                if package_expression is not None and package_name is None and not (
                    isinstance(package_expression, ast.Constant) and package_expression.value is None
                ):
                    if unresolved is not None:
                        unresolved.add(f"{member}:{node.lineno}")
                    continue
                if not package_name:
                    errors.append(f"{label}: relative dynamic import lacks package in {member}:{node.lineno}")
                    continue
                try:
                    module_name = resolve_name(module_name, package_name)
                except (ImportError, ValueError):
                    errors.append(f"{label}: invalid relative dynamic import in {member}:{node.lineno}")
                    continue
            if (node is optional_probe and module_name == "local_ai_hub._simhash_native"
                    and "local_ai_hub/_simhash_native.py" not in members
                    and "local_ai_hub/_simhash_native/__init__.py" not in members):
                continue
            if module_name.split(".")[0] in roots:
                pending.append(module_name)
    return sorted(set(errors))


def violations(root: Path, directory: Path, *, unresolved: set[str] | None = None) -> list[str]:
    wheels = sorted(directory.glob("local_ai_hub-*.whl"))
    sources = sorted(directory.glob("local_ai_hub-*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        return [f"Expected exactly one Hub wheel and one sdist; found {len(wheels)} wheel(s), {len(sources)} sdist(s)"]
    wheel_required, source_required = required_contents(root)
    with zipfile.ZipFile(wheels[0]) as wheel:
        errors = _compare_contents(wheel.namelist(), wheel.read, wheel_required, wheels[0].name)
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        errors.extend(_check_console_scripts(wheel.namelist(), wheel.read,
                                             project["project"].get("scripts", {}), wheels[0].name))
        errors.extend(_check_script_modules(wheel.namelist(), project["project"].get("scripts", {}),
                                            wheels[0].name, wheel.read))
        errors.extend(_check_import_closure(wheel.namelist(), project["project"].get("scripts", {}),
                                            wheels[0].name, wheel.read, unresolved=unresolved))
    with tarfile.open(sources[0], "r:gz") as source:
        prefix = sources[0].name.removesuffix(".tar.gz") + "/"
        files = [member for member in source.getmembers() if member.isfile()]
        members = {member.name.removeprefix(prefix): member for member in files}

        def read(name: str) -> bytes:
            stream = source.extractfile(members[name])
            if stream is None:
                raise ValueError(f"Unreadable source archive member: {name}")
            with stream:
                return stream.read()

        errors.extend(_compare_contents(
            (member.name.removeprefix(prefix) for member in files), read, source_required, sources[0].name,
        ))
    return sorted(errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing the built Hub wheel and source archive")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--import-report", action="store_true", help="Print unresolved dynamic import sites as JSON")
    args = parser.parse_args(argv)
    unresolved: set[str] = set()
    try:
        errors = violations(args.root.resolve(), args.directory.resolve(), unresolved=unresolved if args.import_report else None)
    except (OSError, EOFError, ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile, zlib.error) as exc:
        errors = [str(exc) or type(exc).__name__]
    if args.import_report:
        report = {"unresolved_count": len(unresolved), "sites": sorted(unresolved)[:256],
                  "truncated": len(unresolved) > 256, "errors": errors}
        if errors:
            # A failed archive check may not have reached the import scan.
            # Sites and truncation describe only the observed prefix, not a
            # complete count (including when zero sites were observed).
            report["unresolved_count"] = None
            report["observed_unresolved_count"] = len(unresolved)
            report["import_analysis_complete"] = False
        print(json.dumps(report, ensure_ascii=False))
        return int(bool(errors))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Wheel and sdist match runtime/provider/desktop sources and contain no retired frontend payload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
