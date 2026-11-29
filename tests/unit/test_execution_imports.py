from pathlib import Path

from local_ai_hub.execution_imports import language_import_dependents


def test_typescript_relative_imports_expand_transitively(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "leaf.ts").write_text("export const leaf = 1;", encoding="utf-8")
    (tmp_path / "src" / "middle.ts").write_text('import { leaf } from "./leaf"; export { leaf };', encoding="utf-8")
    (tmp_path / "src" / "app.tsx").write_text('import { leaf } from "./middle"; void leaf;', encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), [
        "src/leaf.ts", "src/middle.ts", "src/app.tsx",
    ], ["src/leaf.ts"], deadline=10**12)
    assert reverse["src/leaf.ts"] == {"src/middle.ts"}
    assert reverse["src/middle.ts"] == {"src/app.tsx"}


def test_literal_dynamic_typescript_import_tracks_dependent(tmp_path: Path):
    (tmp_path / "model.ts").write_text("export const model = 1;", encoding="utf-8")
    (tmp_path / "app.ts").write_text('export const load = () => import("./model");', encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), ["model.ts", "app.ts"], ["model.ts"], deadline=10**12,
    )

    assert reverse["model.ts"] == {"app.ts"}


def test_go_module_imports_resolve_local_package(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.test/app\n", encoding="utf-8")
    (tmp_path / "internal" / "model").mkdir(parents=True)
    (tmp_path / "internal" / "model" / "model.go").write_text("package model\n", encoding="utf-8")
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.test/app/internal/model"\n', encoding="utf-8",
    )
    reverse = language_import_dependents(str(tmp_path), [
        "go.mod", "internal/model/model.go", "main.go",
    ], ["internal/model/model.go"], deadline=10**12)
    assert reverse["internal/model/model.go"] == {"main.go"}


def test_rust_module_declaration_resolves_sibling_source(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("mod model;\n", encoding="utf-8")
    (tmp_path / "src" / "model.rs").write_text("pub struct Model;\n", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["src/lib.rs", "src/model.rs"],
                                         ["src/model.rs"], deadline=10**12)
    assert reverse["src/model.rs"] == {"src/lib.rs"}


def test_csharp_namespace_use_resolves_project_source(tmp_path: Path):
    (tmp_path / "Model.cs").write_text("namespace Example.Model { public class Item {} }", encoding="utf-8")
    (tmp_path / "App.cs").write_text("using Example.Model; class App {}", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["Model.cs", "App.cs"],
                                         ["Model.cs"], deadline=10**12)
    assert reverse["Model.cs"] == {"App.cs"}


def test_php_literal_require_resolves_local_file(tmp_path: Path):
    (tmp_path / "lib.php").write_text("<?php $value = 1;", encoding="utf-8")
    (tmp_path / "app.php").write_text("<?php require_once 'lib.php';", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["lib.php", "app.php"],
                                         ["lib.php"], deadline=10**12)
    assert reverse["lib.php"] == {"app.php"}


def test_ruby_require_relative_resolves_local_source(tmp_path: Path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "model.rb").write_text("class Model; end", encoding="utf-8")
    (tmp_path / "app.rb").write_text('require_relative "lib/model"', encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), ["lib/model.rb", "app.rb"], ["lib/model.rb"], deadline=10**12,
    )

    assert reverse["lib/model.rb"] == {"app.rb"}


def test_dynamic_ruby_require_fails_closed(tmp_path: Path):
    import pytest

    (tmp_path / "app.rb").write_text('require File.join("lib", "model")', encoding="utf-8")

    with pytest.raises(ValueError, match="dynamic Ruby require"):
        language_import_dependents(str(tmp_path), ["app.rb"], ["app.rb"], deadline=10**12)


def test_unresolved_bare_module_references_fail_closed(tmp_path: Path):
    (tmp_path / "app.ts").write_text('import { helper } from "internal/helpers"; void helper;', encoding="utf-8")
    import pytest

    with pytest.raises(ValueError, match="non-relative"):
        language_import_dependents(str(tmp_path), ["app.ts"], ["app.ts"], deadline=10**12)


