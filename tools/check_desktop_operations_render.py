"""Run the exact operations renderer with cached egui, without starting Cargo."""
from pathlib import Path
import subprocess
import tempfile


def main():
    root = Path(__file__).resolve().parents[1]
    cache = root / "desktop/target/debug/build"
    libraries = list(cache.glob("*/*/out/lib*.rlib"))
    def latest(name):
        return max((p.resolve() for p in libraries if p.name.startswith(f"lib{name}-")),
                   key=lambda p: p.stat().st_mtime_ns)

    source = (root / "desktop/src/global_operations.rs").read_text(encoding="utf-8")
    helpers = source[source.index("pub(super) fn kind"):source.index("impl Desktop")]
    renderer = source[source.index("    pub(super) fn render_global_operations"):
                      source.index("\n}\n\n#[cfg(test)]")]
    harness = """
#![allow(dead_code)]
use serde_json::{Value, json};
use std::collections::BTreeSet;
const LIMIT: i64 = 50;
const MAX_OFFSET: u64 = i32::MAX as u64;
mod settings { #[derive(Clone, Copy)] pub enum Locale { English, Czech } }
mod drafts { pub enum Transition { ProjectItem { root: String, destination: &'static str, id: String } } }
struct Desktop {
    locale: settings::Locale, snapshot: Option<Value>, snapshot_view: String,
    global_operation_kind: String, global_operation_revision: Option<String>,
    global_operation_offset: i64,
}
impl Desktop {
    fn current(&self) -> &'static str { "Work orders" }
    fn current_read_is_pending(&self) -> bool { false }
    fn can_edit_context(&self) -> bool { true }
    fn can_navigate(&self) -> bool { true }
    fn refresh_global_operations(&mut self, _: &egui::Context) {}
    fn clear_response(&mut self) {}
    fn request_workspace_transition(&mut self, _: &egui::Context, _: drafts::Transition) {}
}
""" + helpers + "\nimpl Desktop {\n" + renderer + """
}
fn collect(shape: &egui::Shape, text: &mut Vec<String>) {
    match shape {
        egui::Shape::Text(s) => text.push(s.galley.text().to_owned()),
        egui::Shape::Vec(s) => s.iter().for_each(|v| collect(v, text)),
        _ => {}
    }
}
#[test]
fn partial_inventory_is_labeled() {
    let ctx = egui::Context::default();
    let mut app = Desktop {
        locale: settings::Locale::English, snapshot_view: "Work orders".into(),
        global_operation_kind: "work_orders".into(), global_operation_revision: None,
        global_operation_offset: 0,
        snapshot: Some(json!({"success":true,"kind":"work_orders","offset":0,"limit":50,
            "count":0,"returned_count":0,"total":null,"known_total":0,"total_complete":false,
            "has_more":false,"next_offset":null,
            "scope":{"revision":"a".repeat(64),"partial":true,"registered_count":62,
                "authorized_count":56,"excluded_count":0,"unavailable_count":6,
                "invalid_count":0,"unchecked_count":0},"items":[]})),
    };
    let mut output = None;
    for _ in 0..2 {
        let mut frame = ctx.run_ui(Default::default(), |ui| {
            app.render_global_operations(ui, &ctx);
        });
        frame.textures_delta.clear();
        output = Some(frame);
    }
    let mut text = Vec::new();
    for shape in &output.unwrap().shapes { collect(&shape.shape, &mut text); }
    for expected in ["Known total: 0", "Registered projects: 62", "Authorized projects: 56",
                     "Excluded projects: 0", "Unavailable projects: 6", "Results are incomplete."] {
        assert!(text.iter().any(|s| s == expected), "missing {expected} in {text:?}");
    }
}
"""
    # The extracted methods live at crate root in this harness.
    harness = harness.replace("pub(super) ", "")
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        (temp / "render.rs").write_text(harness, encoding="utf-8")
        args = ["--edition=2021", "--test", str(temp / "render.rs"), "-o", str(temp / "render.exe"),
                "--extern", f"egui={latest('egui')}", "--extern", f"serde_json={latest('serde_json')}"]
        for directory in sorted({str(p.resolve()) for p in cache.glob("*/*/out")}):
            args.extend(["-L", f"dependency={directory}"])
        (temp / "args.txt").write_text("\n".join(args), encoding="utf-8")
        subprocess.run(["rustc", "@" + str(temp / "args.txt")], check=True)
        subprocess.run([str(temp / "render.exe")], check=True)


if __name__ == "__main__":
    main()