def test_java_package_import_resolves_local_type(tmp_path: Path):
    package = tmp_path / "src" / "com" / "example"
    package.mkdir(parents=True)
    (package / "Model.java").write_text("package com.example;\nclass Model {}", encoding="utf-8")
    (package / "App.java").write_text(
        "package com.example;\nimport com.example.Model;\nclass App {}", encoding="utf-8",
    )
    reverse = language_import_dependents(str(tmp_path), [
        "src/com/example/Model.java", "src/com/example/App.java",
    ], ["src/com/example/Model.java"], deadline=10**12)
    assert reverse["src/com/example/Model.java"] == {"src/com/example/App.java"}


def test_cpp_quoted_include_resolves_local_header(tmp_path: Path):
    (tmp_path / "model.hpp").write_text("struct Model {};", encoding="utf-8")
    (tmp_path / "app.cpp").write_text('#include "model.hpp"\nint main() {}', encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["model.hpp", "app.cpp"],
                                         ["model.hpp"], deadline=10**12)
    assert reverse["model.hpp"] == {"app.cpp"}


def test_go_same_package_files_are_dependents_without_imports(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.test/app\n", encoding="utf-8")
    (tmp_path / "model.go").write_text("package app\ntype Model struct{}", encoding="utf-8")
    (tmp_path / "main.go").write_text("package app\nvar current Model", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["go.mod", "model.go", "main.go"],
                                         ["model.go"], deadline=10**12)
    assert reverse["model.go"] == {"main.go"}


def test_jvm_same_package_files_are_dependents_without_imports(tmp_path: Path):
    (tmp_path / "Model.java").write_text("package com.example; class Model {}", encoding="utf-8")
    (tmp_path / "App.java").write_text("package com.example; class App { Model model; }", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["Model.java", "App.java"],
                                         ["Model.java"], deadline=10**12)
    assert reverse["Model.java"] == {"App.java"}


def test_csharp_same_namespace_files_are_dependents_without_using(tmp_path: Path):
    (tmp_path / "Model.cs").write_text("namespace Example { public class Model {} }", encoding="utf-8")
    (tmp_path / "App.cs").write_text("namespace Example { class App { Model model; } }", encoding="utf-8")
    reverse = language_import_dependents(str(tmp_path), ["Model.cs", "App.cs"],
                                         ["Model.cs"], deadline=10**12)
    assert reverse["Model.cs"] == {"App.cs"}


def test_unresolved_rust_path_and_include_macros_fail_closed(tmp_path: Path):
    import pytest

    (tmp_path / "lib.rs").write_text('#[path = "custom.rs"] mod model;', encoding="utf-8")
    (tmp_path / "model.rs").write_text("pub struct Model;", encoding="utf-8")
    with pytest.raises(ValueError, match="Rust path or grouped dependency"):
        language_import_dependents(str(tmp_path), ["lib.rs", "model.rs"], ["model.rs"], deadline=10**12)

    (tmp_path / "lib.rs").write_text('include!("custom.rs");', encoding="utf-8")
    with pytest.raises(ValueError, match="Rust path or grouped dependency"):
        language_import_dependents(str(tmp_path), ["lib.rs", "model.rs"], ["model.rs"], deadline=10**12)


def test_macro_cpp_include_fails_closed(tmp_path: Path):
    import pytest

    (tmp_path / "model.hpp").write_text("struct Model {};", encoding="utf-8")
    (tmp_path / "app.cpp").write_text("#define MODEL_HEADER \\\"model.hpp\\\"\n#include MODEL_HEADER\n", encoding="utf-8")
    with pytest.raises(ValueError, match="macro C or C\\+\\+ includes"):
        language_import_dependents(str(tmp_path), ["model.hpp", "app.cpp"],
                                   ["model.hpp"], deadline=10**12)

