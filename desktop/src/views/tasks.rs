use super::super::*;
use crate::drafts::TaskContractLists;

#[path = "i18n/tasks.rs"]
mod translations;

fn memory_record_enabled(scope: &str, repository_root: &str) -> bool {
    !matches!(scope, "repository" | "worktree") && !repository_root.trim().is_empty()
}

fn memory_record_ready(scope: &str, root: &str, scope_id: &str, key: &str, value: &str) -> bool {
    let valid_text = |text: &str, limit: usize| {
        !text.trim().is_empty() && text.chars().count() <= limit
    };
    let scope_ready = match scope {
        "task" | "session" | "clone" | "branch" => valid_text(scope_id, 200),
        "global" => true,
        _ => false,
    };
    memory_record_enabled(scope, root) && scope_ready
        && valid_text(key, 200) && valid_text(value, 12000)
}

fn incident_confidence_input(ui: &mut egui::Ui, locale: crate::settings::Locale, value: &mut f64) -> bool {
    let label = ui.label(translations::text(locale, "Confidence"));
    ui.add(egui::DragValue::new(value).range(0.0..=1.0).speed(0.01))
        .labelled_by(label.id)
        .changed()
}

#[cfg(test)]
#[test]
fn incident_confidence_has_accessible_label() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut value = 0.5;
    let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
        ui.horizontal(|ui| incident_confidence_input(ui, crate::settings::Locale::English, &mut value));
    });
    let tree = output.platform_output.accesskit_update.expect("accessible UI");
    assert!(tree.nodes.iter().any(|(_, node)| node.labelled_by().iter().any(|label_id| {
        tree.nodes.iter().any(|(id, label)| id == label_id && label.value() == Some("Confidence"))
    })));
}

#[cfg(test)]
#[test]
fn memory_record_requires_complete_scoped_fields() {
    assert!(memory_record_ready("global", "/repo", "", "key", "value"));
    assert!(memory_record_ready("task", "/repo", "task-1", "key", "value"));
    assert!(!memory_record_ready("task", "/repo", "", "key", "value"));
    assert!(!memory_record_ready("global", "/repo", "", " ", "value"));
    assert!(!memory_record_ready("global", "/repo", "", "key", " "));
    assert!(!memory_record_ready("repository", "/repo", "", "key", "value"));
}

fn memory_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "Any status",
        "candidate" => "Candidate",
        "active" => "Active",
        "confirmed" => "Confirmed",
        "quarantined" => "Quarantined",
        "superseded" => "Superseded",
        "rejected" => "Rejected",
        "stale" => "Stale",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn verified_incident<'a>(response: &'a Value, id: &str) -> Option<&'a Value> {
    if id.trim().is_empty()
        || response["success"] != true
        || response["outcome_unknown"] == true
        || response["snapshot_stale"] == true
    {
        return None;
    }
    let mut matches = response["incidents"]
        .as_array()?
        .iter()
        .filter(|item| item["incident_id"].as_str() == Some(id));
    let item = matches.next()?;
    matches.next().is_none().then_some(item)
}

fn incident_status(item: &Value) -> &str {
    if item["ignored"] == true {
        return "ignored";
    }
    match item["resolved"].as_bool() {
        Some(true) => "resolved",
        Some(false) => "unresolved",
        None => item["status"]
            .as_str()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or("unknown"),
    }
}

pub(crate) fn incident_cell(
    locale: crate::settings::Locale,
    field: &str,
    item: &Value,
) -> Option<String> {
    match field {
        "status" => Some(incident_status_label(locale, incident_status(item)).to_owned()),
        "operation_class" => Some(
            translations::incident_operation_label(
                locale,
                item["operation_class"].as_str().unwrap_or(""),
            )
            .to_owned(),
        ),
        _ => None,
    }
}

fn incident_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "All states",
        "unresolved" => "Unresolved",
        "resolved" => "Resolved",
        "ignored" => "Ignored",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn task_inspection_menu(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    enabled: bool,
) -> Option<&'static str> {
    let mut target = None;
    ui.add_enabled_ui(enabled, |ui| {
        ui.menu_button(translations::text(locale, "Inspect"), |ui| {
            if ui
                .button(translations::text(locale, "Shared blackboard"))
                .clicked()
            {
                target = Some("Task blackboard");
                ui.close();
            }
            if ui
                .button(translations::text(locale, "Managed processes & output"))
                .clicked()
            {
                target = Some("Managed processes");
                ui.close();
            }
        });
    });
    target
}

fn advance_view_epoch(view_id: &mut u64) {
    *view_id = view_id.wrapping_add(1);
}

fn task_event_stream(task_id: &str) -> String {
    format!("task:{task_id}")
}

fn task_context_disclosure_label(
    locale: crate::settings::Locale,
    scope: &str,
    risk: &str,
) -> String {
    format!(
        "{} · {} · {}",
        translations::text(locale, "Task settings"),
        translations::scope_label(locale, scope),
        translations::risk_profile_label(locale, risk),
    )
}

fn append_task_criterion_prefix(criteria: &mut String, prefix: &str) {
    if !criteria.is_empty() && !criteria.ends_with('\n') {
        criteria.push('\n');
    }
    criteria.push_str(prefix);
    criteria.push(' ');
}

const TASK_CRITERION_TYPES: [(&str, &str); 3] = [
    ("source_review", "source_review:"),
    ("test", "test:"),
    ("benchmark", "benchmark:"),
];

fn task_criterion_is_typed(line: &str) -> bool {
    let line = line.trim_start();
    TASK_CRITERION_TYPES
        .iter()
        .any(|(_, prefix)| line.starts_with(prefix))
}

fn task_criteria_untyped_count(criteria: &str) -> usize {
    criteria
        .lines()
        .filter(|line| !line.trim().is_empty() && !task_criterion_is_typed(line))
        .count()
}

fn apply_task_criterion_type_to_untyped(criteria: &str, evidence_type: &str) -> String {
    if !TASK_CRITERION_TYPES
        .iter()
        .any(|(kind, _)| *kind == evidence_type)
    {
        return criteria.to_owned();
    }

    criteria
        .split_inclusive('\n')
        .map(|segment| {
            let (line, ending) = if let Some(line) = segment.strip_suffix('\n') {
                if let Some(line) = line.strip_suffix('\r') {
                    (line, "\r\n")
                } else {
                    (line, "\n")
                }
            } else {
                (segment, "")
            };
            if line.trim().is_empty() || task_criterion_is_typed(line) {
                segment.to_owned()
            } else {
                format!("{evidence_type}: {line}{ending}")
            }
        })
        .collect()
}

fn task_run_events_request(root: &str, task_id: &str, after: i64) -> Value {
    request(
        "event_page",
        json!({"root": root, "stream": task_event_stream(task_id), "after": after, "history": true}),
    )
}

fn plan_binding_request(
    root: &str,
    plan_id: &str,
    plan_task_id: &str,
    execution_task_id: &str,
    revision: &str,
) -> Value {
    request(
        "plan_bind_task",
        json!({"root": root, "id": plan_id, "task_id": plan_task_id,
            "execution_id": execution_task_id, "revision": revision, "confirmed": true}),
    )
}

fn local_image_pixels(preview: &Value) -> Option<egui::ColorImage> {
    let width = preview["width"].as_u64().filter(|n| (1..=256).contains(n))? as usize;
    let height = preview["height"].as_u64().filter(|n| (1..=160).contains(n))? as usize;
    let rgba = preview["rgba"].as_str()?;
    if rgba.len() != width * height * 8 || !rgba.is_ascii() {
        return None;
    }
    let bytes = (0..rgba.len()).step_by(2)
        .map(|i| u8::from_str_radix(&rgba[i..i+2], 16).ok())
        .collect::<Option<Vec<_>>>()?;
    Some(egui::ColorImage::from_rgba_unmultiplied([width, height], &bytes))
}

impl Desktop {
    fn memory_panel_state_id(&self) -> egui::Id {
        egui::Id::unique(("memory_panel_key", self.scope_id))
    }

    pub(crate) fn memory_panel_key(&self, ctx: &egui::Context) -> &'static str {
        match ctx.data_mut(|data| data.get_temp::<&'static str>(self.memory_panel_state_id())) {
            Some("create") => "create",
            Some("manage") => "manage",
            _ => "search",
        }
    }

    pub(crate) fn set_memory_panel_key(&mut self, ctx: &egui::Context, key: &'static str) {
        let key = match key {
            "create" => "create",
            "manage" => "manage",
            _ => "search",
        };
        if self.memory_panel_key(ctx) == key {
            return;
        }
        ctx.data_mut(|data| data.insert_temp(self.memory_panel_state_id(), key));
        advance_view_epoch(&mut self.view_id);
        self.clear_response();
    }

    fn clear_vision_selection(&mut self) {
        self.view_id = self.view_id.wrapping_add(1);
        self.vision_pixels = None;
        self.vision_texture = None;
        self.vision_selected_bundle = None;
        self.clear_response();
    }

    pub(crate) fn inspect_vision_file(&mut self, ctx: &egui::Context) {
        self.clear_vision_selection();
        self.submit(ctx, "Image inspection".into(), request("vision_inspect", json!({
            "file": self.vision_path.trim(), "local_preview": true,
        })));
    }

    fn vision_question(&mut self, ui: &mut egui::Ui) {
        let label = ui.label(translations::text(self.locale, "Review prompt"));
        ui.add(egui::TextEdit::multiline(&mut self.prompt)
            .desired_width(f32::INFINITY).desired_rows(3))
            .labelled_by(label.id);
    }

    fn local_vision_form(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        let t = |key| translations::text(locale, key);
        let label = ui.label(t("Image file (PNG, JPEG or WebP, maximum 8 MiB)"));
        if ui.add(egui::TextEdit::singleline(&mut self.vision_path)
            .desired_width(f32::INFINITY)).labelled_by(label.id).changed() {
            self.clear_vision_selection();
        }
        let mut inspect = false;
        ui.horizontal_wrapped(|ui| {
            if ui.button(t("Browse…")).clicked() {
                if let Some(path) = rfd::FileDialog::new()
                    .add_filter("Images", &["png", "jpg", "jpeg", "webp"]).pick_file() {
                    self.vision_path = path.to_string_lossy().into_owned();
                    inspect = true;
                }
            }
            if !self.vision_path.trim().is_empty() {
                inspect |= ui.button(t("Inspect local image")).clicked();
                if theme::quiet_button(ui, t("Remove image")).clicked() {
                    self.vision_path.clear();
                    self.clear_vision_selection();
                    inspect = false;
                }
            }
        });
        if inspect {
            self.inspect_vision_file(ctx);
        }
        let receipt = self.snapshot.as_ref().filter(|value| {
            self.snapshot_view == "Image inspection" && value["success"] == true
                && value["file"].as_str() == Some(self.vision_path.trim())
        });
        let digest = receipt.and_then(|v| v["image_sha256"].as_str())
            .filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
            .map(str::to_owned);
        if let (Some(value), Some(digest)) = (receipt, digest.as_ref()) {
            if let Some(pixels) = self.vision_pixels.take() {
                self.vision_texture = local_image_pixels(&pixels)
                    .map(|image| ctx.load_texture("local image preview", image, egui::TextureOptions::LINEAR));
            }
            if let Some(texture) = self.vision_texture.as_ref() {
                let size = texture.size_vec2();
                let scale = (ui.available_width() / size.x).min(1.0);
                ui.image((texture.id(), size * scale));
            } else {
                ui.label(t("Preview unavailable. Inspect the file again."));
            }
            ui.small(format!("{} × {} px · {} {} · {}", value["width"], value["height"],
                value["size_bytes"], t("bytes"), value["mime"].as_str().unwrap_or("—")))
                .on_hover_text(format!("{} · {digest}", t("Inspected SHA-256")));
        } else if self.snapshot_view != "Vision review" {
            ui.small(t("The preview stays on this device. Sending requires confirmation."));
        }
        self.vision_question(ui);
        if let Some(digest) = digest.filter(|_| self.vision_texture.is_some()) {
            ui.small(t("Local image upload sends the inspected image bytes to the configured vision route."));
            if ui.add_enabled_ui(!self.prompt.trim().is_empty(), |ui| {
                theme::primary_button(ui, t("Review local image"))
            }).inner.clicked() {
                self.confirm(&format!("{}\n{}\n{}", t("Send inspected local image with prompt"),
                    self.vision_path.trim(), self.prompt), request("vision_review", json!({
                        "file": self.vision_path.trim(), "image_sha256": digest,
                        "prompt": self.prompt, "confirmed": true,
                    })));
            }
        }
    }
}

fn vision_artifact_list_request(cursor: Option<Value>) -> Value {
    let mut args = json!({});
    if let Some(cursor) = cursor {
        args["cursor"] = cursor;
    }
    request("vision_artifact_list", args)
}

fn review_bundle_id(value: &Value) -> Option<&str> {
    let id = value["artifact_id"].as_str()?;
    (value["kind"] == "frontend-review-bundle"
        && id.len() == 28
        && id.starts_with("art_")
        && id[4..]
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)))
    .then_some(id)
}

fn review_bundle_ready(value: &Value) -> bool {
    value["review_ready"] == true && review_bundle_id(value).is_some()
}

fn event_trace_id(event: &Value) -> Option<&str> {
    linked_trace(event).or_else(|| event.get("payload").and_then(linked_trace))
}

fn event_request_id(event: &Value) -> Option<&str> {
    records::recovery_request_id(event)
        .or_else(|| event.get("payload").and_then(records::recovery_request_id))
}

fn safe_event_summary(text: &str) -> Option<String> {
    let text = text.trim();
    // Keep the exact event for navigation, but never project credentials from
    // free-form error/message strings into the default task timeline.
    if crate::inspector::sanitized_record(&json!(text)).as_str() != Some(text) {
        return None;
    }
    let lower = text.to_ascii_lowercase();
    if text.is_empty()
        || text
            .chars()
            .any(|character| matches!(character, '{' | '}' | '[' | ']' | '"'))
        || serde_json::from_str::<Value>(text).is_ok()
        || [
            "request_id",
            "request id",
            "trace_id",
            "trace id",
            "task_id",
            "task id",
            "execution_id",
            "execution id",
            "plan_id",
            "plan id",
            "id=",
            "id:",
        ]
        .iter()
        .any(|marker| lower.contains(marker))
    {
        return None;
    }
    let has_opaque_identifier = text
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '_' && c != '-')
        .any(|token| {
            let token = token.to_ascii_lowercase();
            [
                "req_",
                "req-",
                "request_",
                "request-",
                "trace_",
                "trace-",
                "task_",
                "task-",
                "plan_",
                "plan-",
                "exec_",
                "exec-",
                "execution_",
                "execution-",
                "evt_",
                "evt-",
                "rcpt_",
                "rcpt-",
                "idemp_",
                "idemp-",
                "job_",
                "job-",
            ]
            .iter()
            .any(|prefix| token.starts_with(prefix))
                || (token.len() >= 16
                    && token.bytes().any(|byte| byte.is_ascii_digit())
                    && token.bytes().any(|byte| byte.is_ascii_alphabetic()))
                || (token.len() >= 8 && token.bytes().all(|byte| byte.is_ascii_digit()))
        });
    if has_opaque_identifier {
        return None;
    }
    let concise = text.split_whitespace().collect::<Vec<_>>().join(" ");
    Some(concise.chars().take(180).collect())
}

fn event_result_summary(event: &Value) -> Option<String> {
    [
        event["payload"]["error"]["message"].as_str(),
        event["payload"]["error"].as_str(),
        event["payload"]["message"].as_str(),
        event["payload"]["summary"].as_str(),
        event["payload"]["reason"].as_str(),
        event["payload"]["status"].as_str(),
        event["message"].as_str(),
        event["summary"].as_str(),
        event["reason"].as_str(),
        event["status"].as_str(),
    ]
    .into_iter()
    .flatten()
    .find_map(safe_event_summary)
}

fn receipt_outcome(locale: crate::settings::Locale, receipt: &Value) -> &'static str {
    match receipt.get("passed").and_then(Value::as_bool) {
        Some(true) => translations::text(locale, "Passing evidence"),
        Some(false) => translations::text(locale, "Evidence did not pass"),
        None => translations::text(locale, "Evidence outcome unavailable"),
    }
}

fn evidence_type_label(locale: crate::settings::Locale, evidence_type: &str) -> String {
    let label = match evidence_type {
        "source_review" => "Source review",
        "test" => "Test",
        "benchmark" => "Benchmark",
        _ => "Unknown evidence type",
    };
    translations::text(locale, label).into()
}

fn evidence_type_tooltip(locale: crate::settings::Locale, evidence_type: &str) -> String {
    if matches!(evidence_type, "source_review" | "test" | "benchmark") {
        evidence_type_label(locale, evidence_type)
    } else {
        format!(
            "{}\n{}: {evidence_type}",
            evidence_type_label(locale, evidence_type),
            translations::text(locale, "Raw evidence type")
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum TaskResultKind {
    Contract,
    Events,
    Verification,
}

impl TaskResultKind {
    fn ui_label(self, locale: crate::settings::Locale) -> &'static str {
        translations::text(locale, self.label())
    }

    fn from_label(label: &str) -> Option<Self> {
        match label {
            "Inspect task contract" => Some(Self::Contract),
            "Run events" => Some(Self::Events),
            "Completion gate" => Some(Self::Verification),
            _ => None,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Contract => "Contract",
            Self::Events => "Run history",
            Self::Verification => "Verification",
        }
    }

    fn request(self, root: &str, task_id: &str, after: i64) -> (&'static str, Value) {
        match self {
            Self::Contract => (
                "Inspect task contract",
                request("task", json!({"root":root,"id":task_id,"action":"get"})),
            ),
            Self::Events => ("Run events", task_run_events_request(root, task_id, after)),
            Self::Verification => (
                "Completion gate",
                request("task_gate", json!({"root":root,"id":task_id})),
            ),
        }
    }

    fn matches_task(self, snapshot: &Value, task_id: &str) -> bool {
        if task_id.is_empty() || snapshot["success"] != true {
            return false;
        }
        match self {
            Self::Contract => snapshot["task"]["task_id"].as_str() == Some(task_id),
            Self::Verification => snapshot["completion"]["task_id"].as_str() == Some(task_id),
            // Empty pages have no event identity. Their enclosing request and
            // scope fence are authoritative; any supplied identity must agree.
            Self::Events => snapshot["events"].as_array().is_some_and(|events| {
                let stream = task_event_stream(task_id);
                events
                    .iter()
                    .all(|event| event["stream_id"].as_str() == Some(stream.as_str()))
            }),
        }
    }
}

fn task_text(value: &Value, limit: usize) -> Option<String> {
    let safe = inspector::sanitized_record(value);
    let text = safe.as_str()?.trim();
    if text.is_empty() {
        return None;
    }
    let mut characters = text.chars();
    let mut result: String = characters.by_ref().take(limit).collect();
    if characters.next().is_some() {
        result.push_str("… [display shortened]");
    }
    Some(result)
}

fn task_title(locale: crate::settings::Locale, task: &Value) -> String {
    task_text(&task["contract"]["goal"], 180)
        .or_else(|| task_text(&task["goal"], 180))
        .unwrap_or_else(|| translations::text(locale, "Selected task").into())
}

pub(crate) fn task_state_label(locale: crate::settings::Locale, state: &str) -> String {
    let label = match state {
        "draft" => "Draft",
        "planned" => "Planned",
        "active" => "Active",
        "verifying" => "Verifying",
        "completed" => "Completed",
        "waiting" => "Waiting",
        "blocked" => "Blocked",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        "abandoned" => "Abandoned",
        _ => "Unknown status",
    };
    translations::text(locale, label).into()
}

fn task_state_tooltip(locale: crate::settings::Locale, state: &str) -> String {
    if matches!(
        state,
        "draft"
            | "planned"
            | "active"
            | "verifying"
            | "completed"
            | "waiting"
            | "blocked"
            | "failed"
            | "cancelled"
            | "abandoned"
    ) {
        task_state_label(locale, state)
    } else {
        format!(
            "{}\n{}: {state}",
            task_state_label(locale, state),
            translations::text(locale, "Raw status")
        )
    }
}

fn task_reported_status_label(locale: crate::settings::Locale, state: &str) -> String {
    format!(
        "{}: {}",
        translations::text(locale, "Reported status"),
        task_state_label(locale, state)
    )
}

fn task_inventory_text(ui: &mut egui::Ui, text: &str, heading: bool, rows: usize) {
    let mut font = if heading {
        egui::TextStyle::Heading
    } else {
        egui::TextStyle::Body
    }
    .resolve(ui.style());
    font.size = if heading { 15.0 } else { 12.0 };
    let color = if heading {
        ui.visuals().text_color()
    } else {
        theme::muted(ui)
    };
    let mut job = egui::text::LayoutJob::simple(text.to_owned(), font, color, ui.available_width());
    job.wrap.max_rows = rows;
    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
    ui.add(egui::Label::new(galley).selectable(false))
        .on_hover_text(text);
}

fn task_inventory_action(
    ui: &mut egui::Ui,
    label: &str,
    text: &str,
    color: egui::Color32,
    rows: usize,
) {
    // One text run for accessibility and truncation, with a distinct lead-in
    // so the user's next step is easy to find while scanning a long list.
    let mut font = egui::TextStyle::Body.resolve(ui.style());
    font.size = 12.5;
    let mut job = egui::text::LayoutJob::simple(format!("{label} · "), font.clone(), color, ui.available_width());
    job.append(text, 0.0, egui::TextFormat {
        font_id: font, color: theme::muted(ui), ..Default::default()
    });
    job.wrap.max_rows = rows;
    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
    ui.add(egui::Label::new(galley).selectable(false))
        .on_hover_text(format!("{label} · {text}"));
}

fn task_inventory_card_fields(task: &Value) -> Value {
    let goal = task
        .pointer("/contract/goal")
        .filter(|goal| goal.as_str().is_some_and(|text| !text.trim().is_empty()))
        .or_else(|| task.get("goal"));
    inspector::sanitized_record(&json!({
        "goal": goal,
        "task_id": task.get("task_id"),
        "status": task.get("status"),
        "owner": task.get("owner"),
        "updated_at": task.get("updated_at"),
        "next_action": task.get("next_action"),
        "checkpoint": {
            "next_action": task.pointer("/checkpoint/next_action"),
            "blockers": task.pointer("/checkpoint/blockers"),
        },
    }))
}

#[derive(Clone, Default)]
struct TaskInventoryFocusReturn {
    task_id: String,
    visible_task_ids: Vec<String>,
}

fn task_inventory_focus_return_id(ui: &egui::Ui) -> egui::Id {
    ui.scope_id().with("task_inventory_return_focus")
}

fn task_inventory_keyboard_focus_id(ui: &egui::Ui) -> egui::Id {
    ui.scope_id().with("task_inventory_keyboard_focus")
}

fn task_inventory_key_pressed(ui: &egui::Ui, key: egui::Key) -> bool {
    ui.input(|input| {
        input.events.iter().any(|event| {
            matches!(
                event,
                egui::Event::Key {
                    key: event_key,
                    pressed: true,
                    ..
                } if *event_key == key
            )
        })
    })
}

fn task_inventory_tab_direction(ui: &egui::Ui) -> Option<bool> {
    ui.input(|input| {
        input.events.iter().find_map(|event| match event {
            egui::Event::Key {
                key: egui::Key::Tab,
                pressed: true,
                modifiers,
                ..
            } => Some(modifiers.shift),
            _ => None,
        })
    })
}

// A missing row identity is read-only, not a match for the absence of a
// keyboard or return-focus target.
fn task_inventory_target_matches(target: Option<&str>, row_id: Option<&str>) -> bool {
    matches!((target, row_id), (Some(target), Some(row_id)) if target == row_id)
}

// Keep the recorded order, but never present either row of a duplicated
// identity as a keyboard-selectable task. This index belongs to this render.
fn task_inventory_unique_ids(ids: &[String]) -> Vec<String> {
    let mut seen = std::collections::HashSet::with_capacity(ids.len());
    let mut duplicates = std::collections::HashSet::new();
    for id in ids {
        if !seen.insert(id.as_str()) {
            duplicates.insert(id.as_str());
        }
    }
    ids.iter()
        .filter(|id| !duplicates.contains(id.as_str()))
        .cloned()
        .collect()
}

fn task_inventory_return_target<'a>(
    pending: &'a TaskInventoryFocusReturn,
    visible_task_ids: &[String],
) -> Option<&'a str> {
    let mut pending_ids = pending.visible_task_ids.clone();
    let mut current_ids = visible_task_ids.to_vec();
    pending_ids.sort();
    current_ids.sort();
    let pending_target_count = pending_ids
        .iter()
        .filter(|id| id.as_str() == pending.task_id.as_str())
        .count();
    let current_target_count = current_ids
        .iter()
        .filter(|id| id.as_str() == pending.task_id.as_str())
        .count();
    (pending_ids == current_ids
        && pending_target_count == 1
        && current_target_count == 1)
        .then_some(pending.task_id.as_str())
}

fn task_identity_fragments(ids: &[Option<&str>]) -> Vec<Option<String>> {
    let identities: Vec<_> = ids
        .iter()
        .map(|identity| {
            identity
                .as_ref()
                .map(|id| id.chars().collect::<Vec<_>>())
        })
        .collect();
    let suffix = |chars: &[char]| chars[chars.len().saturating_sub(6)..].iter().collect::<String>();
    let mut distinguishing = vec![Vec::<String>::new(); identities.len()];
    for left in 0..identities.len() {
        let Some(left_id) = identities[left].as_ref().filter(|id| !id.is_empty()) else {
            continue;
        };
        for right in left + 1..identities.len() {
            let Some(right_id) = identities[right].as_ref().filter(|id| !id.is_empty()) else {
                continue;
            };
            if suffix(left_id) != suffix(right_id) {
                continue;
            }
            let shared = left_id.iter().zip(right_id).take_while(|(a, b)| a == b).count();
            if shared == left_id.len().min(right_id.len()) {
                if left_id.len() != right_id.len() {
                    distinguishing[left].push(format!("len{}", left_id.len()));
                    distinguishing[right].push(format!("len{}", right_id.len()));
                }
                continue;
            }
            for (index, id) in [(left, left_id), (right, right_id)] {
                let start = shared.saturating_sub(2);
                let end = (shared + 4).min(id.len());
                let segment: String = id[start..end].iter().collect();
                let snippet = format!(
                    "{}{}{}",
                    if start > 0 { "…" } else { "" },
                    segment,
                    if end < id.len() { "…" } else { "" },
                );
                if !distinguishing[index].contains(&snippet) {
                    distinguishing[index].push(snippet);
                }
            }
        }
    }
    for fragments in &mut distinguishing {
        fragments.sort();
        fragments.dedup();
    }
    identities
        .iter()
        .enumerate()
        .map(|(index, identity)| {
            let id = identity.as_ref().filter(|id| !id.is_empty())?;
            let end = suffix(id);
            Some(if distinguishing[index].is_empty() {
                end
            } else {
                format!("{} · {end}", distinguishing[index].join(" / "))
            })
        })
        .collect()
}

fn task_inventory_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    task: &Value,
    displayed: &Value,
    duplicate_label: Option<String>,
    can_select: bool,
) -> egui::Response {
    let title = records::field(displayed, "goal")
        .as_str()
        .filter(|text| !text.trim().is_empty())
        .unwrap_or(translations::text(locale, "Untitled task"));
    let state = records::field(displayed, "status").as_str().unwrap_or("");
    let state_label = task_state_label(locale, state);
    let label = format!("{title}{} · {state_label}", duplicate_label.as_ref().map_or_else(String::new, |suffix| format!(" · {suffix}")));
    let identity = records::selection_id("Tasks", task);
    let mut metadata = Vec::new();
    if let Some(owner) = displayed["owner"]
        .as_str()
        .filter(|owner| !owner.is_empty())
    {
        metadata.push(match (locale, owner) {
            (crate::settings::Locale::Czech, "canonical-git") => "Z repozitáře".into(),
            (crate::settings::Locale::English, "canonical-git") => "From repository".into(),
            _ => owner.to_owned(),
        });
    }
    let updated = records::field(displayed, "updated_at");
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    if let Some(relative) = records::localized_relative_time(locale, "updated_at", updated, now) {
        let relative = if locale == crate::settings::Locale::Czech { relative.to_lowercase() } else { relative };
        metadata.push(format!(
            "{} {relative}",
            translations::text(locale, "Updated")
        ));
    } else if let Some(updated) = updated.as_str().filter(|value| !value.is_empty()) {
        metadata.push(format!(
            "{} {updated}",
            translations::text(locale, "Updated")
        ));
    }
    let next_step = displayed
        .pointer("/checkpoint/next_action")
        .and_then(Value::as_str)
        .filter(|text| !text.trim().is_empty())
        .or_else(|| {
            displayed["next_action"]
                .as_str()
                .filter(|text| !text.trim().is_empty())
        });
    let blocker = displayed
        .pointer("/checkpoint/blockers")
        .and_then(Value::as_array)
        .and_then(|blockers| {
            blockers
                .iter()
                .filter_map(Value::as_str)
                .find(|text| !text.trim().is_empty())
        });
    let mut tooltip = format!("{title}\n{}", task_state_tooltip(locale, state));
    if !metadata.is_empty() {
        tooltip.push('\n');
        tooltip.push_str(&metadata.join(" · "));
    }
    tooltip.push('\n');
    tooltip.push_str(translations::text(
        locale,
        "Open the task to review its contract, run history and verification.",
    ));
    ui.add_enabled_ui(can_select && identity.is_some(), |ui| {
        let visible_width = ui.clip_rect().right() - ui.cursor().min.x;
        let content_width = (ui.available_width().min(visible_width) - 24.0).max(0.0);
        let background = ui.painter().add(egui::Shape::Noop);
        let frame = egui::Frame::new()
            .inner_margin(egui::Margin::symmetric(12, 7))
            .show(ui, |ui| {
                ui.set_width(content_width);
                ui.spacing_mut().item_spacing.y = 1.0;
                let heading = |ui: &mut egui::Ui| {
                    ui.set_width(ui.available_width());
                    task_inventory_text(ui, title, true, 2);
                    ui.horizontal_wrapped(|ui| {
                        ui.spacing_mut().interact_size.y = 20.0;
                        theme::badge(ui, &state_label, theme::state_color(ui, state));
                        if let Some(suffix) = duplicate_label.as_deref() {
                            ui.small(suffix);
                        }
                        if !metadata.is_empty() && content_width >= 480.0 {
                            ui.add(egui::Label::new(egui::RichText::new(metadata.join(" · "))
                                .size(12.0).color(theme::muted(ui))).truncate());
                        }
                    });
                };
                let details = |ui: &mut egui::Ui| {
                    if identity.is_none() {
                        task_inventory_text(
                            ui,
                            translations::text(locale, "Reload tasks to open this item."),
                            false,
                            2,
                        );
                    } else {
                        if let Some(reason) = blocker.filter(|_| matches!(state, "blocked" | "waiting"))
                        {
                            task_inventory_action(ui, translations::text(locale, "Waiting on"),
                                reason, ui.visuals().warn_fg_color, if content_width >= 830.0 { 3 } else { 2 });
                        }
                        if let Some(next) = next_step.filter(|text| {
                            Some(*text) != blocker || !matches!(state, "blocked" | "waiting")
                        }) {
                            task_inventory_action(ui, translations::text(locale, "Next"),
                                next, theme::accent(ui), if content_width >= 830.0 { 3 } else { 2 });
                        }
                        if !metadata.is_empty() && content_width < 480.0 {
                            task_inventory_text(ui, &metadata.join(" · "), false, 1);
                        }
                    }
                };
                if content_width >= 830.0 && (blocker.is_some() || next_step.is_some()) {
                    ui.spacing_mut().item_spacing.x = 18.0;
                    let top = ui.cursor().top();
                    let split = ui.max_rect().center().x;
                    ui.columns(2, |cols| {
                        heading(&mut cols[0]);
                        details(&mut cols[1]);
                    });
                    ui.painter().vline(split, top..=ui.min_rect().bottom(),
                        ui.visuals().widgets.noninteractive.bg_stroke);
                } else {
                    ui.vertical(heading);
                    details(ui);
                }
            });
        let response = ui.interact(
            frame.response.rect,
            ui.make_persistent_id("open_task_inventory_card"),
            egui::Sense::click(),
        );
        response
            .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), &label));
        let active = response.hovered() || response.has_focus();
        ui.painter().set(
            background,
            egui::Shape::rect_filled(
                response.rect,
                10,
                if active {
                    ui.visuals().widgets.hovered.bg_fill
                } else if matches!(state, "blocked" | "waiting") {
                    theme::series_card(ui, 1).fill
                } else {
                    ui.visuals().window_fill
                },
            ),
        );
        let card = response.rect;
        ui.painter().rect_filled(egui::Rect::from_min_size(
            card.left_top() + egui::vec2(1.0, 9.0),
            egui::vec2(3.0, (card.height() - 18.0).max(0.0))),
            2.0, theme::state_color(ui, state));
        if active {
            ui.painter().rect_stroke(
                response.rect,
                10,
                egui::Stroke::new(1.0, theme::accent(ui)),
                egui::StrokeKind::Inside,
            );
        }
        response
            .on_hover_cursor(egui::CursorIcon::PointingHand)
            .on_hover_text(tooltip)
    })
    .inner
}

fn completion_outcome(
    locale: crate::settings::Locale,
    completion: &Value,
) -> (&'static str, &'static str, Option<bool>) {
    match completion["complete"].as_bool() {
        Some(true) => (
            translations::text(locale, "Completion gate satisfied"),
            translations::text(locale, "The Hub reports passing evidence for the required criteria. Task status is managed separately."),
            Some(true),
        ),
        Some(false) => (
            translations::text(locale, "Completion gate not satisfied"),
            translations::text(locale, "Resolve the missing or stale evidence, then check verification again."),
            Some(false),
        ),
        None => (
            translations::text(locale, "Verification not reported"),
            translations::text(locale, "The response does not contain a valid completion result."),
            None,
        ),
    }
}

fn render_observed_list(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    value: &Value,
    empty: &str,
) {
    ui.label(theme::title(title, 14.0));
    let Some(items) = value.as_array() else {
        ui.small(translations::text(
            locale,
            "Not reported in the loaded task.",
        ));
        return;
    };
    if items.is_empty() {
        ui.small(empty);
        return;
    }
    for (index, item) in items.iter().take(64).enumerate() {
        ui.horizontal_top(|ui| {
            ui.add_sized(
                [22.0, 20.0],
                egui::Label::new(
                    egui::RichText::new(format!("{:02}", index + 1))
                        .size(11.0)
                        .color(theme::muted(ui)),
                ),
            );
            ui.add(
                egui::Label::new(
                    task_text(item, 4_000)
                        .unwrap_or_else(|| translations::text(locale, "Entry unavailable").into()),
                )
                .wrap(),
            );
        });
        ui.add_space(3.0);
    }
    if items.len() > 64 {
        ui.small(format!(
            "{} {} {}",
            translations::text(locale, "Showing 64 of"),
            items.len(),
            translations::text(
                locale,
                "entries. Technical data contains the full response."
            ),
        ));
    }
}

fn render_contract_entries(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    item_label: &str,
    items: &mut Vec<String>,
) {
    ui.push_id(title, |ui| {
        ui.label(theme::title(title, 13.0));
        let mut remove = None;
        for (index, entry) in items.iter_mut().enumerate() {
            ui.push_id(index, |ui| {
                let label = ui
                    .horizontal_wrapped(|ui| {
                        let label = ui.label(format!("{item_label} {}", index + 1));
                        if theme::quiet_button(ui, translations::text(locale, "Remove")).clicked() {
                            remove = Some(index);
                        }
                        label
                    })
                    .inner;
                ui.add(
                    egui::TextEdit::multiline(entry)
                        .desired_rows(2)
                        .desired_width(f32::INFINITY),
                )
                .labelled_by(label.id);
            });
        }
        if let Some(index) = remove {
            items.remove(index);
        }
        if theme::quiet_button(
            ui,
            &format!(
                "{} {}",
                translations::text(locale, "Add"),
                item_label.to_lowercase()
            ),
        )
        .clicked()
        {
            items.push(String::new());
        }
    });
}

impl Desktop {
    /// A recorded link is valid only in the project where it was displayed.
    pub(crate) fn open_linked_task(
        &mut self,
        ctx: &egui::Context,
        root: &str,
        scope_id: u64,
        task_id: &str,
    ) -> bool {
        self.open_linked_task_result(ctx, root, scope_id, task_id, TaskResultKind::Contract)
    }

    pub(crate) fn open_execution_history(&mut self, ctx: &egui::Context) -> bool {
        self.open_linked_task_result(ctx, &self.repo.clone(), self.scope_id, &self.entity.clone(), TaskResultKind::Events)
    }

    pub(crate) fn has_selected_task_result(&self) -> bool {
        self.is_task_result() && !self.repo.trim().is_empty()
            && TaskResultKind::from_label(&self.snapshot_view).is_some_and(|kind| {
                self.snapshot.as_ref().is_some_and(|value| kind.matches_task(value, &self.entity))
            })
    }

    /// Event streams may be opened from a selected task row or a successful
    /// create receipt before the task inspector has loaded its first result.
    /// Each accepted source is bound to this root and scope; a bare entity ID
    /// is never enough to authorize navigation.
    fn can_open_selected_task_events(&self) -> bool {
        if self.repo.trim().is_empty() || self.entity.trim().is_empty() {
            return false;
        }
        if self.has_selected_task_result() {
            return true;
        }
        let current_inventory_matches = self.current() == "Tasks"
            && self.snapshot_view == self.current()
            && self.response_error.is_none()
            && !self.current_read_is_pending()
            && self.snapshot.as_ref().is_some_and(|snapshot| {
                if snapshot["success"] != true {
                    return false;
                }
                let Some(table) = records::records("Tasks", snapshot) else {
                    return false;
                };
                let matches = table
                    .values
                    .iter()
                    .filter(|task| {
                        records::selection_id("Tasks", task) == Some(self.entity.as_str())
                            && task.get("root").is_none_or(|root| {
                                root.as_str() == Some(self.repo.as_str())
                            })
                    })
                    .count();
                matches == 1
            });
        let observed_contract_matches = self.current() == "Tasks"
            && self.task_contract_lists.as_ref().is_some_and(|lists| {
                lists.observed_task["task_id"].as_str() == Some(self.entity.as_str())
                    && lists.observed_task.is_object()
            });
        current_inventory_matches || observed_contract_matches
    }

    fn open_linked_task_result(
        &mut self,
        ctx: &egui::Context,
        root: &str,
        scope_id: u64,
        task_id: &str,
        kind: TaskResultKind,
    ) -> bool {
        if root != self.repo || scope_id != self.scope_id || root.trim().is_empty() {
            self.status = translations::text(self.locale, "This task link belongs to a previous project selection. Reload its source in the current project.").into();
            return false;
        }
        if !self.can_navigate() || task_id.trim().is_empty() || task_id != task_id.trim() {
            return false;
        }
        let (label, payload) = kind.request(root, task_id, 0);
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, root) {
            self.status = translations::text(self.locale, "{label} is still loading. The current section was kept; try again after it finishes.").replace("{label}", translations::text(self.locale, label));
            return false;
        }
        let target = if kind == TaskResultKind::Events { "Run history" } else { "Tasks" };
        let (page, view) = view_destination(target).expect("task view exists");
        if !self.navigate(page, view) || !self.select_task_target(task_id) {
            return false;
        }
        let before = self.next_request_id;
        // Exact task inspection does not inherit list search/status filters.
        self.open_task_result(ctx, kind, 0);
        self.next_request_id != before
    }

    /// Carry an explicitly chosen clean plan task into the execution chooser.
    /// Ordinary navigation continues to restore each view's independent drafts.
    pub(crate) fn choose_plan_execution_task(
        &mut self,
        ctx: &egui::Context,
        root: &str,
        scope_id: u64,
        draft: PlanDraft,
    ) -> bool {
        if root != self.repo || scope_id != self.scope_id || root.trim().is_empty() {
            self.status = translations::text(self.locale, "This plan selection belongs to a previous project. Reload the plan before linking an execution task.").into();
            return false;
        }
        if !self.can_navigate()
            || !matches!(self.current(), "Plans" | "Plan board")
            || draft.task_id.is_empty()
            || !draft.matches(&self.entity, &self.plan_task, &self.revision)
            || !draft.patch().is_empty()
            || !self.plan_draft.as_ref().is_some_and(|current| {
                current.matches(&draft.plan_id, &draft.task_id, &draft.revision)
                    && current.patch().is_empty()
            })
        {
            self.status = translations::text(self.locale, "Save or restore the selected plan task and load its current revision before linking an execution task.").into();
            return false;
        }
        let payload = request(
            "task_page",
            json!({
                "root": root, "offset":0, "limit":100,
                "status":"", "query":"", "include_counts":false
            }),
        );
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, root) {
            self.status = translations::text(
                self.locale,
                "The task list is still loading. Try choosing an execution task after it finishes.",
            )
            .into();
            return false;
        }
        let (page, view) = view_destination("Tasks").expect("task view exists");
        if !self.navigate(page, view) {
            return false;
        }
        if self.task_form_dirty() {
            self.status = translations::text(
                self.locale,
                "Save or discard your task draft before choosing an execution task for this plan.",
            )
            .into();
            self.shell.open_plan_editor = true;
            return false;
        }
        if self
            .plan_draft
            .as_ref()
            .is_some_and(|current| !current.patch().is_empty())
        {
            self.status = translations::text(
                self.locale,
                "Review your retained plan draft before choosing another plan task.",
            )
            .into();
            self.shell.drafts_open = true;
            return false;
        }
        if !self.select_task_target("") {
            return false;
        }
        self.plan_task = draft.task_id.clone();
        self.revision = draft.revision.clone();
        self.plan_draft = Some(draft);
        self.task_query.clear();
        self.task_status.clear();
        self.task_offset = 0;
        self.task_back.clear();
        self.task_limit = 100;
        self.filter.clear();
        self.clear_response();
        self.submit(ctx, "Tasks".into(), payload);
        true
    }

    fn plan_binding_blocker(&self, draft: &PlanDraft) -> Option<&'static str> {
        if !self.can_edit_context() {
            return Some("Resolve the open prompt before binding an execution task.");
        }
        if draft.revision.is_empty() || self.revision != draft.revision {
            return Some("Return to the plan task to reload its current revision before binding.");
        }
        if !draft.patch().is_empty() {
            return Some("Save or discard the plan task draft before binding.");
        }
        if self.task_form_dirty() {
            return Some(
                "Save or discard the execution task draft before binding its persisted contract.",
            );
        }

        let matches_saved_contract = !self.repo.trim().is_empty()
            && !self.entity.trim().is_empty()
            && !draft.task_id.is_empty()
            && draft.execution_graph().is_some_and(|graph| {
                self.task_contract_lists.as_ref().is_some_and(|lists| {
                    let task = &lists.observed_task;
                    task["task_id"].as_str() == Some(self.entity.as_str())
                        && task["context"]["session_id"]
                            .as_str()
                            .is_some_and(|session| !session.is_empty())
                        && task["contract"]["acceptance_criteria"]
                            == json!(draft.acceptance_criteria())
                        && task["contract"]["slo_profile"]["verified_execution"] == graph
                })
            });
        (!matches_saved_contract).then_some(
            "Load a saved task with a session, matching criteria and the same execution graph.",
        )
    }

    fn draft_execution_from_plan(&mut self, draft: &PlanDraft) -> bool {
        if self.repo.trim().is_empty()
            || !draft.patch().is_empty()
            || self.revision != draft.revision
            || self.task_form_dirty()
        {
            self.status = translations::text(self.locale, "Save or discard your task draft and reload the selected plan before preparing execution.").into();
            return false;
        }
        let Some(graph) = draft.execution_graph() else {
            self.status = translations::text(self.locale, "Add explicit evidence types to the plan's acceptance criteria before creating an execution task.").into();
            return false;
        };
        if !self.select_task_target("") {
            return false;
        }
        self.goal = draft.original["title"].as_str().unwrap_or_default().into();
        self.description = draft.original["description"]
            .as_str()
            .unwrap_or_default()
            .into();
        self.criteria = draft.acceptance_criteria().join("\n");
        self.task_slo = serde_json::to_string_pretty(&json!({"verified_execution":graph}))
            .expect("An observed JSON graph serializes");
        self.task_contract_lists = Some(TaskContractLists {
            observed_task: Value::Null,
            criteria: draft.acceptance_criteria().to_vec(),
            non_goals: Vec::new(),
            constraints: Vec::new(),
        });
        let timestamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        self.task_session = format!("desktop-plan-{}-{timestamp:x}", std::process::id());
        self.shell.open_plan_editor = true;
        self.status = translations::text(
            self.locale,
            "Execution draft prepared from the saved plan. Review it before creating the task.",
        )
        .into();
        true
    }

    /// Open the chosen row as a workspace instead of an auxiliary JSON dialog.
    /// The caller must select the exact task through `select_task_target` first.
    pub(crate) fn open_selected_task(&mut self, ctx: &egui::Context) {
        self.open_task_result(ctx, TaskResultKind::Contract, 0);
    }

    pub(crate) fn open_selected_task_run(&mut self, ctx: &egui::Context) {
        self.open_task_result(ctx, TaskResultKind::Events, 0);
    }

    fn open_live_task_events(&mut self, ctx: &egui::Context) {
        if !self.can_navigate() || !self.can_open_selected_task_events() {
            return;
        }
        let root = self.repo.clone();
        let scope_id = self.scope_id;
        let task_id = self.entity.clone();
        let stream = task_event_stream(&task_id);
        if let Some((page, view)) = view_destination("Agent event stream") {
            if self.navigate(page, view) {
                if self.repo != root || self.scope_id != scope_id {
                    self.status = translations::text(
                        self.locale,
                        "This task link belongs to a previous project selection. Reload its source in the current project.",
                    )
                    .into();
                    return;
                }
                // Destination navigation restores that page's cached entity.
                // Rebind to the task identity captured before navigating.
                self.entity = task_id;
                self.stream_id = stream;
                self.event_cursor = 0;
                self.auto_live = false;
                self.live_events.clear();
                self.refresh(ctx);
            }
        }
    }

    fn open_task_result(&mut self, ctx: &egui::Context, kind: TaskResultKind, after: i64) {
        if !self.can_edit_context() || self.repo.trim().is_empty() || self.entity.is_empty() {
            return;
        }
        let (label, payload) = kind.request(&self.repo, &self.entity, after);
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, &self.repo) {
            self.status = translations::text(self.locale, "{label} is still loading. The current section was kept; try again after it finishes.").replace("{label}", translations::text(self.locale, label));
            return;
        }
        // Rapidly changing sections cannot let a slower earlier read replace
        // the newly selected section. Pending writes keep their own receipts.
        advance_view_epoch(&mut self.view_id);
        self.clear_response();
        self.snapshot_view = label.into();
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
        if kind == TaskResultKind::Events {
            self.history_cursor = after;
        }
        self.submit(ctx, label.into(), payload);
    }

    fn observed_selected_task(&self) -> Option<Value> {
        let exact = |task: &&Value| task["task_id"].as_str() == Some(self.entity.as_str());
        self.snapshot
            .as_ref()
            .filter(|snapshot| snapshot["success"] == true)
            .and_then(|snapshot| snapshot.get("task"))
            .filter(exact)
            .or_else(|| {
                self.task_contract_lists
                    .as_ref()
                    .map(|lists| &lists.observed_task)
                    .filter(exact)
            })
            .or_else(|| {
                self.view_cache
                    .iter()
                    .rev()
                    .filter(|(scope, view, cached)| {
                        *scope == self.scope_id
                            && matches!(view.as_str(), "Tasks" | "Run history")
                            && cached.entity == self.entity
                    })
                    .find_map(|(_, _, cached)| {
                        cached
                            .task_form
                            .lists
                            .as_ref()
                            .map(|lists| &lists.observed_task)
                            .filter(exact)
                    })
            })
            .map(inspector::sanitized_record)
    }

    /// Draw readable task results in the main content area. The shell retains
    /// ownership of the technical-response toggle and surrounding page layout.
    pub(crate) fn render_task_result(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        if self.raw_view || !matches!(self.current(), "Tasks" | "Run history") {
            return false;
        }
        let Some(kind) = TaskResultKind::from_label(&self.snapshot_view) else {
            return false;
        };
        let snapshot = self.snapshot.clone();
        let task = self.observed_selected_task();
        let mut destination = None;
        let mut inspection = None;
        let mut back_to_list = false;
        let mut open_execution = false;
        let mut open_live_events = false;
        let compact = ctx.input(|input| input.content_rect().height() < 650.0);
        ui.scope(|ui| {
            ui.set_min_width(ui.available_width());
            if compact {
                ui.spacing_mut().button_padding.x = 8.0;
                ui.spacing_mut().item_spacing.x = 6.0;
            }
            let title = task.as_ref().map(|task| task_title(self.locale, task)).unwrap_or_else(|| {
                let label = translations::text(self.locale, "Selected task");
                match task_text(&json!(self.entity), 200) {
                    Some(id) => format!("{label} · {id}"),
                    None => label.into(),
                }
            });
            if compact {
                let compact_title = title.split_whitespace().collect::<Vec<_>>().join(" ");
                ui.horizontal(|ui| {
                    if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Back to task list"))).inner.clicked() {
                        back_to_list = true;
                    }
                    inspection = task_inspection_menu(ui, self.locale, self.can_navigate() && !self.entity.is_empty());
                    ui.add(egui::Label::new(theme::title(compact_title, 18.0))
                        .truncate()).on_hover_text(&title);
                });
            } else {
                ui.horizontal_wrapped(|ui| {
                    if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Back to task list"))).inner.clicked() {
                        back_to_list = true;
                    }
                    inspection = task_inspection_menu(ui, self.locale, self.can_navigate() && !self.entity.is_empty());
                });
                ui.add(egui::Label::new(theme::title(&title, 24.0)).wrap());
            }
            if let Some(task) = &task {
                ui.horizontal_wrapped(|ui| {
                    if let Some(status) = task_text(&task["status"], 80) {
                        // Keep the same concise context at compact heights.
                        if compact {
                            ui.label(task_reported_status_label(self.locale, &status))
                                .on_hover_text(task_state_tooltip(self.locale, &status));
                        } else {
                            let color = match status.as_str() {
                                "completed" | "done" => theme::status_color(ui, Some(true)),
                                "failed" => ui.visuals().error_fg_color,
                                "blocked" => ui.visuals().warn_fg_color,
                                "active" | "verifying" => theme::accent(ui),
                                _ => theme::muted(ui),
                            };
                            theme::badge(
                                ui,
                                &task_reported_status_label(self.locale, &status),
                                color,
                            )
                            .on_hover_text(task_state_tooltip(self.locale, &status));
                        }
                    }
                    if compact {
                        if kind != TaskResultKind::Contract {
                            ui.small(translations::text(self.locale, "Last loaded contract"));
                        }
                    } else {
                        if let Some(phase) = task_text(&task["checkpoint"]["phase"], 100) {
                            ui.small(format!("{}: {phase}", translations::text(self.locale, "Phase")));
                        }
                        if let Some(owner) = task_text(&task["owner"], 100) {
                            ui.small(format!("{}: {owner}", translations::text(self.locale, "Owner")));
                        }
                    }
                });
                if !compact && kind != TaskResultKind::Contract {
                    ui.small(translations::text(self.locale, "Task context is from its last loaded contract."));
                }
                if task["stale"] == true {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The task heartbeat has expired. Refresh its contract before relying on its execution status."));
                }
            } else {
                ui.small(translations::text(self.locale, "Open Contract to load this task's goal and current status."));
            }
            ui.add_space(if compact { 2.0 } else { 4.0 });
            let mut binding_blocker = None;
            ui.scope(|ui| {
                if compact {
                    ui.spacing_mut().button_padding.y = 2.0;
                    ui.spacing_mut().item_spacing.x = 3.0;
                    ui.spacing_mut().item_spacing.y = 3.0;
                }
                ui.horizontal_wrapped(|ui| {
                    for target in [TaskResultKind::Contract, TaskResultKind::Events, TaskResultKind::Verification] {
                        if ui.add_enabled_ui(self.can_edit_context() && !self.entity.is_empty(),
                            |ui| theme::tab(ui, target.ui_label(self.locale), kind == target)).inner.clicked() {
                            destination = Some(target);
                        }
                    }
                    if self.can_open_selected_task_events()
                        && ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Work Center"))).inner.clicked() {
                        open_execution = true;
                    }
                    if self.can_open_selected_task_events()
                        && ui.add_enabled_ui(self.can_navigate(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Live events"))).inner.clicked() {
                        open_live_events = true;
                    }
                });
                // Keep contract editing, plan binding and More actions together
                // on their own responsive row. A long first row used to push the
                // last control outside compact workspace bounds after adding Live events.
                ui.horizontal_wrapped(|ui| {
                    if kind == TaskResultKind::Contract && self.current() == "Tasks"
                        && ui.add_enabled_ui(self.can_edit_context() && !self.task_contract_revision.is_empty(),
                            |ui| theme::quiet_button(ui, translations::text(self.locale, if self.task_form_dirty() {
                                "Resume task draft"
                            } else {
                                "Edit contract"
                            }))).inner.clicked() {
                        self.shell.open_plan_editor = true;
                    }
                    if let Some(draft) = self.plan_draft.as_ref().filter(|draft| self.current() == "Tasks" && !draft.task_id.is_empty()).cloned() {
                        let title = task_text(&draft.original["title"], 240).unwrap_or_else(|| translations::text(self.locale, "Selected plan task").into());
                        let plan_title = task_text(&json!(draft.display_title(self.locale)), 160).unwrap_or_else(|| translations::text(self.locale, "Selected plan").into());
                        binding_blocker = self.plan_binding_blocker(&draft);
                        if ui.add_enabled_ui(binding_blocker.is_none(),
                            |ui| theme::quiet_button(ui, translations::text(self.locale, "Link to plan task"))).inner
                            .on_hover_text(format!("{plan_title} / {title}"))
                            .clicked() {
                            self.confirm(translations::text(self.locale, "Bind execution task"), plan_binding_request(&self.repo,
                                &draft.plan_id, &draft.task_id, &self.entity, &draft.revision));
                        }
                    }
                    if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "More actions"))).inner.clicked() {
                        self.shell.expanded_actions = true;
                    }
                });
            });
            if let Some(reason) = binding_blocker {
                ui.small(translations::text(self.locale, reason));
            }
        });
        if open_execution {
            self.open_execution_task(ctx);
            return true;
        }
        if open_live_events {
            self.open_live_task_events(ctx);
            return true;
        }
        if let Some(target) = inspection {
            self.open_task_observability(ctx, target);
            return true;
        }
        if back_to_list {
            let payload = self.task_inventory_request();
            let (key, mutating) = request_operation_key(&payload);
            if self.operation_conflicts_in_scope(&key, mutating, &self.repo) {
                self.status = translations::text(self.locale, "The task list is still loading. The current section was kept; try again after it finishes.").into();
                return true;
            }
            advance_view_epoch(&mut self.view_id);
            self.clear_response();
            self.submit(ctx, self.current().into(), payload);
            return true;
        }
        if let Some(destination) = destination {
            self.open_task_result(ctx, destination, 0);
            return true;
        }
        ui.add_space(if compact { 2.0 } else { 10.0 });
        let Some(snapshot) = snapshot else {
            if self.current_read_is_pending() {
                let loading = match kind {
                    TaskResultKind::Contract => {
                        translations::text(self.locale, "Loading contract…")
                    }
                    TaskResultKind::Events => {
                        translations::text(self.locale, "Loading run history…")
                    }
                    TaskResultKind::Verification => {
                        translations::text(self.locale, "Loading verification…")
                    }
                };
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(loading);
                });
            } else if self.response_error.is_none() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No result loaded"),
                    translations::text(self.locale, "Open a section to load the selected task."),
                );
            }
            return true;
        };
        if snapshot["success"] != true {
            inspector::render_record(ui, self.locale, "Task request", &snapshot);
            return true;
        }
        if !kind.matches_task(&snapshot, &self.entity) {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(self.locale, "This response does not identify the selected task. Reopen the section to load matching data."));
            return true;
        }
        match kind {
            TaskResultKind::Contract => {
                Self::render_task_contract_result(ui, self.locale, &snapshot["task"], &self.entity, compact)
            }
            TaskResultKind::Events => self.render_run_events(ui, ctx),
            TaskResultKind::Verification => self.render_completion_gate(ui, ctx),
        }
        true
    }

    fn render_task_contract_result(
        ui: &mut egui::Ui,
        locale: crate::settings::Locale,
        task: &Value,
        task_id: &str,
        compact: bool,
    ) {
        let task = inspector::sanitized_record(task);
        let next_step_card = if compact {
            egui::Frame::new()
                .fill(ui.visuals().window_fill)
                .corner_radius(9)
                .inner_margin(8)
        } else {
            theme::card(ui)
        };
        next_step_card.show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(theme::title(translations::text(locale, "Next step"), 17.0));
                if ui
                    .small_button(translations::text(locale, "Copy task ID"))
                    .clicked()
                {
                    ui.ctx().copy_text(task_id.to_owned());
                }
            });
            ui.add(
                egui::Label::new(
                    task_text(&task["checkpoint"]["next_action"], 4_000).unwrap_or_else(|| {
                        translations::text(locale, "No next step has been recorded yet.").into()
                    }),
                )
                .wrap(),
            );
            if task["checkpoint"]["blockers"]
                .as_array()
                .is_some_and(|items| !items.is_empty())
            {
                ui.add_space(6.0);
                theme::badge(
                    ui,
                    translations::text(locale, "Needs attention"),
                    ui.visuals().warn_fg_color,
                );
                render_observed_list(
                    ui,
                    locale,
                    translations::text(locale, "Recorded blockers"),
                    &task["checkpoint"]["blockers"],
                    translations::text(locale, "No blockers recorded."),
                );
            }
        });
        ui.add_space(10.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(locale, "Goal & acceptance"), 18.0));
            ui.add(egui::Label::new(task_text(&task["contract"]["goal"], 8_000)
                .unwrap_or_else(|| translations::text(locale, "Goal unavailable.").into())).wrap());
            if let Some(description) = task_text(&task["contract"]["description"], 8_000) {
                ui.add_space(4.0);
                ui.add(egui::Label::new(description).wrap());
            }
            ui.add_space(8.0);
            render_observed_list(ui, locale, translations::text(locale, "Acceptance criteria"), &task["contract"]["acceptance_criteria"],
                translations::text(locale, "No acceptance criteria were reported."));
            ui.add_space(6.0);
            ui.small(translations::text(locale, "Task status alone does not establish verification. Open Verification to inspect current completion evidence."));
        });
        ui.add_space(10.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(locale, "Scope & constraints"),
                translations::text(locale, "Boundaries recorded in this task contract."),
            );
            ui.horizontal_wrapped(|ui| {
                for (field, label) in [
                    ("scope", translations::text(locale, "Scope")),
                    ("risk_profile", translations::text(locale, "Risk profile")),
                ] {
                    if let Some(text) = task_text(&task["contract"][field], 100) {
                        theme::badge(ui, &format!("{label}: {text}"), theme::muted(ui));
                    }
                }
            });
            ui.add_space(6.0);
            render_observed_list(
                ui,
                locale,
                translations::text(locale, "Non-goals"),
                &task["contract"]["non_goals"],
                translations::text(locale, "None recorded."),
            );
            ui.add_space(6.0);
            render_observed_list(
                ui,
                locale,
                translations::text(locale, "Constraints"),
                &task["contract"]["constraints"],
                translations::text(locale, "None recorded."),
            );
        });
    }

    fn render_task_workflow(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.entity.is_empty() {
            ui.small(translations::text(self.locale, "Choose a task to review its contract, inspect verification evidence, or change its status."));
            return;
        }
        theme::card(ui).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Selected task"), translations::text(self.locale, "Review its contract, evidence and next action."));
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Inspect task contract"))).clicked() {
                    self.open_selected_task(ctx);
                }
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Check completion receipts"))).clicked() {
                    self.open_task_result(ctx, TaskResultKind::Verification, 0);
                }
            });
            ui.collapsing(translations::text(self.locale, "Change task status"), |ui| {
                let label = ui.label(translations::text(self.locale, "Reason for this change"));
                ui.add(egui::TextEdit::multiline(&mut self.reason).desired_rows(2)
                    .hint_text(translations::text(self.locale, "Describe what changed and why"))
                    .desired_width(f32::INFINITY)).labelled_by(label.id);
                let enabled = !self.repo.trim().is_empty() && !self.reason.trim().is_empty();
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(self.locale, "Move to"))
                        .selected_text(task_state_label(self.locale, &self.task_target))
                        .show_ui(ui, |ui| {
                        for state in ["active", "verifying", "blocked", "planned", "waiting", "cancelled", "abandoned"] {
                            ui.selectable_value(
                                &mut self.task_target,
                                state.into(),
                                task_state_label(self.locale, state),
                            );
                        }
                    });
                    if ui.add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Change status"))).clicked() {
                        self.confirm(translations::text(self.locale, "Transition"), request("task", json!({"root": self.repo, "id": self.entity,
                            "reason": self.reason, "status": self.task_target, "action": "transition", "confirmed": true})));
                    }
                });
                ui.small(translations::text(self.locale, "Completion requires the Hub to verify current evidence for every acceptance criterion."));
                ui.horizontal_wrapped(|ui| {
                    for (title, label, action) in [(translations::text(self.locale, "Complete"), translations::text(self.locale, "Complete verified task"), "complete"), (translations::text(self.locale, "Fail"), translations::text(self.locale, "Mark task as failed"), "fail")] {
                        if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                            self.confirm(translations::text(self.locale, title), request("task", json!({"root": self.repo, "id": self.entity,
                                "reason": self.reason, "action": action, "confirmed": true})));
                        }
                    }
                });
                if self.reason.trim().is_empty() { ui.small(translations::text(self.locale, "Enter a reason to enable a status change.")); }
            });
        });
    }

    fn render_run_events(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Run events")
            .cloned()
        else {
            return;
        };
        let events = snapshot["events"].as_array().cloned().unwrap_or_default();
        let next = snapshot["next_seq"].as_i64().filter(|n| *n > self.history_cursor);
        let more = snapshot["has_more"].as_bool();
        let mut load_after = None;
        let mut processes = false;
        ui.horizontal_wrapped(|ui| {
            ui.strong(translations::text(self.locale, "Run and verification events"));
            ui.small(format!("{} · {}", translations::text(self.locale, "On this page"), events.len()));
            if self.history_cursor > 0 && ui.add_enabled(
                self.can_edit_context(),
                egui::Button::new(translations::text(self.locale, "First event page")),
            ).clicked() {
                load_after = Some(0);
            }
            match more {
                Some(true) if next.is_some() => {
                    if ui.add_enabled(self.can_edit_context(),
                        egui::Button::new(translations::text(self.locale, "Next event page")),
                    ).clicked() {
                        load_after = next;
                    }
                }
                Some(true) => {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Cannot advance. Refresh the event history."));
                }
                None => { ui.small(translations::text(self.locale, "More events not reported")); }
                Some(false) => {}
            }
            processes = ui.add_enabled_ui(self.can_navigate(), |ui| {
                theme::quiet_button(ui, translations::text(self.locale, "Task processes"))
            }).inner.clicked();
        });
        if processes {
            self.open_task_observability(ctx, "Managed processes");
            return;
        }
        if let Some(after) = load_after {
            self.open_task_result(ctx, TaskResultKind::Events, after);
            return;
        }
        if snapshot["retention_gap_metadata_available"] != true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "History completeness is not established; retention metadata is unavailable.",
                ),
            );
        }
        if snapshot["cursor_reset"] == true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "The Hub reset the event cursor to retained history.",
                ),
            );
        }
        if events.iter().any(|event| {
            event_trace_id(event).is_none() && event_request_id(event).is_none()
        }) {
            ui.small(translations::text(
                self.locale,
                "Events without a trace or request link cannot open retained task input/output from this page.",
            ));
        }
        if let Some(gaps) = snapshot["gap_ranges"]
            .as_array()
            .filter(|gaps| !gaps.is_empty())
        {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                format!(
                    "{} {}",
                    gaps.len(),
                    translations::text(self.locale, "retention gap(s) reported in event history.")
                ),
            );
            for gap in gaps.iter().take(8) {
                if let (Some(from), Some(to)) = (gap["from_seq"].as_u64(), gap["to_seq"].as_u64()) {
                    ui.small(format!(
                        "{} {from}–{to}",
                        translations::text(self.locale, "Missing sequences")
                    ));
                }
            }
        }
        ui.add_space(8.0);
        if events.is_empty() {
            theme::empty_state(
                ui,
                translations::text(self.locale, "No retained events for this task stream."),
                translations::text(
                    self.locale,
                    "Refresh this section after the task records another event.",
                ),
            );
        }
        for (index, event) in events.iter().take(100).enumerate() {
            let kind = match event["kind"].as_str() {
                Some("task.created") => Some(translations::text(self.locale, "Task created").to_owned()),
                Some("task.checkpoint") => Some(translations::text(self.locale, "Checkpoint").to_owned()),
                _ => task_text(&event["kind"], 100),
            };
            let seq = event["seq"].as_u64();
            let outcome = match event["payload"]["success"].as_bool() {
                Some(true) => translations::text(self.locale, "Reported success"),
                Some(false) => translations::text(self.locale, "Reported failure"),
                None => translations::text(self.locale, "Outcome not reported"),
            };
            let trace_id = event_trace_id(event).map(str::to_owned);
            let request_id = event_request_id(event).map(str::to_owned);
            let mut open_trace = false;
            let mut open_request = false;
            ui.push_id(("task_event", index), |ui| theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    let label = kind.as_deref().unwrap_or_else(|| translations::text(self.locale, "Event"));
                    ui.strong(seq.map_or_else(|| label.to_string(), |n| format!("{label} · {n}")));
                    let color = if event["payload"]["success"] == false { ui.visuals().error_fg_color }
                        else { theme::status_color(ui, event["payload"]["success"].as_bool()) };
                    theme::badge(ui, outcome, color);
                });
                if let Some(summary) = event_result_summary(event) {
                    ui.label(summary);
                } else {
                    ui.small(translations::text(self.locale, "No safe concise summary available; structured or identifier-like content is hidden."));
                }
                if trace_id.is_some() || request_id.is_some() {
                    ui.horizontal_wrapped(|ui| {
                        if trace_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(self.locale, "Open linked trace")),
                                )
                                .clicked()
                        {
                            open_trace = true;
                        }
                        if request_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(self.locale, "Find trace for related request")),
                                )
                                .clicked()
                        {
                            open_request = true;
                        }
                    });
                }
            }));
            ui.add_space(6.0);
            if open_trace {
                if let Some(trace_id) = trace_id {
                    self.open_linked_trace(ctx, trace_id);
                    return;
                }
            }
            if open_request {
                if let Some(request_id) = request_id {
                    self.open_request_trace_search(ctx, request_id);
                    return;
                }
            }
        }
        if events.len() > 100 {
            ui.small(format!(
                "{} 100 {} {} {}",
                translations::text(self.locale, "Showing"),
                translations::text(self.locale, "of"),
                events.len(),
                translations::text(
                    self.locale,
                    "returned events. Technical data contains the full response."
                ),
            ));
        }
    }

    fn render_completion_gate(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(completion) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Completion gate")
            .and_then(|snapshot| snapshot.get("completion"))
            .cloned()
        else {
            return;
        };
        let completion = inspector::sanitized_record(&completion);
        let (label, explanation, complete) = completion_outcome(self.locale, &completion);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.heading(translations::text(self.locale, "Completion verification"));
            theme::badge(
                ui,
                label,
                if complete == Some(true) {
                    theme::status_color(ui, Some(true))
                } else {
                    ui.visuals().warn_fg_color
                },
            );
            ui.add(egui::Label::new(explanation).wrap());
            ui.add_space(6.0);
            ui.horizontal_wrapped(|ui| {
                for (key, label) in [
                    (
                        "satisfied_criteria",
                        translations::text(self.locale, "Satisfied"),
                    ),
                    (
                        "unsatisfied_criteria",
                        translations::text(self.locale, "Missing evidence"),
                    ),
                    (
                        "stale_criteria",
                        translations::text(self.locale, "Stale evidence"),
                    ),
                ] {
                    let count = completion[key]
                        .as_array()
                        .map(|items| items.len().to_string())
                        .unwrap_or_else(|| "—".into());
                    let color = match key {
                        "satisfied_criteria" => theme::status_color(ui, Some(true)),
                        "unsatisfied_criteria" => ui.visuals().error_fg_color,
                        _ => ui.visuals().warn_fg_color,
                    };
                    theme::badge(ui, &format!("{label}: {count}"), color);
                }
            });
            ui.small(translations::text(
                self.locale,
                "— means the count was not reported.",
            ));
        });
        ui.add_space(8.0);
        for (key, title) in [
            (
                "satisfied_criteria",
                translations::text(self.locale, "Satisfied criteria"),
            ),
            (
                "unsatisfied_criteria",
                translations::text(self.locale, "Unsatisfied criteria"),
            ),
            (
                "stale_criteria",
                translations::text(self.locale, "Stale criteria"),
            ),
        ] {
            if let Some(criteria) = completion[key].as_array().filter(|items| !items.is_empty()) {
                ui.push_id(("completion_criteria", key), |ui| {
                    theme::card(ui).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.small(format!(
                            "{} {}",
                            criteria.len(),
                            translations::text(self.locale, "recorded")
                        ));
                        render_observed_list(
                            ui,
                            self.locale,
                            translations::text(self.locale, title),
                            &completion[key],
                            translations::text(self.locale, "None reported."),
                        );
                    })
                });
                ui.add_space(8.0);
            }
        }
        let receipts = completion["receipts"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        ui.add_space(8.0);
        ui.heading(match completion["receipts"].as_array() {
            Some(receipts) => format!(
                "{} ({})",
                translations::text(self.locale, "Verification receipts"),
                receipts.len()
            ),
            None => translations::text(self.locale, "Verification receipts · details unavailable")
                .into(),
        });
        if receipts.is_empty() {
            ui.small(if completion["receipts"].is_array() {
                translations::text(self.locale, "No verification receipts were returned. Run the required checks through the execution workflow, then check verification again.")
            } else {
                translations::text(self.locale, "Receipt details were not reported in this response.")
            });
        }
        // A receipt is one observation. Several may refer to a single criterion.
        if receipts.len() > 1 {
            let mut counts = [0_u64; 3];
            for receipt in &receipts {
                let bucket = match receipt.get("passed").and_then(Value::as_bool) {
                    Some(true) => 0,
                    Some(false) => 1,
                    None => 2,
                };
                counts[bucket] += 1;
            }
            let parts = [
                (translations::text(self.locale, "Passing evidence"), counts[0], theme::status_color(ui, Some(true))),
                (translations::text(self.locale, "Evidence did not pass"), counts[1], ui.visuals().error_fg_color),
                (translations::text(self.locale, "Evidence outcome unavailable"), counts[2], theme::muted(ui)),
            ];
            let reported: Vec<_> = parts.into_iter().filter(|(_, n, _)| *n > 0).collect();
            let _ = theme::distribution(ui, &reported, false);
        }
        for (index, receipt) in receipts.iter().take(100).enumerate() {
            let trace_id = linked_trace(receipt)
                .or_else(|| receipt.get("details").and_then(linked_trace))
                .map(str::to_owned);
            let request_id = records::recovery_request_id(receipt)
                .or_else(|| {
                    receipt
                        .get("details")
                        .and_then(records::recovery_request_id)
                })
                .map(str::to_owned);
            let mut open_trace = false;
            let mut open_request = false;
            ui.push_id(("task_receipt", index), |ui| {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.strong(task_text(&receipt["criterion"], 4_000).unwrap_or_else(|| {
                        translations::text(self.locale, "Criterion unavailable").into()
                    }));
                    let outcome = receipt_outcome(self.locale, receipt);
                    let color = if receipt["passed"] == false {
                        ui.visuals().error_fg_color
                    } else {
                        theme::status_color(ui, receipt["passed"].as_bool())
                    };
                    theme::badge(ui, outcome, color);
                    if let Some(kind) = task_text(&receipt["evidence_type"], 100) {
                        ui.small(format!(
                            "{}: {}",
                            translations::text(self.locale, "Evidence"),
                            evidence_type_label(self.locale, &kind)
                        ))
                        .on_hover_text(evidence_type_tooltip(self.locale, &kind));
                    }
                    ui.horizontal_wrapped(|ui| {
                        if trace_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(
                                        self.locale,
                                        "Open verification trace",
                                    )),
                                )
                                .clicked()
                        {
                            open_trace = true;
                        }
                        if request_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(
                                        self.locale,
                                        "Find verification request",
                                    )),
                                )
                                .clicked()
                        {
                            open_request = true;
                        }
                        if trace_id.is_none() && request_id.is_none() {
                            ui.small(translations::text(
                                self.locale,
                                "No trace or request link is recorded for this receipt.",
                            ));
                        }
                    });
                })
            });
            ui.add_space(6.0);
            if open_trace {
                if let Some(trace_id) = trace_id {
                    self.open_linked_trace(ctx, trace_id);
                    return;
                }
            }
            if open_request {
                if let Some(request_id) = request_id {
                    self.open_request_trace_search(ctx, request_id);
                    return;
                }
            }
        }
        if receipts.len() > 100 {
            ui.small(format!(
                "{} 100 {} {} {}",
                translations::text(self.locale, "Showing"),
                translations::text(self.locale, "of"),
                receipts.len(),
                translations::text(
                    self.locale,
                    "receipts. Technical data contains the full response."
                ),
            ));
        }
    }

    fn task_composer_id(&self) -> egui::Id {
        egui::Id::unique(("task_contract_composer", self.scope_id, &self.entity))
    }

    pub(crate) fn task_inventory_request(&self) -> Value {
        let mut args = json!({
            "root":self.repo, "offset":self.task_offset, "limit":self.task_limit,
            "status":self.task_status, "query":self.task_query, "include_counts":false
        });
        if self.current() == "Run history" {
            args["history"] = Value::Bool(true);
        }
        request("task_page", args)
    }

    pub(crate) fn task_inventory_loading(&self) -> bool {
        let payload = self.task_inventory_request();
        let (key, mutating) = request_operation_key(&payload);
        self.inventory_prefetch_pending()
            || self.operation_conflicts_in_scope(&key, mutating, &self.repo)
    }

    /// Returns the original record so the caller keeps its exact scoped
    /// selection and request contract. Filtering and page counts stay with
    /// the inventory that supplied these rows.
    pub(crate) fn task_inventory_cards(
        ui: &mut egui::Ui,
        locale: crate::settings::Locale,
        records: &[&Value],
        can_select: bool,
    ) -> Option<Value> {
        let focus_id = task_inventory_focus_return_id(ui);
        let keyboard_focus_id = task_inventory_keyboard_focus_id(ui);
        let all_task_ids = records
            .iter()
            .filter_map(|task| records::selection_id("Tasks", task).map(str::to_owned))
            .collect::<Vec<_>>();
        let selectable_task_ids = if can_select {
            task_inventory_unique_ids(&all_task_ids)
        } else {
            Vec::new()
        };
        let tab_direction = task_inventory_tab_direction(ui);
        let mut keyboard_focus = ui
            .ctx()
            .data(|data| data.get_temp::<String>(keyboard_focus_id))
            .filter(|id| selectable_task_ids.iter().any(|candidate| candidate == id));
        if ui.input(|input| input.pointer.any_pressed()) {
            keyboard_focus = None;
            ui.ctx().data_mut(|data| {
                data.remove_temp::<String>(keyboard_focus_id);
            });
        }
        if let Some(reverse) = tab_direction {
            let current = keyboard_focus
                .as_ref()
                .and_then(|id| selectable_task_ids.iter().position(|candidate| candidate == id));
            let next = match (reverse, current) {
                (false, None) => Some(0),
                (false, Some(index)) if index + 1 < selectable_task_ids.len() => Some(index + 1),
                (true, None) => selectable_task_ids.len().checked_sub(1),
                (true, Some(index)) => index.checked_sub(1),
                _ => None,
            };
            keyboard_focus = next.and_then(|index| selectable_task_ids.get(index).cloned());
            ui.ctx().data_mut(|data| {
                if let Some(task_id) = keyboard_focus.as_ref() {
                    data.insert_temp(keyboard_focus_id, task_id.clone());
                } else {
                    data.remove_temp::<String>(keyboard_focus_id);
                }
            });
        }
        // Both views use the exact same recorded roster. Retain duplicates
        // in the sorted return-focus multiset, but do not extract it again.
        let mut visible_task_ids = all_task_ids;
        visible_task_ids.sort();
        let pending_focus = ui
            .ctx()
            .data(|data| data.get_temp::<TaskInventoryFocusReturn>(focus_id));
        let focus_target = pending_focus
            .as_ref()
            .and_then(|pending| task_inventory_return_target(pending, &visible_task_ids))
            .map(str::to_owned);
        if pending_focus.is_some() && focus_target.is_none() {
            ui.ctx().data_mut(|data| {
                data.remove_temp::<TaskInventoryFocusReturn>(focus_id);
            });
        }
        let fields: Vec<_> = records
            .iter()
            .map(|task| task_inventory_card_fields(task))
            .collect();
        let mut title_groups = std::collections::HashMap::<&str, Vec<usize>>::new();
        for (index, field) in fields.iter().enumerate() {
            title_groups
                .entry(field["goal"].as_str().unwrap_or("").trim())
                .or_default()
                .push(index);
        }
        let mut identity_labels = vec![None; fields.len()];
        for indexes in title_groups.values().filter(|indexes| indexes.len() > 1) {
            let ids = indexes.iter().map(|index| {
                fields[*index]["task_id"].as_str().filter(|id| !id.trim().is_empty())
            }).collect::<Vec<_>>();
            let fragments = task_identity_fragments(&ids);
            for (index, fragment) in indexes.iter().zip(fragments) {
                identity_labels[*index] = fragment.map(|fragment| {
                    format!("{} {fragment}", translations::text(locale, "ID"))
                });
            }
        }
        let mut selected = None;
        for (index, (task, field)) in records.iter().zip(&fields).enumerate() {
            let duplicate_label = identity_labels[index].clone();
            let item_id = records::selection_id("Tasks", task)
                .map(str::to_owned)
                .unwrap_or_else(|| format!("unidentified-row-{index}"));
            let response = ui
                .push_id(("task_inventory", item_id), |ui| {
                    task_inventory_card(ui, locale, task, field, duplicate_label, can_select)
                })
                .inner;
            let task_id = records::selection_id("Tasks", task);
            if tab_direction.is_some() && task_inventory_target_matches(keyboard_focus.as_deref(), task_id) {
                response.request_focus();
            }
            let keyboard_activated = task_inventory_target_matches(keyboard_focus.as_deref(), task_id)
                && (task_inventory_key_pressed(ui, egui::Key::Enter)
                    || task_inventory_key_pressed(ui, egui::Key::Space));
            if response.clicked() || keyboard_activated {
                if let Some(task_id) = records::selection_id("Tasks", task) {
                    ui.ctx().data_mut(|data| {
                        data.remove_temp::<String>(keyboard_focus_id);
                        data.insert_temp(
                            focus_id,
                            TaskInventoryFocusReturn {
                                task_id: task_id.to_owned(),
                                visible_task_ids: visible_task_ids.clone(),
                            },
                        );
                    });
                }
                selected = Some((*task).clone());
            }
            if task_inventory_target_matches(focus_target.as_deref(), task_id) {
                response.request_focus();
                ui.scroll_to_rect(response.rect, Some(egui::Align::Center));
                ui.ctx().data_mut(|data| {
                    data.remove_temp::<TaskInventoryFocusReturn>(focus_id);
                });
            }
            if index + 1 < records.len() {
                ui.add_space(3.0);
            }
        }
        selected
    }

    pub(crate) fn incident_result(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let Some(result) = self.snapshot.as_ref() else {
            return false;
        };
        let readback = self.snapshot_view == "Incident verification";
        let saved = [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ]
        .iter()
        .any(|locale| self.snapshot_view == translations::text(*locale, "Save reviewed incident"));
        if (!saved && !readback) || self.response_error.is_some() {
            return false;
        }
        let locale = self.locale;
        let tr = |key| translations::text(locale, key);
        // The results page can survive a locale change. Keep the readback
        // tied to the exact preview selection in the current repository scope.
        let mut verify = false;
        let confirmed = result["success"] == true && result["outcome_unknown"] != true;
        ui.horizontal_wrapped(|ui| {
            ui.strong(tr("Target project"));
            ui.add(
                egui::Label::new(egui::RichText::new(&self.repo).small().monospace()).wrap(),
            );
        });
        if readback {
            let record = verified_incident(result, &self.entity);
            if let Some(record) = record {
                let item = inspector::sanitized_record(record);
                let fields = [
                    ("error_class", "Error class"),
                    ("redacted_message", "Failure description"),
                    ("root_cause", "Root cause"),
                    ("verified_fix", "Verified fix"),
                ];
                ui.scope(|ui| {
                    ui.spacing_mut().item_spacing.y = 3.0;
                    ui.label(theme::title(tr("Incident found in the project"), 19.0));
                    ui.horizontal_wrapped(|ui| {
                        ui.label(
                            egui::RichText::new(incident_status_label(
                                locale,
                                incident_status(&item),
                            ))
                            .strong(),
                        );
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(&self.entity).small().monospace(),
                            )
                            .wrap(),
                        );
                    });
                    let width = ui.available_width().min(ui.clip_rect().width());
                    let compact = width < 500.0;
                    let label_width = (fields
                        .iter()
                        .map(|(_, label)| {
                            ui.painter()
                                .layout_no_wrap(
                                    tr(label).to_owned(),
                                    egui::TextStyle::Body.resolve(ui.style()),
                                    ui.visuals().text_color(),
                                )
                                .size()
                                .x
                        })
                        .fold(0.0_f32, f32::max)
                        + 12.0)
                        .min(width * 0.42);
                    for (key, label) in fields {
                        if let Some(value) = item[key].as_str().filter(|s| !s.trim().is_empty()) {
                            if compact {
                                ui.vertical(|ui| {
                                    ui.label(egui::RichText::new(tr(label)).small().strong());
                                    ui.add(egui::Label::new(value).wrap());
                                });
                            } else {
                                ui.with_layout(
                                    egui::Layout::left_to_right(egui::Align::Min),
                                    |ui| {
                                        ui.add_sized(
                                            [label_width, 0.0],
                                            egui::Label::new(
                                                egui::RichText::new(tr(label)).strong(),
                                            )
                                            .wrap()
                                            .halign(egui::Align::Min),
                                        );
                                        ui.add(
                                            egui::Label::new(value)
                                                .wrap()
                                                .halign(egui::Align::Min),
                                        );
                                    },
                                );
                            }
                        }
                    }
                });
            } else {
                ui.horizontal_wrapped(|ui| {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        tr("The returned list did not confirm this incident."),
                    );
                    if !self.entity.is_empty() {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(&self.entity).small().monospace(),
                            )
                            .wrap(),
                        );
                    }
                });
            }
        } else if confirmed && (result["saved"] == true || result["no_op"] == true) {
            let saved_status = tr(if result["no_op"] == true {
                "No changes were needed"
            } else {
                "Incident saved"
            });
            ui.horizontal_wrapped(|ui| {
                ui.label(egui::RichText::new(saved_status).strong());
                if !self.entity.is_empty() {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(&self.entity).small().monospace(),
                        )
                        .wrap(),
                    );
                    verify = ui
                        .add_enabled_ui(!self.current_read_is_pending(), |ui| {
                            theme::primary_button(ui, tr("Reload this incident"))
                        })
                        .inner
                        .clicked();
                }
            });
        } else {
            ui.horizontal_wrapped(|ui| {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    tr("The save was not confirmed. Check the incident list before retrying."),
                );
                if !self.entity.is_empty() {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(&self.entity).small().monospace(),
                        )
                        .wrap(),
                    );
                }
            });
        }
        let list = ui.button(tr("List incidents")).clicked();
        if verify {
            self.submit(
                ctx,
                "Incident verification".into(),
                request(
                    "incident_list",
                    json!({"root":self.repo,"status":"","limit":100}),
                ),
            );
        } else if list {
            ctx.data_mut(|data| data.insert_temp(self.incident_close_id(), true));
            self.clear_response();
            self.refresh(ctx);
        }
        true
    }

    fn incident_close_id(&self) -> egui::Id {
        egui::Id::unique(("incident_close", self.scope_id))
    }

    fn task_primary_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let dirty = self.task_form_dirty();
        let mut open_endpoint_analytics = false;
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled_ui(
                    self.can_edit_context() && (!dirty || self.entity.is_empty()),
                    |ui| theme::primary_button(ui, translations::text(self.locale, "New task")),
                )
                .inner
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    "Resume your current task draft to save or discard its edits first.",
                ))
                .clicked()
                && self.select_task_target("")
            {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
                self.shell.open_plan_editor = true;
            }
            if (dirty || !self.task_contract_revision.is_empty())
                && theme::quiet_button(
                    ui,
                    if dirty {
                        translations::text(self.locale, "Resume task draft")
                    } else {
                        translations::text(self.locale, "Edit selected task contract")
                    },
                )
                .clicked()
            {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
                self.shell.open_plan_editor = true;
            }
            if theme::quiet_button(ui, translations::text(self.locale, "Endpoint analytics"))
                .on_hover_text(translations::text(
                    self.locale,
                    "Review request and tool performance",
                ))
                .clicked()
            {
                open_endpoint_analytics = true;
            }
        });
        if open_endpoint_analytics {
            let (page, view) =
                view_destination("Endpoint analytics").expect("Endpoint analytics view exists");
            self.open_destination(ctx, page, view);
        }
        open_endpoint_analytics
    }

    fn render_task_editor_outcome(
        &mut self,
        ui: &mut egui::Ui,
        lists: &mut Option<TaskContractLists>,
    ) {
        let is_new_task = self.entity.trim().is_empty() && self.task_contract_revision.is_empty();
        let has_execution_graph = serde_json::from_str::<Value>(&self.task_slo)
            .ok()
            .is_some_and(|profile| profile.get("verified_execution").is_some());
        let label = ui.label(translations::text(self.locale, "Goal"));
        let label_id = label.id;
        label.on_hover_text(translations::text(
            self.locale,
            "What should be true when this task is finished?",
        ));
        ui.add(
            egui::TextEdit::multiline(&mut self.goal)
                .desired_rows(2)
                .hint_text(translations::text(
                    self.locale,
                    "Describe the result you want to achieve",
                ))
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label_id);
        ui.add_space(4.0);
        ui.separator();
        ui.add_space(4.0);
        if let Some(lists) = lists.as_mut() {
            render_contract_entries(
                ui,
                self.locale,
                translations::text(self.locale, "Acceptance criteria"),
                translations::text(self.locale, "Criterion"),
                &mut lists.criteria,
            );
            self.criteria = lists.criteria.join("\n");
        } else {
            let label = ui.label(translations::text(self.locale, "Acceptance criteria"));
            let label_id = label.id;
            label.on_hover_text(translations::text(
                self.locale,
                "Describe the checks that will prove the outcome is complete.",
            ));
            let editor_id = egui::Id::unique(("task_criteria_editor", &self.repo, &self.entity));
            let mut criteria_edit = egui::TextEdit::multiline(&mut self.criteria)
                .id(editor_id)
                .desired_rows(3)
                .hint_text(translations::text(
                    self.locale,
                    "Each line should be one observable, verifiable result",
                ))
                .desired_width(f32::INFINITY)
                .show(ui);
            let criteria_response = egui::Response::clone(&criteria_edit.response)
                .labelled_by(label_id);

            if is_new_task {
                let mut selected_prefix = None;
                let untyped_count = task_criteria_untyped_count(&self.criteria);
                let mut selected_evidence_type = None;
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "One criterion per line."))
                        .on_hover_text(translations::text(
                            self.locale,
                            "Choose an evidence type for each untyped line. Existing typed lines stay unchanged. An explicit execution graph in the SLO profile keeps its own evidence types.",
                        ));
                    if !has_execution_graph {
                        if untyped_count > 0 {
                            ui.small(
                                translations::text(self.locale, "Untyped criteria: {count}")
                                    .replace("{count}", &untyped_count.to_string()),
                            );
                            ui.menu_button(
                                translations::text(self.locale, "Apply type to untyped lines"),
                                |ui| {
                                    ui.small(translations::text(
                                        self.locale,
                                        "Choose one type. It applies only to untyped lines; existing typed lines stay unchanged.",
                                    ));
                                    ui.separator();
                                    for (evidence_type, _) in TASK_CRITERION_TYPES {
                                        if ui
                                            .button(evidence_type_label(self.locale, evidence_type))
                                            .clicked()
                                        {
                                            selected_evidence_type = Some(evidence_type);
                                            ui.close();
                                        }
                                    }
                                },
                            );
                        }
                        egui::ComboBox::from_id_salt((
                            "task_criterion_prefix",
                            &self.repo,
                            &self.entity,
                        ))
                        .selected_text(translations::text(self.locale, "Add criterion"))
                        .show_ui(ui, |ui| {
                            for (evidence_type, prefix) in TASK_CRITERION_TYPES {
                                ui.selectable_value(
                                    &mut selected_prefix,
                                    Some(prefix),
                                    evidence_type_label(self.locale, evidence_type),
                                );
                            }
                        });
                    }
                });
                let mut criteria_changed = false;
                if let Some(evidence_type) = selected_evidence_type {
                    self.criteria =
                        apply_task_criterion_type_to_untyped(&self.criteria, evidence_type);
                    criteria_changed = true;
                }
                if let Some(prefix) = selected_prefix {
                    append_task_criterion_prefix(&mut self.criteria, prefix);
                    criteria_changed = true;
                }
                if criteria_changed {
                    criteria_response.request_focus();
                    criteria_edit.state.cursor.set_char_range(Some(
                        egui::text::CCursorRange::one(egui::text::CCursor::new(
                            self.criteria.chars().count(),
                        )),
                    ));
                    criteria_edit.state.store(ui.ctx(), criteria_response.id);
                }
            }
        }
    }

    fn render_task_editor_context(
        &mut self,
        ui: &mut egui::Ui,
        lists: &mut Option<TaskContractLists>,
    ) {
        let disclosure_label = task_context_disclosure_label(
            self.locale,
            &self.task_scope,
            &self.task_risk,
        );
        egui::CollapsingHeader::new(disclosure_label)
            .id_salt(("task_editor_optional_fields", &self.repo, &self.entity))
            .default_open(false)
            .show(ui, |ui| {
                let label = ui.label(translations::text(self.locale, "Description"));
                ui.add(
                    egui::TextEdit::multiline(&mut self.description)
                        .desired_rows(3)
                        .hint_text(translations::text(
                            self.locale,
                            "Optional context, background or useful references",
                        ))
                        .desired_width(f32::INFINITY),
                )
                .labelled_by(label.id);
                ui.add_space(8.0);
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(self.locale, "Contract scope"))
                        .selected_text(translations::scope_label(self.locale, &self.task_scope))
                        .show_ui(ui, |ui| {
                            for scope in [
                                "task",
                                "session",
                                "repository",
                                "branch",
                                "worktree",
                                "clone",
                                "global",
                            ] {
                                ui.selectable_value(
                                    &mut self.task_scope,
                                    scope.into(),
                                    translations::scope_label(self.locale, scope),
                                );
                            }
                        });
                    egui::ComboBox::from_label(translations::text(self.locale, "Risk profile"))
                        .selected_text(translations::risk_profile_label(
                            self.locale,
                            &self.task_risk,
                        ))
                        .show_ui(ui, |ui| {
                            for risk in ["low", "normal", "high", "critical"] {
                                ui.selectable_value(
                                    &mut self.task_risk,
                                    risk.into(),
                                    translations::risk_profile_label(self.locale, risk),
                                );
                            }
                        });
                });
                ui.add_space(8.0);
                if let Some(lists) = lists.as_mut() {
                    render_contract_entries(
                        ui,
                        self.locale,
                        translations::text(self.locale, "Non-goals"),
                        translations::text(self.locale, "Non-goal"),
                        &mut lists.non_goals,
                    );
                    ui.add_space(8.0);
                    render_contract_entries(
                        ui,
                        self.locale,
                        translations::text(self.locale, "Constraints"),
                        translations::text(self.locale, "Constraint"),
                        &mut lists.constraints,
                    );
                    self.task_non_goals = lists.non_goals.join("\n");
                    self.task_constraints = lists.constraints.join("\n");
                } else {
                    let label = ui.label(translations::text(
                        self.locale,
                        "Non-goals (one per line)",
                    ));
                    ui.add(
                        egui::TextEdit::multiline(&mut self.task_non_goals)
                            .desired_rows(2)
                            .hint_text(translations::text(
                                self.locale,
                                "What is outside this task?",
                            ))
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id);
                    ui.add_space(8.0);
                    let label = ui.label(translations::text(
                        self.locale,
                        "Constraints (one per line)",
                    ));
                    ui.add(
                        egui::TextEdit::multiline(&mut self.task_constraints)
                            .desired_rows(2)
                            .hint_text(translations::text(
                                self.locale,
                                "Limits or conditions to respect",
                            ))
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id);
                }
                ui.add_space(12.0);
                ui.separator();
                ui.add_space(8.0);
                let label = ui.label(translations::text(
                    self.locale,
                    "Session ID (optional; required for plan binding)",
                ));
                ui.add(
                    egui::TextEdit::singleline(&mut self.task_session)
                        .desired_width(f32::INFINITY),
                )
                    .labelled_by(label.id);
                ui.add_space(8.0);
                let label = ui.label(translations::text(
                    self.locale,
                    "SLO profile (optional JSON object)",
                ));
                ui.add(
                    egui::TextEdit::multiline(&mut self.task_slo)
                        .desired_rows(2)
                        .desired_width(f32::INFINITY),
                )
                .labelled_by(label.id);
            });
    }

    pub(crate) fn task_editor_visible(&self, ctx: &egui::Context) -> bool {
        self.current() == "Tasks"
            && self.shell.expanded_actions
            && (self.shell.open_plan_editor
                || ctx.data_mut(|data| data.get_temp::<bool>(self.task_composer_id())).unwrap_or(false))
    }

    pub(crate) fn close_task_editor(&mut self, ctx: &egui::Context) {
        ctx.data_mut(|data| data.insert_temp(self.task_composer_id(), false));
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
    }

    fn task_editor_revising_contract(&self) -> bool {
        if self.entity.is_empty() || self.task_contract_revision.is_empty() {
            return false;
        }
        let revision = self.task_contract_revision.parse::<u64>().ok();
        let observed_contract = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Inspect task contract")
            .filter(|value| value["success"] == true)
            .and_then(|value| value.get("task"))
            .filter(|task| task["task_id"].as_str() == Some(self.entity.as_str()))
            .filter(|task| {
                task.pointer("/checkpoint/state_data/contract_revision")
                    .map(Value::as_u64)
                    .unwrap_or(Some(1))
                    == revision
            })
            .and_then(TaskContractLists::from_task)
            .is_some();
        self.task_contract_lists.is_some() || observed_contract
    }

    pub(crate) fn task_editor_header(&mut self, ui: &mut egui::Ui) {
        ui.horizontal_wrapped(|ui| {
            let revising_contract = self.task_editor_revising_contract();
            ui.label(theme::title(
                if revising_contract {
                    translations::text(self.locale, "Edit task contract")
                } else {
                    translations::text(self.locale, "New task")
                },
                24.0,
            ))
            .on_hover_text(if revising_contract {
                translations::text(self.locale, "Review the loaded contract. Saving creates a new revision and rechecks its evidence.")
            } else {
                translations::text(self.locale, "Start with the outcome. Add measurable checks, then any useful context.")
            });
            if theme::quiet_button(ui, translations::text(self.locale, "Close editor"))
                .on_hover_text(translations::text(self.locale, "Close without discarding changes · Esc"))
                .clicked()
            {
                self.close_task_editor(ui.ctx());
            }
            if self.task_form_dirty() {
                theme::badge(
                    ui,
                    translations::text(self.locale, "Unsaved draft"),
                    ui.visuals().warn_fg_color,
                );
            }
        });
    }

    fn render_task_editor(&mut self, ui: &mut egui::Ui) {
        let task_dirty = self.task_form_dirty();
        if self.shell.open_plan_editor {
            ui.scroll_to_cursor(Some(egui::Align::Min));
        }
        let observed_task = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Inspect task contract")
            .filter(|value| value["success"] == true)
            .and_then(|value| value.get("task"))
            .filter(|task| task["task_id"].as_str() == Some(self.entity.as_str()))
            .filter(|task| {
                task.pointer("/checkpoint/state_data/contract_revision")
                    .map(Value::as_u64)
                    .unwrap_or(Some(1))
                    == self.task_contract_revision.parse::<u64>().ok()
            });
        let mut lists = self
            .task_contract_lists
            .take()
            .or_else(|| observed_task.and_then(TaskContractLists::from_task));
        let revising_contract =
            !self.entity.is_empty() && !self.task_contract_revision.is_empty() && lists.is_some();
        let width = ui.available_width();
        if width >= 780.0 {
            let main_width = (width - 28.0) * 0.6;
            let context_width = width - main_width - 28.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 28.0;
                ui.allocate_ui_with_layout(
                    egui::vec2(main_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(main_width);
                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            self.render_task_editor_outcome(ui, &mut lists);
                        });
                    },
                );
                ui.allocate_ui_with_layout(
                    egui::vec2(context_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(context_width);
                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            self.render_task_editor_context(ui, &mut lists);
                        });
                    },
                );
            });
        } else {
            theme::card(ui).inner_margin(10).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                self.render_task_editor_outcome(ui, &mut lists);
            });
            ui.add_space(4.0);
            theme::card(ui).inner_margin(10).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                self.render_task_editor_context(ui, &mut lists);
            });
        }
        ui.add_space(4.0);
        ui.separator();
        ui.add_space(3.0);
        if revising_contract {
            let label = ui.label(translations::text(
                self.locale,
                "Reason for revising this contract",
            ));
            ui.add(
                egui::TextEdit::singleline(&mut self.reason)
                    .hint_text(translations::text(
                        self.locale,
                        "Explain what changed and why",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.add_space(8.0);
        }
        if let Some(error) = &self.task_form_error {
            ui.colored_label(ui.visuals().error_fg_color, error);
        }
        let mut create = false;
        let mut revise = false;
        let mut discard_draft = false;
        ui.horizontal_wrapped(|ui| {
            if revising_contract {
                revise = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty()
                            && !self.entity.trim().is_empty()
                            && !self.reason.trim().is_empty()
                            && !self.task_contract_revision.trim().is_empty(),
                        |ui| {
                            theme::primary_button(
                                ui,
                                translations::text(self.locale, "Revise selected task contract"),
                            )
                        },
                    )
                    .inner
                    .on_disabled_hover_text(translations::text(
                        self.locale,
                        "Add a reason for this revision before saving.",
                    ))
                    .clicked();
                create = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty() && !self.goal.trim().is_empty(),
                        |ui| {
                            theme::quiet_button(
                                ui,
                                translations::text(
                                    self.locale,
                                    "Create separate task from these fields",
                                ),
                            )
                        },
                    )
                    .inner
                    .clicked();
            } else {
                create = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty() && !self.goal.trim().is_empty(),
                        |ui| {
                            theme::primary_button(
                                ui,
                                translations::text(self.locale, "Create task"),
                            )
                        },
                    )
                    .inner
                    .on_disabled_hover_text(translations::text(
                        self.locale,
                        "Select a project and enter a goal to create the task.",
                    ))
                    .clicked();
            }
            if task_dirty
                && theme::quiet_button(ui, translations::text(self.locale, "Discard task draft"))
                    .clicked()
            {
                discard_draft = true;
            }
        });
        if create {
            match task_create_payload(TaskCreateInput {
                root: &self.repo,
                goal: &self.goal,
                criteria: &self.criteria,
                scope: &self.task_scope,
                risk_profile: &self.task_risk,
                description: &self.description,
                non_goals: &self.task_non_goals,
                constraints: &self.task_constraints,
                session_id: &self.task_session,
                slo_json: &self.task_slo,
            })
            .and_then(|mut payload| {
                if let Some(lists) = lists.as_ref() {
                    apply_task_contract_lists(&mut payload, &lists.values())?;
                }
                prepare_verified_task_creation(&mut payload)?;
                Ok(payload)
            }) {
                Ok(payload) => {
                    self.task_form_error = None;
                    self.confirm(translations::text(self.locale, "Create task"), payload);
                }
                Err(error) => self.task_form_error = Some(error),
            }
        }
        if revise {
            let lists = lists
                .as_ref()
                .expect("Revision requires the exact observed task draft");
            match task_revision_from_observed(
                TaskCreateInput {
                    root: &self.repo,
                    goal: &self.goal,
                    criteria: &self.criteria,
                    scope: &self.task_scope,
                    risk_profile: &self.task_risk,
                    description: &self.description,
                    non_goals: &self.task_non_goals,
                    constraints: &self.task_constraints,
                    session_id: &self.task_session,
                    slo_json: &self.task_slo,
                },
                &self.entity,
                &self.reason,
                &self.task_contract_revision,
                &lists.observed_task,
                &lists.values(),
            ) {
                Ok(payload) => {
                    self.task_form_error = None;
                    self.confirm(
                        translations::text(self.locale, "Revise selected task contract"),
                        payload,
                    );
                }
                Err(error) => self.task_form_error = Some(error),
            }
        }
        self.task_contract_lists = lists;
        if discard_draft {
            self.discard_task_form();
        }
    }

    pub(super) fn tasks(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Vision review" {
            ui.horizontal_wrapped(|ui| {
                for (local, label) in [(false, "Browser captures"), (true, "Local image")] {
                    if theme::tab(ui, translations::text(self.locale, label), self.vision_local == local).clicked()
                        && self.vision_local != local {
                        self.vision_local = local;
                        self.clear_vision_selection();
                        self.vision_page_cursor = None;
                        self.vision_cursor_back.clear();
                    }
                }
            });
            ui.separator();
            if self.vision_local {
                self.local_vision_form(ui, ctx);
            } else if let Some(bundle) = self.vision_selected_bundle.clone().filter(review_bundle_ready) {
                if theme::quiet_button(ui, translations::text(self.locale, "Back to saved captures")).clicked() {
                    self.vision_selected_bundle = None;
                } else {
                    let id = review_bundle_id(&bundle).expect("ready review bundle has a valid ID");
                    let title = bundle["title"].as_str().filter(|title| !title.trim().is_empty())
                        .unwrap_or(translations::text(self.locale, "Untitled capture"));
                    ui.strong(title).on_hover_text(id);
                    ui.small(["captured_at", "review_completeness", "privacy_mode"].iter()
                        .filter_map(|key| bundle[*key].as_str()).collect::<Vec<_>>().join(" · "));
                    self.vision_question(ui);
                    if ui.add_enabled_ui(!self.prompt.trim().is_empty(), |ui| {
                        theme::primary_button(ui, translations::text(self.locale, "Review saved capture"))
                    }).inner.clicked() {
                        self.confirm(
                            &format!("{} {title} ({id}) {}:\n{}", translations::text(self.locale, "Send saved capture"), translations::text(self.locale, "with prompt"), self.prompt),
                            request("vision_bundle_review", json!({
                                "artifact_id": id, "kind": "frontend-review-bundle", "review_ready": true,
                                "prompt": self.prompt, "confirmed": true,
                            })),
                        );
                    }
                }
            } else {
                if theme::start_panel(ui, 2,
                    translations::text(self.locale, "How to capture a browser page"),
                    translations::text(self.locale, "Open Browser Bridge, review the capture notice and any extra confirmation, then choose Capture page. Return here and refresh saved captures."),
                    translations::text(self.locale, "Refresh saved captures")).clicked()
                {
                    self.vision_page_cursor = None;
                    self.vision_cursor_back.clear();
                    self.clear_response();
                    self.snapshot_view = "Vision captures".into();
                    self.submit(
                        ctx,
                        "Vision captures".into(),
                        vision_artifact_list_request(None),
                    );
                }
                let page = self
                    .snapshot
                    .as_ref()
                    .filter(|value| self.snapshot_view == "Vision captures" && value["success"] == true)
                    .cloned();
                if let Some(page) = page {
                    let artifacts = page["artifacts"].as_array().cloned().unwrap_or_default();
                    if artifacts.is_empty() {
                        ui.label(translations::text(
                            self.locale,
                            "No saved captures on this page.",
                        ));
                    }
                    for artifact in artifacts {
                        let ready = review_bundle_ready(&artifact);
                        let title = artifact["title"].as_str().filter(|s| !s.trim().is_empty())
                            .unwrap_or(translations::text(self.locale, "Untitled capture"));
                        ui.separator();
                        let mut choose = false;
                        ui.horizontal_wrapped(|ui| {
                            choose = ui.add_enabled(ready, egui::Button::new(title).wrap())
                                .on_hover_text(review_bundle_id(&artifact).unwrap_or("—")).clicked();
                            let state = if ready { "Ready" } else { "Not ready" };
                            theme::badge(ui, translations::text(self.locale, state),
                                theme::status_color(ui, Some(ready)));
                            if let Some(time) = artifact["captured_at"].as_str() {
                                ui.small(time);
                            }
                        });
                        ui.horizontal_wrapped(|ui| {
                            for (key, label) in [("review_completeness", "Completeness"), ("privacy_mode", "Privacy")] {
                                if let Some(value) = artifact[key].as_str() {
                                    ui.small(format!("{} · {value}", translations::text(self.locale, label)));
                                }
                            }
                            if let Some(bytes) = artifact["size_bytes"].as_u64() {
                                ui.small(format!("{bytes} {}", translations::text(self.locale, "bytes")));
                            }
                            if let Some(mime) = artifact["mime_type"].as_str() {
                                ui.small(mime);
                            }
                        });
                        if choose {
                            self.vision_selected_bundle = Some(artifact);
                            break;
                        }
                    }
                    ui.horizontal_wrapped(|ui| {
                        if !self.vision_cursor_back.is_empty()
                            && ui.button(translations::text(self.locale, "Previous page")).clicked()
                        {
                            self.vision_page_cursor = self.vision_cursor_back.pop().flatten();
                            self.clear_response();
                            self.snapshot_view = "Vision captures".into();
                            self.submit(
                                ctx,
                                "Vision captures".into(),
                                vision_artifact_list_request(self.vision_page_cursor.clone()),
                            );
                        }
                        if let Some(cursor) = page
                            .get("next_cursor")
                            .filter(|cursor| !cursor.is_null())
                            .cloned()
                        {
                            if ui
                                .button(translations::text(self.locale, "Next page"))
                                .clicked()
                            {
                                self.vision_cursor_back
                                    .push(self.vision_page_cursor.clone());
                                self.vision_page_cursor = Some(cursor);
                                self.clear_response();
                                self.snapshot_view = "Vision captures".into();
                                self.submit(
                                    ctx,
                                    "Vision captures".into(),
                                    vision_artifact_list_request(self.vision_page_cursor.clone()),
                                );
                            }
                        }
                    });
                }
            }
            if self.snapshot_view == "Vision review" {
                if let Some(result) = self.snapshot.as_ref() {
                    ui.separator();
                    ui.heading(translations::text(self.locale, "Vision review outcome"));
                    if let Some(model) = result["model"].as_str() {
                        ui.small(model);
                    }
                    if result["success"] == false {
                        ui.colored_label(ui.visuals().error_fg_color, translations::text(self.locale, "Image review failed."));
                    }
                    let answer = ["review", "result", "output", "text", "answer"]
                        .iter().find_map(|key| result[*key].as_str().filter(|v| !v.trim().is_empty()));
                    if let Some(answer) = answer {
                        ui.add(egui::Label::new(answer).wrap().selectable(true));
                    } else {
                        ui.label(translations::text(self.locale, "No plain-text answer was returned."));
                    }
                    ui.collapsing(translations::text(self.locale, "Review details"), |ui| {
                        inspector::render_record(ui, self.locale, "Vision review", result);
                    });
                }
            }
            let request_id = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Vision review")
                .and_then(vision_request_id)
                .map(str::to_owned);
            if let Some(request_id) = request_id {
                if ui
                    .add_enabled(
                        self.can_edit_context(),
                        egui::Button::new(translations::text(
                            self.locale,
                            "Open related request trace",
                        )),
                    )
                    .clicked()
                {
                    self.open_request_trace_search(ctx, request_id);
                }
            }
            return;
        }
        if self.current() == "Memory" {
            let memory_draft_dirty = self.memory_record_dirty();
            let previous_scope = self.memory_scope.clone();
            let mut open_repository_knowledge = false;
            ui.horizontal_wrapped(|ui| {
                ui.add_enabled_ui(!memory_draft_dirty, |ui| {
                    let label = ui.label(translations::text(self.locale, "Memory scope"));
                    egui::ComboBox::from_id_salt("memory_scope")
                        .selected_text(translations::scope_label(self.locale, &self.memory_scope))
                        .show_ui(ui, |ui| {
                            for scope in [
                                "global",
                                "repository",
                                "clone",
                                "worktree",
                                "branch",
                                "task",
                                "session",
                            ] {
                                ui.selectable_value(
                                    &mut self.memory_scope,
                                    scope.into(),
                                    translations::scope_label(self.locale, scope),
                                );
                            }
                        })
                        .response
                        .labelled_by(label.id);
                });
                if self.memory_scope == "repository" {
                    ui.small(translations::text(self.locale, "Save project notes in Knowledge."));
                    open_repository_knowledge = ui
                        .button(translations::text(self.locale, "Open repository Knowledge"))
                        .clicked();
                }
            });
            if self.memory_scope == "global" {
                ui.small(translations::text(
                    self.locale,
                    "Global memory is shared. Check the scope before using its records.",
                ));
            }
            if open_repository_knowledge {
                let (page, view) = view_destination("Knowledge").expect("Knowledge view exists");
                if self.navigate(page, view) {
                    self.refresh(ctx);
                }
            }
            if previous_scope != self.memory_scope {
                if memory_draft_dirty {
                    self.memory_scope = previous_scope;
                } else {
                    advance_view_epoch(&mut self.view_id);
                    self.memory_scope_id.clear();
                    self.memory_record_id.clear();
                    self.clear_response();
                }
            }
            if matches!(self.memory_scope.as_str(), "task" | "session" | "clone" | "worktree" | "branch") {
                let label = ui.label(translations::text(self.locale, "Exact scope ID"));
                if ui
                    .add_enabled_ui(!memory_draft_dirty, |ui| {
                        ui.text_edit_singleline(&mut self.memory_scope_id).labelled_by(label.id)
                    })
                    .inner
                    .changed()
                {
                    advance_view_epoch(&mut self.view_id);
                    self.memory_record_id.clear();
                    self.clear_response();
                }
            }
            ui.horizontal_wrapped(|ui| {
                for key in ["search", "create", "manage"] {
                    let label = match key {
                        "search" => translations::text(self.locale, "Search"),
                        "create" => translations::text(self.locale, "Add"),
                        _ => translations::text(self.locale, "Manage"),
                    };
                    if theme::tab(ui, label, self.memory_panel_key(ctx) == key).clicked() {
                        self.set_memory_panel_key(ctx, key);
                    }
                }
            });
            let mode = self.memory_panel_key(ctx);
            let create_draft_dirty = !self.memory_key.trim().is_empty()
                || !self.memory_value.trim().is_empty();
            let reason_draft_dirty = !self.reason.trim().is_empty();
            match mode {
                "search" => {
                    if create_draft_dirty {
                        ui.horizontal_wrapped(|ui| {
                            ui.small(translations::text(self.locale, "A memory entry draft is saved in Add."));
                            if ui.small_button(translations::text(self.locale, "Open Add draft")).clicked() {
                                self.set_memory_panel_key(ctx, "create");
                            }
                        });
                    }
                    if reason_draft_dirty {
                        ui.horizontal_wrapped(|ui| {
                            ui.small(translations::text(self.locale, "A quarantine reason draft is saved in Manage."));
                            if ui.small_button(translations::text(self.locale, "Open Manage draft")).clicked() {
                                self.set_memory_panel_key(ctx, "manage");
                            }
                        });
                    }
                    let previous_query = self.memory_query.clone();
                    let mut search_requested = false;
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.strong(translations::text(self.locale, "Search query"));
                        let remaining = ui.available_size_before_wrap().x;
                        let field_width = if remaining >= 300.0 {
                            (remaining - 178.0).clamp(120.0, 620.0)
                        } else {
                            (remaining - 20.0).max(96.0)
                        };
                        let query = ui
                            .add(
                                egui::TextEdit::singleline(&mut self.memory_query)
                                    .hint_text(translations::text(self.locale, "Search memory…"))
                                    .min_size(egui::vec2(0.0, 30.0))
                                    .desired_width(field_width),
                            )
                            .labelled_by(label.id);
                        let enter = (query.has_focus() || query.lost_focus())
                            && ui.input(|input| input.key_pressed(egui::Key::Enter));
                        let search = theme::primary_button(ui, translations::text(self.locale, "Search memory"));
                        search_requested = enter || search.clicked();
                    });
                    let previous_key = self.memory_search_key.clone();
                    let previous_status = self.memory_status.clone();
                    let previous_limit = self.memory_limit;
                    let filtered = !self.memory_search_key.is_empty()
                        || !self.memory_status.is_empty() || self.memory_limit != 100;
                    let options = egui::CollapsingHeader::new(translations::text(self.locale, "More search options"))
                        .id_salt(("memory_search_options", self.scope_id))
                        .show(ui, |ui| {
                            ui.small(
                                translations::text(
                                    self.locale,
                                    "Search returns at most {limit} records; matching records outside this limit will not be shown.",
                                )
                                .replace("{limit}", &self.memory_limit.to_string()),
                            );
                            let label = ui.label(translations::text(self.locale, "Exact key"));
                            ui.text_edit_singleline(&mut self.memory_search_key).labelled_by(label.id);
                            egui::ComboBox::from_label(translations::text(self.locale, "Memory status"))
                                .selected_text(memory_status_label(self.locale, &self.memory_status))
                                .show_ui(ui, |ui| {
                                    for status in ["", "candidate", "active", "confirmed", "quarantined", "superseded", "rejected", "stale"] {
                                        ui.selectable_value(&mut self.memory_status, status.into(), memory_status_label(self.locale, status));
                                    }
                                });
                            let up_to = translations::text(self.locale, "up to");
                            egui::ComboBox::from_label(translations::text(self.locale, "Memory limit"))
                                .selected_text(format!("{up_to} {}", self.memory_limit))
                                .show_ui(ui, |ui| {
                                    for limit in [25, 50, 100] {
                                        ui.selectable_value(&mut self.memory_limit, limit, format!("{up_to} {limit}"));
                                    }
                                });
                            if ui.button(translations::text(self.locale, "Reset memory search")).clicked() {
                                self.memory_query.clear();
                                self.memory_search_key.clear();
                                self.memory_status.clear();
                                self.memory_limit = 100;
                                self.clear_response();
                            }
                        });
                    // Keep restrictive choices visible even with the options folded.
                    if filtered && options.body_response.is_none() {
                        ui.horizontal_wrapped(|ui| {
                            if !self.memory_search_key.is_empty() {
                                ui.add(egui::Label::new(format!("{} · {}",
                                    translations::text(self.locale, "Exact key"), self.memory_search_key)).wrap());
                            }
                            if !self.memory_status.is_empty() {
                                theme::badge(ui, memory_status_label(self.locale, &self.memory_status), theme::series_color(ui, 2));
                            }
                            if self.memory_limit != 100 {
                                ui.small(format!("{} {}", translations::text(self.locale, "up to"), self.memory_limit));
                            }
                            if ui.small_button(translations::text(self.locale, "Reset memory search")).clicked() {
                                self.memory_query.clear();
                                self.memory_search_key.clear();
                                self.memory_status.clear();
                                self.memory_limit = 100;
                            }
                        });
                    }
                    if previous_key != self.memory_search_key
                        || previous_status != self.memory_status
                        || previous_limit != self.memory_limit
                        || previous_query != self.memory_query
                    {
                        advance_view_epoch(&mut self.view_id);
                        self.clear_response();
                    }
                    if search_requested {
                        self.refresh(ctx);
                    }
                    if self.snapshot_view == "Memory"
                        && self.snapshot.as_ref().is_some_and(|snapshot| snapshot["success"] == true)
                    {
                        if let Some(records) = self.snapshot.as_ref().and_then(|snapshot| snapshot["records"].as_array()) {
                            if !records.is_empty() {
                                let label = translations::text(self.locale, "Loaded matches: {count}")
                                    .replace("{count}", &records.len().to_string());
                                theme::badge(ui, &label, theme::accent(ui));
                            }
                        }
                    }
                }
                "create" => {
                    if reason_draft_dirty {
                        ui.horizontal_wrapped(|ui| {
                            ui.small(translations::text(self.locale, "A quarantine reason draft is saved in Manage."));
                            if ui.small_button(translations::text(self.locale, "Open Manage draft")).clicked() {
                                self.set_memory_panel_key(ctx, "manage");
                            }
                        });
                    }
                    if create_draft_dirty
                        && ui.small_button(translations::text(self.locale, "Discard entry draft")).clicked()
                    {
                        self.memory_key.clear();
                        self.memory_value.clear();
                    }
                    egui::ComboBox::from_label(translations::text(self.locale, "Memory kind"))
                        .selected_text(translations::memory_kind_label(self.locale, &self.memory_kind))
                        .show_ui(ui, |ui| {
                            for kind in ["fact", "decision", "convention", "gotcha", "hypothesis", "assumption", "playbook", "capability_observation", "environment_capsule", "finding", "reusable_candidate", "contract_mapping", "rejected_approach", "unknown", "validation"] {
                                ui.selectable_value(&mut self.memory_kind, kind.into(), translations::memory_kind_label(self.locale, kind));
                            }
                        });
                    let label = ui.label(translations::text(self.locale, "New memory key"));
                    ui.text_edit_singleline(&mut self.memory_key).labelled_by(label.id);
                    let label = ui.label(translations::text(self.locale, "New memory value (text or JSON)"));
                    ui.text_edit_multiline(&mut self.memory_value).labelled_by(label.id);
                    if self.memory_scope == "worktree" {
                        ui.small(translations::text(self.locale, "Worktree mutations require an independently verified scope and are not supported here."));
                    }
                    if ui
                        .add_enabled(
                            memory_record_ready(&self.memory_scope, &self.repo, &self.memory_scope_id, &self.memory_key, &self.memory_value),
                            egui::Button::new(translations::text(self.locale, "Record memory")),
                        )
                        .clicked()
                    {
                        self.confirm(translations::text(self.locale, "Record memory"), request("memory_record", self.memory_args("memory_record")));
                    }
                }
                _ => {
                    if create_draft_dirty {
                        ui.horizontal_wrapped(|ui| {
                            ui.small(translations::text(self.locale, "A memory entry draft is saved in Add."));
                            if ui.small_button(translations::text(self.locale, "Open Add draft")).clicked() {
                                self.set_memory_panel_key(ctx, "create");
                            }
                        });
                    }
                    if reason_draft_dirty
                        && ui.small_button(translations::text(self.locale, "Discard quarantine draft")).clicked()
                    {
                        self.reason.clear();
                    }
                    let id_enabled = self.reason.trim().is_empty();
                    if self.memory_scope == "global" {
                        ui.small(translations::text(
                            self.locale,
                            "Compaction and global promotion are unavailable in memory management.",
                        ));
                    }
                    let label = ui.label(translations::text(self.locale, "Exact record ID (select a row or enter the ID)"));
                    if ui
                        .add_enabled_ui(id_enabled, |ui| ui.text_edit_singleline(&mut self.memory_record_id).labelled_by(label.id))
                        .inner
                        .changed()
                    {
                        self.clear_response();
                    }
                    let selected = !self.memory_record_id.trim().is_empty();
                    if ui.add_enabled(selected, egui::Button::new(translations::text(self.locale, "Load exact memory record"))).clicked() {
                        self.submit(ctx, "Memory detail".into(), request("memory_get", self.memory_args("memory_get")));
                    }
                    let label = ui.label(translations::text(self.locale, "Quarantine reason"));
                    ui.text_edit_multiline(&mut self.reason).labelled_by(label.id);
                    ui.horizontal_wrapped(|ui| {
                        let mutable = selected && !matches!(self.memory_scope.as_str(), "repository" | "worktree");
                        if ui.add_enabled(mutable && !self.reason.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Quarantine record"))).clicked() {
                            self.confirm(translations::text(self.locale, "Quarantine exact scoped memory record"), request("memory_quarantine", self.memory_args("memory_quarantine")));
                        }
                        if ui.add_enabled(mutable, egui::Button::new(translations::text(self.locale, "Delete memory record"))).clicked() {
                            self.confirm(translations::text(self.locale, "Delete exact scoped memory record"), request("memory_delete", self.memory_args("memory_delete")));
                        }
                    });
                    if self.memory_scope == "worktree" {
                        ui.small(translations::text(self.locale, "Worktree mutations require an independently verified scope and are not supported here."));
                    }
                }
            }
            return;
        }
        if self.current() == "Incidents" {
            let close = ctx
                .data_mut(|data| data.remove_temp::<bool>(self.incident_close_id()))
                .unwrap_or(false);
            let composer = egui::CollapsingHeader::new(translations::text(
                self.locale,
                "Record repository incident",
            ))
            .id_salt(("incident_composer", self.scope_id))
            .open(close.then_some(false))
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 4.0;
                let mut changed = false;
                let locale = self.locale;
                let tr = |key| translations::text(locale, key);
                ui.small(format!("{} · {}", tr("Target project"), self.repo));
                ui.horizontal_wrapped(|ui| {
                    let operation_label = ui.label(tr("Operation"));
                    egui::ComboBox::from_id_salt(("incident_operation", self.scope_id))
                        .selected_text(translations::incident_operation_label(
                            self.locale,
                            &self.incident_operation_class,
                        ))
                        .show_ui(ui, |ui| {
                            for operation in ["agent", "command", "tool", "mcp", "verification"] {
                                changed |= ui
                                    .selectable_value(
                                        &mut self.incident_operation_class,
                                        operation.into(),
                                        translations::incident_operation_label(
                                            self.locale,
                                            operation,
                                        ),
                                    )
                                    .changed();
                            }
                        })
                        .response
                        .labelled_by(operation_label.id);

                    let label = ui.label(tr("Error class *"));
                    changed |= ui
                        .add(
                            egui::TextEdit::singleline(&mut self.incident_error_class)
                                .desired_width(190.0)
                                .hint_text("RuntimeError"),
                        )
                        .labelled_by(label.id)
                        .changed();
                });
                let label = ui.label(tr("Failure description * · Omit secrets and raw logs"));
                changed |= ui
                    .add(
                        egui::TextEdit::multiline(&mut self.incident_message)
                                .desired_rows(2)
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id)
                    .changed();
                ui.horizontal_wrapped(|ui| {
                    changed |= ui
                        .checkbox(&mut self.incident_resolved, tr("Resolved"))
                        .changed();
                    changed |= incident_confidence_input(ui, self.locale, &mut self.incident_confidence);
                });
                let mut details = |ui: &mut egui::Ui| {
                    let mut field = |ui: &mut egui::Ui, key, value: &mut String| {
                        let label = ui.label(tr(key));
                        changed |= ui
                            .add(
                                egui::TextEdit::multiline(value)
                                    .desired_rows(1)
                                    .desired_width(f32::INFINITY),
                            )
                            .labelled_by(label.id)
                            .changed();
                    };
                    let fix = if self.incident_resolved {
                        "Verified fix *"
                    } else {
                        "Verified fix"
                    };
                    if ui.available_width() >= 500.0 {
                        ui.columns(2, |cols| {
                            field(&mut cols[0], "Root cause", &mut self.incident_root_cause);
                            field(&mut cols[1], fix, &mut self.incident_verified_fix);
                        });
                    } else {
                        field(ui, "Root cause", &mut self.incident_root_cause);
                        field(ui, fix, &mut self.incident_verified_fix);
                    }
                };
                details(ui);
                if changed {
                    self.clear_response();
                }
                let ready = !self.repo.trim().is_empty()
                    && !self.incident_error_class.trim().is_empty()
                    && !self.incident_message.trim().is_empty()
                    && (!self.incident_resolved || !self.incident_verified_fix.trim().is_empty());
                ui.horizontal_wrapped(|ui| {
                    if !ready {
                        ui.small(tr("Fill in the fields marked * to preview."));
                    }
                    if ui
                        .add_enabled(
                            ready,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Preview incident record",
                            )),
                        )
                        .clicked()
                    {
                        self.submit(
                            ctx,
                            "Incident preview".into(),
                            request(
                                "incident_record_preview",
                                json!({"root": self.repo, "incident": incident_record_args(
                                &self.incident_operation_class, &self.incident_error_class,
                                &self.incident_message, &self.incident_root_cause,
                                &self.incident_verified_fix, self.incident_resolved,
                                self.incident_confidence)}),
                            ),
                        );
                    }
                });
                let preview = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Incident preview")
                    .filter(|value| value["success"] == true);
                let preview_digest = preview
                    .and_then(|value| value["preview_digest"].as_str())
                    .filter(|digest| {
                        digest.len() == 64 && digest.bytes().all(|b| b.is_ascii_hexdigit())
                    })
                    .map(str::to_owned);
                let expected_revision = preview
                    .and_then(|value| value["expected_revision"].as_str())
                    .filter(|revision| {
                        revision.is_empty()
                            || revision.len() == 64
                                && revision.bytes().all(|b| b.is_ascii_hexdigit())
                    })
                    .map(str::to_owned);
                let Some(reviewed) = preview else {
                    return;
                };
                let id = reviewed["after"]["id"]
                    .as_str()
                    .filter(|id| !id.trim().is_empty());
                let writable = preview.is_some_and(|value| value["writable_mode"] == true);
                let valid = ready
                    && writable
                    && id.is_some()
                    && preview_digest.is_some()
                    && expected_revision.is_some();
                if !valid {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        tr(if writable {
                            "Incomplete preview. Review the fields and preview again."
                        } else {
                            "This project is read-only. The incident has not been saved."
                        }),
                    );
                }
                let save_clicked = ui.horizontal_wrapped(|ui| {
                    if let Some(id) = id {
                        ui.small(format!(
                            "{}: {id}",
                            translations::text(self.locale, "Reviewed incident ID")
                        ));
                    }
                    ui.add_enabled(
                        valid,
                        egui::Button::new(translations::text(
                            self.locale,
                            "Save reviewed incident",
                        )),
                    )
                    .clicked()
                }).inner;
                if save_clicked {
                    if let (Some(digest), Some(revision)) = (preview_digest, expected_revision) {
                        let operation_id = format!("incident_{}", &digest[..32]);
                        self.confirm(
                            translations::text(self.locale, "Save reviewed incident"),
                            request(
                                "incident_record_save",
                                json!({"root": self.repo, "incident": incident_record_args(
                                &self.incident_operation_class, &self.incident_error_class,
                                &self.incident_message, &self.incident_root_cause,
                                &self.incident_verified_fix, self.incident_resolved,
                                self.incident_confidence), "expected_revision": revision,
                                "preview_digest": digest, "operation_id": operation_id,
                                "confirmed": true}),
                            ),
                        );
                    }
                }
            });
            let editing = composer.body_returned.is_some();
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique(("incident_editing", self.scope_id)),
                    editing,
                )
            });
            if editing {
                return;
            }
            let has_project = !self.repo.trim().is_empty();
            let choose_project =
                translations::text(self.locale, "Choose a project to list or search incidents.");
            if has_project {
                let scope = format!(
                    "{} · {}",
                    translations::text(self.locale, "Project scope"),
                    self.repo
                );
                ui.horizontal(|ui| {
                    ui.add(
                        egui::Label::new(egui::RichText::new(&scope).small().monospace())
                            .truncate(),
                    )
                    .on_hover_text(&self.repo)
                    .widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Label,
                            ui.is_enabled(),
                            scope.as_str(),
                        )
                    });
                });
            } else {
                ui.small(choose_project);
            }
            ui.horizontal_wrapped(|ui| {
                let previous = self.incident_status.clone();
                let previous_limit = self.incident_limit;
                let status_value = incident_status_label(self.locale, &self.incident_status);
                let status_control = egui::ComboBox::from_id_salt(("incident_status", self.scope_id))
                    .selected_text(status_value)
                    .show_ui(ui, |ui| {
                        for status in ["", "unresolved", "resolved", "ignored"] {
                            ui.selectable_value(
                                &mut self.incident_status,
                                status.into(),
                                incident_status_label(self.locale, status),
                            );
                        }
                    });
                let status_name = translations::text(self.locale, "Incident status");
                status_control.response.widget_info(|| {
                    let mut info = egui::WidgetInfo::labeled(
                        egui::Role::ComboBox,
                        ui.is_enabled(),
                        status_name,
                    );
                    info.current_text_value = Some(status_value.to_owned());
                    info
                });
                let limit_control = egui::ComboBox::from_id_salt(("incident_limit", self.scope_id))
                    .selected_text(format!(
                        "{} {}",
                        translations::text(self.locale, "Limit"),
                        self.incident_limit
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(&mut self.incident_limit, limit, limit.to_string());
                        }
                    });
                let limit_name = translations::text(self.locale, "Incident limit");
                limit_control.response.widget_info(|| {
                    let mut info = egui::WidgetInfo::labeled(
                        egui::Role::ComboBox,
                        ui.is_enabled(),
                        limit_name,
                    );
                    info.current_text_value = Some(self.incident_limit.to_string());
                    info
                });
                if previous != self.incident_status || previous_limit != self.incident_limit {
                    self.clear_response();
                }
                if ui
                    .add_enabled(
                        has_project,
                        egui::Button::new(translations::text(self.locale, "List incidents")),
                    )
                    .on_disabled_hover_text(choose_project)
                    .clicked()
                {
                    self.refresh(ctx);
                }
                let knowledge_label = translations::text(self.locale, "Open repository Knowledge");
                let knowledge = ui
                    .button(translations::text(self.locale, "Knowledge"))
                    .on_hover_text(knowledge_label);
                knowledge.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Button,
                        ui.is_enabled(),
                        knowledge_label,
                    )
                });
                if knowledge.clicked() {
                    let (page, view) =
                        view_destination("Knowledge").expect("Knowledge view exists");
                    if self.navigate(page, view) {
                        self.refresh(ctx);
                    }
                }
            });
            egui::CollapsingHeader::new(translations::text(self.locale, "Search prior failures and lessons"))
                .id_salt(("incident_search", self.scope_id))
                .default_open(!self.incident_query.trim().is_empty())
                .show(ui, |ui| {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Search"));
                ui.text_edit_singleline(&mut self.incident_query)
                    .labelled_by(label.id);
                let search_button = ui.add_enabled(
                    has_project && !self.incident_query.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Search negative knowledge")),
                );
                let search_button = if has_project {
                    search_button
                } else {
                    search_button.on_disabled_hover_text(choose_project)
                };
                if search_button.clicked() {
                    self.submit(
                        ctx,
                        "Incidents".into(),
                        request(
                            "incident_find",
                            json!({"root": self.repo,
                        "query": self.incident_query, "limit": self.incident_limit}),
                        ),
                    );
                }
            });
            ui.small(translations::text(self.locale, "Search uses a separate server operation and is not constrained by the list status filter. Both results are bounded."));
            });
            return;
        }
        if self.current() == "Tasks" {
            let expanded_on_entry = self.shell.expanded_actions;
            if self.shell.open_plan_editor {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
            }
            // The caller selected its parent ScrollArea before drawing this frame.
            // Let it switch to the full workspace before scrolling the editor,
            // otherwise the compact filter panel retains the editor's offset.
            if self.shell.expanded_actions && !expanded_on_entry {
                return;
            }
            if self.task_editor_visible(ctx) {
                self.render_task_editor(ui);
                return;
            }
            if self.task_primary_actions(ui, ctx) {
                return;
            }
            // The editor needs its full-height parent on the next frame.
            if self.shell.expanded_actions && !expanded_on_entry {
                return;
            }
            ui.add_space(6.0);
        }
        let previous_status = self.task_status.clone();
        let previous_limit = self.task_limit;
        let mut query_changed = false;
        let mut search_requested = false;
        let mut local_filter_changed = false;
        let server_loading = self.task_inventory_loading();
        let search_id = egui::Id::unique(("task_inventory_search", self.scope_id, self.current()));
        ui.horizontal_wrapped(|ui| {
            let search_width = (ui.available_width() - 150.0).clamp(120.0, 240.0);
            let search_tooltip = if self.repo.trim().is_empty() {
                translations::text(self.locale, "Choose a project to search its tasks.").to_owned()
            } else {
                format!(
                    "{} {}",
                    translations::text(self.locale, "Search tasks in"),
                    self.repo
                )
            };
            let label = ui
                .label(translations::text(self.locale, "Search tasks"))
                .on_hover_text(search_tooltip);
            let search = ui
                .add_enabled(
                    !server_loading,
                    egui::TextEdit::singleline(&mut self.task_query)
                        .id(search_id)
                        .interactive(!server_loading)
                        .hint_text(translations::text(self.locale, "Goal, keyword or task ID…"))
                        .desired_width(search_width),
                )
                .labelled_by(label.id);
            query_changed = search.changed();
            if !self.raw_view
                && !server_loading
                && self.can_edit_context()
                && ui.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F))
            {
                search.request_focus();
            }
            search_requested = !server_loading
                && search.lost_focus()
                && ui.input(|input| input.key_pressed(egui::Key::Enter));
            search_requested |= ui
                .add_enabled(
                    !server_loading && !self.repo.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Search")),
                )
                .on_hover_text(translations::text(
                    self.locale,
                    "Search all tasks in this project · Enter",
                ))
                .clicked();
            ui.add_enabled_ui(!server_loading, |ui| {
                let state_label = ui.label(translations::text(self.locale, "State"));
                egui::ComboBox::from_id_salt("task_status_filter")
                    .width(112.0)
                    .selected_text(if self.task_status.is_empty() {
                        translations::text(self.locale, "All states").to_owned()
                    } else {
                        task_state_label(self.locale, &self.task_status)
                    })
                    .show_ui(ui, |ui| {
                        ui.add_enabled_ui(!server_loading, |ui| {
                            for state in [
                                "",
                                "draft",
                                "planned",
                                "active",
                                "verifying",
                                "completed",
                                "waiting",
                                "blocked",
                                "failed",
                                "cancelled",
                                "abandoned",
                            ] {
                                ui.selectable_value(
                                    &mut self.task_status,
                                    state.into(),
                                    if state.is_empty() {
                                        translations::text(self.locale, "All states").into()
                                    } else {
                                        task_state_label(self.locale, state)
                                    },
                                );
                            }
                        });
                    }).response.labelled_by(state_label.id);
            });
            ui.menu_button(
                if self.filter.is_empty() {
                    translations::text(self.locale, "More filters")
                } else {
                    translations::text(self.locale, "More filters (1)")
                },
                |ui| {
                    ui.set_min_width(260.0);
                    ui.label(theme::title(
                        translations::text(self.locale, "Loaded results"),
                        14.0,
                    ));
                    ui.small(translations::text(
                        self.locale,
                        "Narrow the tasks already loaded on this page.",
                    ));
                    let label = ui.label(translations::text(self.locale, "Filter loaded tasks"));
                    local_filter_changed |= ui
                        .add(
                            egui::TextEdit::singleline(&mut self.filter)
                                .hint_text(translations::text(self.locale, "Filter this page…"))
                                .desired_width(250.0),
                        )
                        .labelled_by(label.id)
                        .changed();
                    if !self.filter.is_empty()
                        && ui
                            .button(translations::text(self.locale, "Clear loaded filter"))
                            .clicked()
                    {
                        self.filter.clear();
                        local_filter_changed = true;
                    }
                    ui.separator();
                    ui.add_enabled_ui(!server_loading, |ui| {
                        egui::ComboBox::from_label(translations::text(
                            self.locale,
                            "Tasks per page",
                        ))
                        .selected_text(self.task_limit.to_string())
                        .show_ui(ui, |ui| {
                            ui.add_enabled_ui(!server_loading, |ui| {
                                for size in [25, 50, 100, 250] {
                                    ui.selectable_value(
                                        &mut self.task_limit,
                                        size,
                                        size.to_string(),
                                    );
                                }
                            });
                        });
                    });
                    ui.small(translations::text(
                        self.locale,
                        "Changing page size loads the first page again.",
                    ));
                },
            );
        });
        if (!self.task_query.is_empty() || !self.task_status.is_empty() || !self.filter.is_empty())
            && ui
                .add_enabled(
                    !server_loading,
                    egui::Button::new(translations::text(self.locale, "Reset task filters")),
                )
                .clicked()
        {
            search_requested = !self.task_query.is_empty() || !self.task_status.is_empty();
            self.task_query.clear();
            self.task_status.clear();
            self.filter.clear();
            local_filter_changed = true;
        }
        if local_filter_changed {
            self.refilter();
        }
        let server_filter_changed =
            previous_status != self.task_status || previous_limit != self.task_limit;
        if query_changed || server_filter_changed || search_requested {
            self.task_offset = 0;
            self.task_back.clear();
            self.clear_response();
        }
        if (search_requested || server_filter_changed) && !self.repo.trim().is_empty() {
            self.refresh(ctx);
        }
        let server_loading = self.task_inventory_loading();
        if server_loading {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.small(translations::text(
                    self.locale,
                    "Loading tasks… Search and paging resume when it finishes.",
                ));
            });
        }
        if self.repo.trim().is_empty() {
            ui.small(translations::text(
                self.locale,
                "Choose a project to search or create tasks.",
            ));
        }
        if !self.filter.is_empty() {
            ui.horizontal_wrapped(|ui| {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(format!(
                            "{}: {}",
                            translations::text(self.locale, "Loaded filter"),
                            self.filter
                        ))
                        .small()
                        .weak(),
                    )
                    .truncate(),
                )
                .on_hover_text(&self.filter);
                if ui
                    .small_button(translations::text(self.locale, "Clear loaded filter"))
                    .clicked()
                {
                    self.filter.clear();
                    self.refilter();
                }
            });
        }
        let next = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == self.current())
            .filter(|value| value["has_more"] == true)
            .and_then(|value| value["next_offset"].as_i64())
            .filter(|next| *next > self.task_offset);
        if next.is_some() || !self.task_back.is_empty() || self.task_offset > 0 {
            ui.horizontal_wrapped(|ui| {
                ui.small(format!(
                    "{} {}",
                    translations::text(self.locale, "Page"),
                    self.task_back.len() + 1
                ))
                .on_hover_text(format!(
                    "{} {} · {} {} {}",
                    translations::text(self.locale, "Server offset"),
                    self.task_offset,
                    translations::text(self.locale, "up to"),
                    self.task_limit,
                    translations::text(self.locale, "tasks per page")
                ));
                if ui
                    .add_enabled(
                        !server_loading && !self.task_back.is_empty(),
                        egui::Button::new(translations::text(self.locale, "Previous page")),
                    )
                    .clicked()
                {
                    self.task_offset = self.task_back.pop().expect("enabled only with history");
                    self.clear_response();
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        !server_loading
                            && !self.repo.trim().is_empty()
                            && next.is_some()
                            && self.task_back.len() < 500,
                        egui::Button::new(translations::text(self.locale, "Next page")),
                    )
                    .clicked()
                {
                    self.task_back.push(self.task_offset);
                    self.task_offset = next.expect("enabled only with advancing server cursor");
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
        }
        if self.snapshot_view == self.current()
            && self
                .snapshot
                .as_ref()
                .is_some_and(|value| value["query_truncated"] == true)
        {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Search is incomplete; refine the search or filters.",
                ),
            );
        }
        if self.current() == "Tasks" {
            let plan_binding = self
                .plan_draft
                .as_ref()
                .filter(|draft| !draft.task_id.is_empty())
                .map(|draft| {
                    (
                        draft.plan_id.clone(),
                        draft.task_id.clone(),
                        draft.revision.clone(),
                        self.plan_binding_blocker(draft),
                        draft
                            .original
                            .get("title")
                            .and_then(Value::as_str)
                            .unwrap_or("Plan task")
                            .to_owned(),
                    )
                });
            if let Some((plan_id, plan_task_id, revision, blocker, title)) = plan_binding {
                ui.group(|ui| {
                    ui.strong(translations::text(self.locale, "Selected plan task"));
                    ui.label(title);
                    ui.small(translations::text(self.locale, "Pick a task to link, or start a draft from this plan."));
                    ui.horizontal_wrapped(|ui| {
                        if let Some(draft) = self.plan_draft.as_ref().cloned() {
                            let can_start = self.can_edit_context()
                                && draft.execution_graph().is_some()
                                && draft.patch().is_empty()
                                && !self.task_form_dirty()
                                && self.revision == draft.revision;
                            let label = translations::text(self.locale, "Create execution task from this plan");
                            if ui.add_enabled_ui(can_start, |ui| {
                                if blocker.is_some() && can_start {
                                    theme::primary_button(ui, label)
                                } else {
                                    theme::quiet_button(ui, label)
                                }
                            }).inner.on_disabled_hover_text(translations::text(self.locale, "Save the plan with typed acceptance criteria and finish any open task draft first.")).clicked() {
                                self.draft_execution_from_plan(&draft);
                            }
                        }
                        if ui.add_enabled_ui(blocker.is_none(), |ui| {
                            let label = translations::text(self.locale, "Bind selected execution task");
                            if blocker.is_none() {
                                theme::primary_button(ui, label)
                            } else {
                                theme::quiet_button(ui, label)
                            }
                        }).inner.clicked() {
                            self.confirm(
                                translations::text(self.locale, "Bind execution task"),
                                plan_binding_request(&self.repo, &plan_id, &plan_task_id, &self.entity, &revision),
                            );
                        }
                    });
                    if let Some(reason) = blocker {
                        ui.small(translations::text(self.locale, reason));
                    }
                    if ui.add_enabled(self.can_navigate(), egui::Button::new(translations::text(self.locale, "Back to plan task"))).clicked() {
                        if let Some((page, view)) = view_destination("Plan board") {
                            if self.navigate(page, view) && self.select_plan_target(&plan_id,&plan_task_id,&revision) {
                                self.board_plan_filter = plan_id.clone();
                                self.submit(ctx, "Plan detail".into(), request("plan_detail",
                                    json!({"root": self.repo, "id": plan_id})));
                            }
                        }
                    }
                });
            }
            if self.current() != "Tasks" {
                return;
            }
            let mut open_run_history = false;
            let mut open_live_events = false;
            if !self.entity.trim().is_empty() {
                ui.horizontal_wrapped(|ui| {
                    open_run_history = ui
                        .add_enabled(
                            !self.repo.trim().is_empty(),
                            egui::Button::new(translations::text(
                                self.locale,
                                "Open selected task run history",
                            )),
                        )
                        .clicked();
                    if self.can_open_selected_task_events() {
                        open_live_events = ui
                            .add_enabled(
                                self.can_navigate(),
                                egui::Button::new(translations::text(self.locale, "Live events")),
                            )
                            .clicked();
                    }
                });
            }
            if open_run_history {
                self.open_task_result(ctx, TaskResultKind::Events, 0);
            } else if open_live_events {
                self.open_live_task_events(ctx);
            }
        }
        if self.current() == "Run history" {
            let width = ui.available_width().min(ui.clip_rect().right() - ui.cursor().left()).max(1.0);
            ui.add_sized(
                [width, 0.0],
                egui::Label::new(translations::text(self.locale, "Choose a task to see its recorded events, including runs from earlier revisions of this repository.")).wrap(),
            );
            ui.small(if self.entity.is_empty() {
                translations::text(self.locale, "No task selected.")
            } else {
                translations::text(self.locale, "Task selected from the list.")
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "After sequence"));
                ui.add(egui::DragValue::new(&mut self.history_cursor).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Inspect run events")),
                    )
                    .clicked()
                {
                    self.open_task_result(ctx, TaskResultKind::Events, self.history_cursor);
                }
            });
            return;
        }
        if self.shell.expanded_actions {
            self.render_task_workflow(ui, ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::super::{Completed, Desktop, RunningOperation};
    use super::{
        advance_view_epoch, apply_task_criterion_type_to_untyped, completion_outcome,
        event_request_id, event_result_summary, event_trace_id, local_image_pixels,
        memory_record_enabled, plan_binding_request, receipt_outcome,
        safe_event_summary, task_run_events_request, task_text, translations, TaskResultKind,
        task_criteria_untyped_count,
    };
    use eframe::egui;
    use serde_json::json;
    use std::sync::mpsc;

    #[test]
    fn task_inventory_cards_sanitize_only_the_fields_they_render() {
        let task = json!({
            "contract": {"goal": "Review parser"},
            "status": "active",
            "owner": "runtime",
            "updated_at": "2026-12-06T12:00:00Z",
            "checkpoint": {"next_action": "Review changes", "blockers": []},
            "large_result": {"access_key": "must stay outside the display record"}
        });

        let displayed = super::task_inventory_card_fields(&task);
        assert_eq!(displayed["goal"], "Review parser");
        assert_eq!(displayed["checkpoint"]["next_action"], "Review changes");
        assert!(displayed.get("large_result").is_none());

        let flat_next_action = json!({"next_action": "Continue task"});
        assert_eq!(
            super::task_inventory_card_fields(&flat_next_action)["next_action"],
            "Continue task"
        );

        let credential = json!({"goal": "Review parser", "owner": {"access_key": "secret"}});
        let displayed = super::task_inventory_card_fields(&credential);
        assert_eq!(displayed["owner"]["access_key"], "[redacted]");
    }

    #[test]
    fn task_status_labels_localize_known_values_and_keep_unknown_details() {
        use crate::settings::Locale;

        for (key, english, czech) in [
            ("active", "Active", "Aktivní"),
            ("verifying", "Verifying", "Ověřuje se"),
            ("blocked", "Blocked", "Blokováno"),
            ("planned", "Planned", "Naplánováno"),
            ("waiting", "Waiting", "Čeká"),
            ("cancelled", "Cancelled", "Zrušeno"),
            ("abandoned", "Abandoned", "Opuštěno"),
        ] {
            assert_eq!(super::task_state_label(Locale::English, key), english);
            assert_eq!(super::task_state_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::task_state_label(Locale::English, "in_progress"),
            "Unknown status"
        );
        assert_eq!(super::task_state_label(Locale::Czech, "active"), "Aktivní");
        assert_eq!(
            super::task_state_label(Locale::Czech, "vendor_state"),
            "Neznámý stav"
        );
        assert_eq!(
            super::task_state_tooltip(Locale::Czech, "vendor_state"),
            "Neznámý stav\nSurový stav: vendor_state"
        );
        assert_eq!(
            super::task_state_label(Locale::Czech, "completed"),
            "Dokončeno"
        );
    }

    #[test]
    fn memory_and_incident_status_labels_localize_without_changing_internal_keys() {
        use crate::settings::Locale;

        assert_eq!(
            super::memory_status_label(Locale::English, ""),
            "Any status"
        );
        assert_eq!(
            super::memory_status_label(Locale::Czech, ""),
            "Libovolný stav"
        );
        for (key, english, czech) in [
            ("candidate", "Candidate", "Návrh"),
            ("active", "Active", "Aktivní"),
            ("confirmed", "Confirmed", "Potvrzeno"),
            ("quarantined", "Quarantined", "V karanténě"),
            ("superseded", "Superseded", "Nahrazeno"),
            ("rejected", "Rejected", "Zamítnuto"),
            ("stale", "Stale", "Zastaralé"),
        ] {
            assert_eq!(super::memory_status_label(Locale::English, key), english);
            assert_eq!(super::memory_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::memory_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(
            super::memory_status_label(Locale::Czech, "future"),
            "Neznámé"
        );

        assert_eq!(
            super::incident_status_label(Locale::English, ""),
            "All states"
        );
        assert_eq!(
            super::incident_status_label(Locale::Czech, ""),
            "Všechny stavy"
        );
        for (key, english, czech) in [
            ("unresolved", "Unresolved", "Nevyřešeno"),
            ("resolved", "Resolved", "Vyřešeno"),
            ("ignored", "Ignored", "Ignorováno"),
        ] {
            assert_eq!(super::incident_status_label(Locale::English, key), english);
            assert_eq!(super::incident_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::incident_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(
            super::incident_status_label(Locale::Czech, "future"),
            "Neznámé"
        );
    }

    #[test]
    fn task_contract_filter_selection_and_open_menu_are_localized() {
        use crate::settings::Locale;

        let exercise = |locale: Locale, selected: &str, options: &[&str], risk: bool| {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "/project/a".into();
            app.entity = "task_a".into();
            if risk {
                app.task_risk = "high".into();
            } else {
                app.task_scope = "repository".into();
            }
            let mut lists: Option<super::TaskContractLists> = None;
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let mut frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 900.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_task_editor_context(ui, &mut lists),
                )
            };
            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let disclosure_label = super::task_context_disclosure_label(
                locale,
                &app.task_scope,
                &app.task_risk,
            );
            let disclosure_bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.value().or_else(|| node.label()) == Some(disclosure_label.as_str())
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing context disclosure: {disclosure_label}"));
            let disclosure_pos = egui::pos2(
                ((disclosure_bounds.x0 + disclosure_bounds.x1) / 2.0) as f32,
                ((disclosure_bounds.y0 + disclosure_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(disclosure_pos),
                        egui::Event::PointerButton {
                            pos: disclosure_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let selected_bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::ComboBox && node.value() == Some(selected)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing selected filter text: {selected}"));
            let pos = egui::pos2(
                ((selected_bounds.x0 + selected_bounds.x1) / 2.0) as f32,
                ((selected_bounds.y0 + selected_bounds.y1) / 2.0) as f32,
            );
            let mut open_labels = std::collections::BTreeSet::new();
            for pressed in [true, false] {
                let output = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
                if let Some(update) = output.platform_output.accesskit_update {
                    open_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                        node.label()
                            .or_else(|| node.value())
                            .filter(|text| !text.trim().is_empty())
                            .map(str::to_owned)
                    }));
                }
            }
            // egui can publish the popup's AccessKit nodes on the frame after
            // the click; retain the click updates and inspect one settled frame.
            let settled = frame(&mut app, vec![]);
            if let Some(update) = settled.platform_output.accesskit_update {
                open_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .filter(|text| !text.trim().is_empty())
                        .map(str::to_owned)
                }));
            }
            for option in options {
                assert!(
                    open_labels.contains(*option),
                    "Missing open menu option: {option}"
                );
            }

            app.repo = "/project/b".into();
            let other_project = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            assert!(
                !other_project.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some(selected)
                }),
                "Context disclosure state must not carry across projects"
            );
            app.repo = "/project/a".into();
            let same_project = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            assert!(same_project.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::ComboBox && node.value() == Some(selected)
            }), "The task's disclosure state should be retained when revisiting it");
            app.entity = "task_b".into();
            let other_task = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            assert!(
                !other_task.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some(selected)
                }),
                "Context disclosure state must not carry across tasks"
            );
            assert!(
                app.operations.is_empty(),
                "Opening a menu must not dispatch"
            );
        };

        for (locale, scope, scope_options, risk, risk_options) in [
            (
                Locale::English,
                "Repository",
                ["Task", "Session", "Global"],
                "High risk",
                ["Low risk", "Critical risk"],
            ),
            (
                Locale::Czech,
                "Repozitář",
                ["Úloha", "Relace", "Globální"],
                "Vysoké riziko",
                ["Nízké riziko", "Kritické riziko"],
            ),
        ] {
            exercise(locale, scope, &scope_options, false);
            exercise(locale, risk, &risk_options, true);
        }
    }

    #[test]
    fn task_detail_status_keeps_localized_copy_and_unknown_raw_value_in_tooltip() {
        use crate::settings::Locale;

        assert_eq!(
            super::task_reported_status_label(Locale::Czech, "completed"),
            "Nahlášený stav: Dokončeno"
        );
        assert_eq!(
            super::task_reported_status_label(Locale::Czech, "vendor_state"),
            "Nahlášený stav: Neznámý stav"
        );
        assert_eq!(
            super::task_state_tooltip(Locale::Czech, "vendor_state"),
            "Neznámý stav\nSurový stav: vendor_state"
        );
    }

    #[test]
    fn evidence_type_labels_localize_supported_values_and_keep_unknown_details() {
        use crate::settings::Locale;

        assert_eq!(
            super::evidence_type_label(Locale::English, "source_review"),
            "Source review"
        );
        assert_eq!(super::evidence_type_label(Locale::Czech, "test"), "Test");
        assert_eq!(
            super::evidence_type_label(Locale::Czech, "benchmark"),
            "Benchmark"
        );
        assert_eq!(
            super::evidence_type_label(Locale::Czech, "vendor_probe"),
            "Neznámý typ důkazu"
        );
        assert_eq!(
            super::evidence_type_tooltip(Locale::Czech, "vendor_probe"),
            "Neznámý typ důkazu\nSurový typ důkazu: vendor_probe"
        );
    }

    fn observed_task() -> serde_json::Value {
        json!({"task_id":"task_exact","status":"completed","owner":"Desktop team",
            "context":{"session_id":"desktop-session"},
            "contract":{"goal":"Finish the project workspace","description":"Preserve all supported actions.",
                "acceptance_criteria":["Review readable results","Keep exact task identity"],
                "non_goals":[],"constraints":[],"scope":"task","risk_profile":"normal",
                "slo_profile":{"verified_execution":binding_graph()}},
            "checkpoint":{"phase":"verification","next_action":"Review the current evidence",
                "blockers":["Missing installation evidence"],"state_data":{"contract_revision":1}}})
    }

    fn binding_graph() -> serde_json::Value {
        json!({"version":1,"profile":"custom","units":{
            "Review readable results":{"evidence_type":"source_review","depends_on":[],"dimension":"general","priority":0},
            "Keep exact task identity":{"evidence_type":"test","depends_on":["Review readable results"],"dimension":"general","priority":0}
        },"required_dimensions":[],"require_independent_critic":true})
    }

    fn workspace_app() -> Desktop {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root =
            std::path::PathBuf::from("/nonexistent-task-workspace-test-installation");
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.entity = "task_exact".into();
        app.snapshot_view = "Inspect task contract".into();
        app.snapshot = Some(json!({"success":true,"task":observed_task()}));
        app
    }

    fn binding_draft() -> crate::PlanDraft {
        crate::PlanDraft::from_response(&json!({"success":true,"file_revision":"plan_rev_exact",
            "plan":{"id":"plan_exact","title":"Desktop release","description":"Ship the application",
                "tasks":{"task_plan_exact":{"title":"Polish the workspace","description":"Keep exact scope",
                    "acceptance_criteria":["Review readable results","Keep exact task identity"],
                    "verified_execution":binding_graph()}}}}),
            "plan_exact", "task_plan_exact").unwrap()
    }

    fn select_binding_plan(app: &mut Desktop) {
        let (page, view) = crate::view_destination("Plan board").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "plan_exact".into();
        app.plan_task = "task_plan_exact".into();
        app.revision = "plan_rev_exact".into();
        app.plan_draft = Some(binding_draft());
    }

    #[test]
    fn compact_plan_execution_chooser_scrolls_to_the_named_task_card() {
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        let mut app = workspace_app();
        app.entity.clear();
        app.plan_task = "task_plan_exact".into();
        app.revision = "plan_rev_exact".into();
        app.plan_draft = Some(binding_draft());
        app.snapshot_view = "Tasks".into();
        app.snapshot = Some(json!({
            "success": true, "root": app.repo, "tasks": [observed_task()],
            "offset": 0, "limit": 25, "has_more": false
        }));
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0));
        let mut render = |events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(vec![]);
        render(vec![
            egui::Event::PointerMoved(egui::pos2(600.0, 420.0)),
            egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: egui::vec2(0.0, -800.0),
                phase: egui::TouchPhase::Move,
                source: egui::MouseWheelSource::Wheel,
                modifiers: egui::Modifiers::NONE,
            },
        ]);
        let result = render(vec![]);
        assert!(result.shapes.iter().any(|entry| {
            let egui::Shape::Text(text) = &entry.shape else {
                return false;
            };
            let bounds = text.galley.rect.translate(text.pos.to_vec2());
            text.galley.text() == "Finish the project workspace"
                && entry.clip_rect.contains_rect(bounds)
                && screen.contains_rect(bounds)
        }));
    }

    #[test]
    fn plan_execution_chooser_carries_exact_plan_and_revision_into_tasks() {
        let mut app = workspace_app();
        app.task_status = "completed".into();
        app.task_query = "an unrelated task".into();
        app.task_offset = 100;
        app.task_back = vec![0];
        select_binding_plan(&mut app);
        let scope = app.scope_id;
        assert!(app.choose_plan_execution_task(
            &eframe::egui::Context::default(),
            "/repo",
            scope,
            binding_draft()
        ));
        assert_eq!(app.current(), "Tasks");
        assert!(app.entity.is_empty());
        assert!(app.plan_draft.as_ref().unwrap().matches(
            "plan_exact",
            "task_plan_exact",
            "plan_rev_exact"
        ));
        assert_eq!(app.revision, "plan_rev_exact");
        assert_eq!(app.task_status, "");
        assert_eq!(app.task_query, "");
        assert_eq!(app.task_offset, 0);
        assert!(app.task_back.is_empty());
        assert!(
            app.pending.is_none(),
            "Choosing a candidate must not submit a binding mutation"
        );
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Tasks");
        assert!(app.select_task_target("task_exact"));
        assert!(app.load_task_contract(&observed_task()));
        assert_eq!(
            app.plan_binding_blocker(app.plan_draft.as_ref().unwrap()),
            None
        );
        app.revision.clear();
        assert!(
            app.plan_binding_blocker(app.plan_draft.as_ref().unwrap())
                .is_some(),
            "A failed revision-bound operation requires a fresh plan review"
        );
    }

    #[test]
    fn plan_execution_draft_preserves_exact_graph_and_waits_for_creation_review() {
        let mut app = workspace_app();
        let draft = binding_draft();
        app.revision = draft.revision.clone();
        assert!(app.draft_execution_from_plan(&draft));
        assert!(app.entity.is_empty());
        assert_eq!(app.goal, "Polish the workspace");
        assert!(app.task_session.starts_with("desktop-plan-"));
        let profile: serde_json::Value = serde_json::from_str(&app.task_slo).unwrap();
        assert_eq!(profile["verified_execution"], binding_graph());
        assert_eq!(
            app.task_contract_lists.as_ref().unwrap().criteria,
            draft.acceptance_criteria()
        );
        assert!(app.task_form_dirty());
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
        assert!(app.shell.open_plan_editor);
        let before = app.task_session.clone();
        assert!(!app.draft_execution_from_plan(&draft));
        assert_eq!(app.task_session, before, "Never replace an unsaved draft");
    }

    #[test]
    fn plan_binding_requires_matching_saved_graph_and_session() {
        let mut app = workspace_app();
        let draft = binding_draft();
        app.revision = draft.revision.clone();
        assert!(app.load_task_contract(&observed_task()));
        assert_eq!(app.plan_binding_blocker(&draft), None);
        app.task_contract_lists.as_mut().unwrap().observed_task["contract"]["slo_profile"]
            ["verified_execution"]["require_independent_critic"] = json!(false);
        assert!(app.plan_binding_blocker(&draft).is_some());
        app.task_contract_lists.as_mut().unwrap().observed_task = observed_task();
        app.task_contract_lists.as_mut().unwrap().observed_task["context"]["session_id"] =
            json!("");
        assert!(app.plan_binding_blocker(&draft).is_some());

        assert!(app.load_task_contract(&observed_task()));
        let saved_goal = app.goal.clone();
        app.goal = "Keep this unsaved execution goal".into();
        assert_eq!(
            app.plan_binding_blocker(&draft),
            Some("Save or discard the execution task draft before binding its persisted contract.")
        );
        assert_eq!(app.goal, "Keep this unsaved execution goal");

        app.goal = saved_goal;
        let mut edited = draft.clone();
        edited
            .edited
            .insert("title".into(), json!("Unsaved plan title"));
        assert_eq!(
            app.plan_binding_blocker(&edited),
            Some("Save or discard the plan task draft before binding.")
        );
        assert_eq!(edited.edited["title"], "Unsaved plan title");
    }

    #[test]
    fn plan_binding_controls_explain_stale_revision_and_respect_open_prompt() {
        use crate::settings::Locale;
        use eframe::egui;

        for locale in [Locale::English, Locale::Czech] {
            let mut app = workspace_app();
            app.locale = locale;
            let draft = binding_draft();
            app.revision = draft.revision.clone();
            app.plan_draft = Some(draft);
            assert!(app.load_task_contract(&observed_task()));

            for result_view in [true, false] {
                let action = if result_view {
                    "Link to plan task"
                } else {
                    "Bind selected execution task"
                };
                for (stale, prompt, expected_reason) in [
                    (false, false, None),
                    (
                        true,
                        false,
                        Some("Return to the plan task to reload its current revision before binding."),
                    ),
                    (
                        false,
                        true,
                        Some("Resolve the open prompt before binding an execution task."),
                    ),
                ] {
                    app.revision = if stale { "stale" } else { "plan_rev_exact" }.into();
                    app.installation_open = prompt;
                    let ctx = egui::Context::default();
                    ctx.enable_accesskit();
                    let output = crate::run_ui_frame(
                        &ctx,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(1100.0, 900.0),
                            )),
                            ..Default::default()
                        },
                        |ui| {
                            if result_view {
                                assert!(app.render_task_result(ui, &ctx));
                            } else {
                                app.tasks(ui, &ctx);
                            }
                        },
                    );
                    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                    let label = super::translations::text(locale, action);
                    let (_, button) = nodes
                        .iter()
                        .find(|(_, node)| node.label() == Some(label))
                        .expect("binding control is visible");
                    assert_eq!(button.is_disabled(), expected_reason.is_some());
                    if let Some(reason) = expected_reason {
                        let localized = super::translations::text(locale, reason);
                        if locale == Locale::Czech {
                            assert_ne!(localized, reason);
                        }
                        assert!(nodes.iter().any(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some(localized)
                        }), "missing accessible reason: {localized}");
                    }
                    assert!(app.pending.is_none());
                }
            }
        }
    }

    #[test]
    fn plan_execution_chooser_preserves_existing_new_and_selected_task_drafts() {
        for selected in ["", "task_already_edited"] {
            let mut app = workspace_app();
            app.entity = selected.into();
            app.goal = "Keep this unsaved execution goal".into();
            app.criteria = "Keep this criterion".into();
            select_binding_plan(&mut app);
            let scope = app.scope_id;
            assert!(!app.choose_plan_execution_task(
                &eframe::egui::Context::default(),
                "/repo",
                scope,
                binding_draft()
            ));
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.entity, selected);
            assert_eq!(app.goal, "Keep this unsaved execution goal");
            assert_eq!(app.criteria, "Keep this criterion");
            assert!(app.shell.open_plan_editor);
            assert!(app.operations.is_empty());
            assert!(app
                .view_cache
                .iter()
                .any(|(cached_scope, view, cached)| *cached_scope == scope
                    && view == "Plan board"
                    && cached
                        .plan_draft
                        .as_ref()
                        .is_some_and(|draft| draft.matches(
                            "plan_exact",
                            "task_plan_exact",
                            "plan_rev_exact"
                        ))));
        }
    }

    #[test]
    fn plan_execution_chooser_does_not_replace_a_retained_dirty_plan_draft() {
        let mut app = workspace_app();
        let mut retained = binding_draft();
        retained
            .edited
            .insert("title".into(), json!("Keep this retained plan edit"));
        app.plan_draft = Some(retained);
        select_binding_plan(&mut app);
        let scope = app.scope_id;
        assert!(!app.choose_plan_execution_task(
            &eframe::egui::Context::default(),
            "/repo",
            scope,
            binding_draft()
        ));
        assert_eq!(app.current(), "Tasks");
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Keep this retained plan edit"
        );
        assert!(app.shell.drafts_open);
        assert!(app.operations.is_empty());
        assert!(app.status.contains("retained plan draft"));
    }

    #[test]
    fn plan_execution_chooser_rejects_changed_project_or_reviewed_selection() {
        for changed in ["root", "scope", "revision", "dirty"] {
            let mut app = workspace_app();
            select_binding_plan(&mut app);
            let scope = app.scope_id;
            match changed {
                "root" => app.repo = "/another-project".into(),
                "scope" => app.scope_id += 1,
                "revision" => app.revision = "newer_revision".into(),
                "dirty" => {
                    app.plan_draft
                        .as_mut()
                        .unwrap()
                        .edited
                        .insert("title".into(), json!("Unsaved plan title"));
                }
                _ => unreachable!(),
            }
            assert!(
                !app.choose_plan_execution_task(
                    &eframe::egui::Context::default(),
                    "/repo",
                    scope,
                    binding_draft()
                ),
                "{changed}"
            );
            assert_eq!(app.current(), "Plan board");
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn linked_task_rejects_previous_project_scope_and_running_contract_conflict() {
        let ctx = eframe::egui::Context::default();
        for changed in ["root", "scope"] {
            let mut app = workspace_app();
            let scope = app.scope_id;
            if changed == "root" {
                app.repo = "/another-project".into();
            } else {
                app.reset_scope();
            }
            assert!(!app.open_linked_task(&ctx, "/repo", scope, "task_linked"));
            assert!(app.operations.is_empty());
        }
        let mut app = workspace_app();
        let (page, view) = crate::view_destination("Work orders").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "work_exact".into();
        let (_, payload) = TaskResultKind::Contract.request("/repo", "task_linked", 0);
        let (key, mutating) = crate::request_operation_key(&payload);
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key,
            conflict_scope: "/repo".into(),
            label: "Inspect task contract".into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        let scope = app.scope_id;
        assert!(!app.open_linked_task(&ctx, "/repo", scope, "task_linked"));
        assert_eq!(app.current(), "Work orders");
        assert_eq!(app.entity, "work_exact");
        assert_eq!(app.next_request_id, 0);
        assert!(app.status.contains("still loading"));
    }

    #[test]
    fn task_workspace_rejects_other_task_and_stream_results() {
        let contract = json!({"success":true,"task":observed_task()});
        assert!(TaskResultKind::Contract.matches_task(&contract, "task_exact"));
        assert!(!TaskResultKind::Contract.matches_task(&contract, "task_other"));
        assert!(!TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"complete":true}}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"task_id":"task_other","complete":true}}),
            "task_exact"
        ));
        assert!(TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"task_id":"task_exact","complete":false}}),
            "task_exact"
        ));
        assert!(TaskResultKind::Events.matches_task(
            &json!({"success":true,"events":[{"stream_id":"task:task_exact"}]}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Events.matches_task(
            &json!({"success":true,"events":[{"stream_id":"task:task_other"}]}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Events
            .matches_task(&json!({"success":true,"events":[{}]}), "task_exact"));
        assert!(
            TaskResultKind::Events.matches_task(&json!({"success":true,"events":[]}), "task_exact")
        );
        assert!(!TaskResultKind::Events
            .matches_task(&json!({"success":false,"events":[]}), "task_exact"));
    }

    #[test]
    fn completion_result_is_unknown_without_an_explicit_boolean() {
        for value in [
            json!({}),
            json!({"status":"completed"}),
            json!({"complete":"true"}),
        ] {
            assert_eq!(
                completion_outcome(crate::settings::Locale::English, &value).2,
                None
            );
        }
        assert_eq!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":true})).2,
            Some(true)
        );
        assert_eq!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":false})).2,
            Some(false)
        );
        assert!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":true}))
                .1
                .contains("status is managed separately")
        );
    }

    #[test]
    fn task_context_uses_exact_identity_within_current_project_cache() {
        let mut app = workspace_app();
        assert!(app.load_task_contract(&observed_task()));
        let (page, view) = crate::view_destination("Run history").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "task_exact".into();
        assert_eq!(
            app.observed_selected_task().unwrap()["contract"]["goal"],
            "Finish the project workspace"
        );
        app.entity = "task_other".into();
        assert!(app.observed_selected_task().is_none());
        app.entity = "task_exact".into();
        app.scope_id += 1;
        assert!(app.observed_selected_task().is_none());
    }

    #[test]
    fn conflicting_task_section_read_keeps_visible_result_and_response_fence() {
        let mut app = workspace_app();
        app.view_id = 2;
        app.snapshot_view = "Completion gate".into();
        app.snapshot =
            Some(json!({"success":true,"completion":{"task_id":"task_exact","complete":false}}));
        let current = app.snapshot.clone();
        let mut senders = Vec::new();
        for (id, kind, epoch) in [
            (1, TaskResultKind::Contract, 1),
            (2, TaskResultKind::Verification, 2),
        ] {
            let (label, payload) = kind.request(&app.repo, &app.entity, 0);
            let (key, mutating) = crate::request_operation_key(&payload);
            let (sender, receiver) = mpsc::channel();
            app.operations.push(RunningOperation {
                request_id: id,
                scope_id: app.scope_id,
                key,
                conflict_scope: app.repo.clone(),
                label: label.into(),
                mutating,
                lifecycle_restart: false,
                receiver,
            });
            app.operation_views.insert(id, epoch);
            senders.push(sender);
        }
        app.next_request_id = 2;
        app.open_selected_task(&eframe::egui::Context::default());
        assert_eq!(
            app.view_id, 2,
            "Rejected duplicate must not fence the useful response"
        );
        assert_eq!(
            app.snapshot, current,
            "Rejected duplicate must not clear the current section"
        );
        assert_eq!(app.next_request_id, 2, "No duplicate dispatch");
        assert!(app.status.contains("current section was kept"));

        senders[1]
            .send(Completed {
                request_id: 2,
                scope_id: app.scope_id,
                view_id: 2,
                label: "Completion gate".into(),
                result: Ok(current.clone().unwrap()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert_eq!(app.snapshot, current);
        senders[0]
            .send(Completed {
                request_id: 1,
                scope_id: app.scope_id,
                view_id: 1,
                label: "Inspect task contract".into(),
                result: Ok(json!({"success":true,"task":observed_task()})),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert_eq!(
            app.snapshot, current,
            "Older contract response stays out of the verification section"
        );
        assert!(app.background_results.contains_key(&1));
    }

    #[test]
    fn task_workspace_exposes_goal_next_step_and_navigation_without_technical_ids() {
        let mut app = workspace_app();
        let ctx = eframe::egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            eframe::egui::RawInput {
                screen_rect: Some(eframe::egui::Rect::from_min_size(
                    eframe::egui::Pos2::ZERO,
                    eframe::egui::vec2(760.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| assert!(app.render_task_result(ui, &ctx)),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for required in [
            "Finish the project workspace",
            "Reported status: Completed",
            "Copy task ID",
            "Next step",
            "Review the current evidence",
            "Missing installation evidence",
            "Acceptance criteria",
            "Contract",
            "Run history",
            "Verification",
            "Back to task list",
        ] {
            assert!(
                labels.contains(&required),
                "Missing visible task workspace text: {required}"
            );
        }
        assert!(!labels.contains(&"Completion gate satisfied"));
        assert!(!labels.iter().any(|label| label.contains("task_exact")));
    }

    #[test]
    fn verification_keeps_task_context_and_navigation_visible_while_loading() {
        let mut app = workspace_app();
        assert!(app.load_task_contract(&observed_task()));
        app.snapshot = None;
        app.snapshot_view = "Completion gate".into();
        let (sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "test:task_gate".into(),
            conflict_scope: app.repo.clone(),
            label: "Completion gate".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.operation_views.insert(1, app.view_id);
        app.latest_view_read = Some((app.scope_id, app.view_id, 1));
        let labels = workspace_labels(&mut app);
        for required in [
            "Finish the project workspace",
            "Back to task list",
            "Contract",
            "Verification",
            "Loading verification…",
        ] {
            assert!(labels.iter().any(|label| label == required), "{required}");
        }
        sender
            .send(Completed {
                request_id: 1,
                scope_id: app.scope_id,
                view_id: app.view_id,
                label: "Completion gate".into(),
                result: Err("Example verification failure".into()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert!(app.response_error.is_some());
        let labels = workspace_labels(&mut app);
        assert!(labels
            .iter()
            .any(|label| label == "Finish the project workspace"));
        assert!(labels.iter().any(|label| label == "Verification"));
        assert!(!labels.iter().any(|label| label == "Loading verification…"));
    }

    #[test]
    fn compact_task_workspace_keeps_results_visible_and_more_actions_reachable() {
        let mut app = workspace_app();
        let mut task = observed_task();
        task["contract"]["goal"] = json!("Finish a readable workspace with every important action\nPreserve exact task context and verification\nKeep the result visible in a compact window".repeat(3));
        assert!(app.load_task_contract(&task));
        app.snapshot = Some(json!({"success":true,"task":task}));
        let ctx = eframe::egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                eframe::egui::RawInput {
                    screen_rect: Some(eframe::egui::Rect::from_min_size(
                        eframe::egui::Pos2::ZERO,
                        eframe::egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    // Match the content width after navigation and outer margins.
                    ui.set_width(520.0);
                    assert!(app.render_task_result(ui, &ctx));
                },
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let bounds = |label: &str| {
            nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        for label in [
            "Back to task list",
            "Contract",
            "Run history",
            "Verification",
            "Work Center",
            "Live events",
            "Edit contract",
            "More actions",
        ] {
            let bounds = bounds(label);
            assert!(
                bounds.y1 < 155.0 && bounds.x1 <= 520.0,
                "{label} must remain inside the compact header, got {bounds:?}"
            );
        }
        assert!(
            bounds("Next step").y0 < 185.0,
            "The task body needs useful vertical space"
        );
        assert!(!nodes
            .iter()
            .any(|(_, node)| node.label().or_else(|| node.value()) == Some("TASK WORKSPACE")));
        let action = bounds("More actions");
        let pos = eframe::egui::pos2(
            ((action.x0 + action.x1) / 2.0) as f32,
            ((action.y0 + action.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    eframe::egui::Event::PointerMoved(pos),
                    eframe::egui::Event::PointerButton {
                        pos,
                        button: eframe::egui::PointerButton::Primary,
                        pressed,
                        modifiers: eframe::egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert!(
            app.shell.expanded_actions,
            "More actions must open the full controls workspace"
        );

        app.shell.expanded_actions = false;
        app.snapshot_view = "Run events".into();
        app.snapshot = Some(json!({"success":true,"events":[],"next_seq":0,"has_more":false}));
        let output = frame(&mut app, vec![]);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        for label in ["Reported status: Completed", "Last loaded contract"] {
            assert!(
                nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(label)),
                "Compact context must retain {label}"
            );
        }
    }

    #[test]
    fn task_workspace_text_is_redacted_and_unicode_bounded() {
        for text in [
            "password=secret-value",
            "Authorization: Bearer secret-value",
            "--token secret-value",
        ] {
            assert!(!task_text(&json!(text), 4_000)
                .unwrap()
                .contains("secret-value"));
        }
        assert_eq!(
            task_text(&json!("Žluťoučký kůň"), 4).unwrap(),
            "Žluť… [display shortened]"
        );
        assert_eq!(task_text(&json!(null), 4), None);
    }

    #[test]
    fn task_criterion_type_changes_only_untyped_nonempty_lines() {
        let criteria = "Find forest_growth 5678\r\ntest: Run focused test\r\n\r\nbenchmark: Compare 3m baseline";
        assert_eq!(task_criteria_untyped_count(criteria), 1);
        assert_eq!(
            apply_task_criterion_type_to_untyped(criteria, "source_review"),
            "source_review: Find forest_growth 5678\r\ntest: Run focused test\r\n\r\nbenchmark: Compare 3m baseline"
        );
        assert_eq!(
            task_criteria_untyped_count(&apply_task_criterion_type_to_untyped(
                criteria,
                "source_review"
            )),
            0
        );
        assert_eq!(apply_task_criterion_type_to_untyped(criteria, "unknown"), criteria);
    }

    #[test]
    fn task_editor_applies_evidence_type_only_after_explicit_choice() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        app.repo = "/synthetic/project".into();
        app.goal = "Review forest growth record".into();
        app.criteria = "Find forest_growth 5678\ntest: Keep this test criterion\n\nbenchmark: Keep this benchmark criterion".into();
        let original = app.criteria.clone();
        let mut lists = None;
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let mut frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_task_editor_outcome(ui, &mut lists),
            )
        };
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Untyped criteria: 1")
        }));
        assert_eq!(app.criteria, original);

        let apply_bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Apply type to untyped lines")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let apply_pos = egui::pos2(
            ((apply_bounds.x0 + apply_bounds.x1) / 2.0) as f32,
            ((apply_bounds.y0 + apply_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(apply_pos),
                    egui::Event::PointerButton {
                        pos: apply_pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let menu = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let source_review_bounds = menu
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some("Source review"))
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let source_review_pos = egui::pos2(
            ((source_review_bounds.x0 + source_review_bounds.x1) / 2.0) as f32,
            ((source_review_bounds.y0 + source_review_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(source_review_pos),
                    egui::Event::PointerButton {
                        pos: source_review_pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(
            app.criteria,
            "source_review: Find forest_growth 5678\ntest: Keep this test criterion\n\nbenchmark: Keep this benchmark criterion"
        );
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn task_editor_type_picker_appends_criterion_and_places_unicode_cursor_at_end() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        app.repo = "/synthetic/project".into();
        app.goal = "Ověřit parser".into();
        app.criteria = "Ověřit žluťoučký kůň".into();
        let mut lists = None;
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let mut frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_task_editor_outcome(ui, &mut lists),
            )
        };
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && node.value().or_else(|| node.label()) == Some("Přidat kritérium")
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.value().or_else(|| node.label()) == Some("Jedno kritérium na řádek.")
        }));
        let selector_bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::ComboBox
                    && node.value().or_else(|| node.label()) == Some("Přidat kritérium")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let selector_pos = egui::pos2(
            ((selector_bounds.x0 + selector_bounds.x1) / 2.0) as f32,
            ((selector_bounds.y0 + selector_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(selector_pos),
                    egui::Event::PointerButton {
                        pos: selector_pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let menu = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let option_bounds = menu
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some("Test"))
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let option_pos = egui::pos2(
            ((option_bounds.x0 + option_bounds.x1) / 2.0) as f32,
            ((option_bounds.y0 + option_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(option_pos),
                    egui::Event::PointerButton {
                        pos: option_pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let _ = frame(&mut app, vec![]);
        assert_eq!(app.criteria, "Ověřit žluťoučký kůň\ntest: ");
        let editor_id = egui::Id::unique(("task_criteria_editor", &app.repo, &app.entity));
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(editor_id));
        let cursor = egui::text_edit::TextEditState::load(&ctx, editor_id)
            .unwrap()
            .cursor
            .char_range()
            .unwrap();
        let end = app.criteria.chars().count();
        assert_eq!(cursor.primary.index, egui::text::CharIndex(end));
        assert_eq!(cursor.secondary.index, egui::text::CharIndex(end));

        app.task_slo = r#"{"verified_execution":{"units":{}}}"#.into();
        let graph_contract = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(!graph_contract.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && node.value().or_else(|| node.label()) == Some("Přidat kritérium")
        }));
        app.task_slo.clear();
        app.entity = "task_existing".into();
        app.task_contract_revision = "2".into();
        let revision = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(!revision.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && node.value().or_else(|| node.label()) == Some("Přidat kritérium")
        }));
    }

    #[test]
    fn task_editor_reflows_without_overflow_or_changing_multiline_contract_entries() {
        use eframe::egui;
        for width in [520.0, 1000.0] {
            let mut app = workspace_app();
            let mut task = observed_task();
            task["contract"]["acceptance_criteria"] =
                json!(["First check\nwith a second line", "Another check"]);
            task["contract"]["non_goals"] = json!(["Keep this\nboundary intact"]);
            task["contract"]["constraints"] = json!(["Preserve exact task identity"]);
            assert!(app.load_task_contract(&task));
            app.goal = "Keep my edited goal".into();
            app.task_contract_lists.as_mut().unwrap().criteria[0] =
                "Edited check\nkeeps its own line breaks".into();
            let expected_lists = app.task_contract_lists.as_ref().unwrap().values();
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width + 40.0, 2000.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        ui.set_width(width);
                        app.render_task_editor(ui);
                    },
                )
            };
            let mut update = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let disclosure_label = super::task_context_disclosure_label(
                app.locale,
                &app.task_scope,
                &app.task_risk,
            );
            assert!(update.nodes.iter().any(|(_, node)| {
                node.value().or_else(|| node.label()) == Some(disclosure_label.as_str())
            }));
            assert!(!update
                .nodes
                .iter()
                .any(|(_, node)| node.value().or_else(|| node.label()) == Some("Description")));
            let disclosure_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.value().or_else(|| node.label()) == Some(disclosure_label.as_str())
                })
                .and_then(|(_, node)| node.bounds())
                .expect("context disclosure should be visible");
            let disclosure_pos = egui::pos2(
                ((disclosure_bounds.x0 + disclosure_bounds.x1) / 2.0) as f32,
                ((disclosure_bounds.y0 + disclosure_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let output = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(disclosure_pos),
                        egui::Event::PointerButton {
                            pos: disclosure_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
                if let Some(next) = output.platform_output.accesskit_update {
                    update = next;
                }
            }
            if let Some(next) = frame(&mut app, vec![]).platform_output.accesskit_update {
                update = next;
            }
            assert!(update
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.value().or_else(|| node.label()) == Some("Description")
                }));
            let bounds = |text: &str| {
                update
                    .nodes
                    .iter()
                    .find(|(_, node)| node.value().or_else(|| node.label()) == Some(text))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {text}"))
            };
            let outcome = bounds("Goal");
            let evidence = bounds("Acceptance criteria");
            let context = bounds(&disclosure_label);
            assert!(evidence.y0 > outcome.y1);
            if width >= 780.0 {
                assert!(
                    context.x0 > outcome.x1 && context.y0 < evidence.y0,
                    "Wide editor should use its right column: {context:?}"
                );
            } else {
                assert!(
                    context.y0 > evidence.y1,
                    "Narrow editor should stack its groups: {context:?}"
                );
            }
            for (_, node) in update.nodes.iter().filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            }) {
                let bounds = node.bounds().unwrap();
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width) + 0.5,
                    "Editor field overflows width {width}: {bounds:?}"
                );
            }
            assert_eq!(app.goal, "Keep my edited goal");
            assert_eq!(
                app.task_contract_lists.as_ref().unwrap().values(),
                expected_lists
            );
            assert_eq!(
                app.task_contract_lists.as_ref().unwrap().observed_task,
                task
            );
            assert_eq!(app.task_contract_revision, "1");
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn unidentified_inventory_rows_never_receive_keyboard_or_return_focus() {
        use eframe::egui;
        assert!(!super::task_inventory_target_matches(None, None));
        assert!(!super::task_inventory_target_matches(None, Some("task-a")));
        assert!(!super::task_inventory_target_matches(Some("task-a"), None));
        assert!(!super::task_inventory_target_matches(Some("task-a"), Some("task-b")));
        assert!(super::task_inventory_target_matches(Some("task-a"), Some("task-a")));

        let values = [
            json!({"goal":"Missing task identity", "status":"planned"}),
            json!({"task_id":null, "goal":"Null task identity", "status":"planned"}),
            json!({"task_id":" ", "goal":"Blank task identity", "status":"planned"}),
        ];
        let records = values.iter().collect::<Vec<_>>();
        for can_select in [false, true] {
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            let frame = |events| {
                let mut selected = None;
                let _ = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(520.0, 600.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        selected = Desktop::task_inventory_cards(
                            ui,
                            crate::settings::Locale::English,
                            &records,
                            can_select,
                        );
                    },
                );
                selected
            };
            assert!(frame(vec![]).is_none());
            for key in [egui::Key::Enter, egui::Key::Space, egui::Key::Tab, egui::Key::Enter,
                        egui::Key::Space] {
                assert!(frame(vec![
                    egui::Event::Key {
                        key, physical_key: None, pressed: true, repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                    egui::Event::Key {
                        key, physical_key: None, pressed: false, repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]).is_none(), "Unidentified row must not activate on {key:?}");
            }
        }
    }

    #[test]
    fn task_inventory_cards_keep_exact_identity_keyboard_selection_and_compact_bounds() {
        use eframe::egui;
        assert_eq!(translations::text(crate::settings::Locale::English, "ID"), "ID");
        assert_eq!(translations::text(crate::settings::Locale::Czech, "ID"), "ID");
        let title = "Review the shared workspace and preserve the original task identity";
        let ids = [
            Some("task_first_long_internal_identifier"),
            Some("task_second_long_internal_identifier"),
        ];
        let fragments = super::task_identity_fragments(&ids);
        assert_ne!(fragments[0], fragments[1]);
        let reversed = super::task_identity_fragments(&[ids[1], ids[0]]);
        assert_eq!(fragments[0], reversed[1]);
        assert_eq!(fragments[1], reversed[0]);
        let long_a = format!("{}A{}shared", "p".repeat(46), "m".repeat(47));
        let long_b = format!("{}B{}shared", "p".repeat(46), "m".repeat(47));
        assert_eq!(long_a.chars().count(), 100);
        assert_eq!(long_b.chars().count(), 100);
        let long_fragments = super::task_identity_fragments(&[Some(&long_a), Some(&long_b)]);
        assert_ne!(long_fragments[0], long_fragments[1]);
        assert!(long_fragments.iter().flatten().all(|fragment| fragment.chars().count() < 30));
        let values = [
            json!({"task_id":"task_first_long_internal_identifier", "goal":title, "status":"active", "owner":"Team", "updated_at":1700000000, "checkpoint":{"next_action":" "}, "next_action":"Inspect the current result"}),
            json!({"task_id":"task_second_long_internal_identifier", "goal":title, "status":"blocked", "owner":"Team", "checkpoint":{"blockers":["", "Review evidence is missing"], "next_action":"Retry after evidence"}}),
            json!({"goal":"A task without a recorded identity", "status":"planned"}),
        ];
        let records = values.iter().collect::<Vec<_>>();
        for width in [390.0, 520.0, 980.0] {
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |events| {
                let mut selected = None;
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 600.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        selected = Desktop::task_inventory_cards(
                            ui,
                            crate::settings::Locale::English,
                            &records,
                            true,
                        );
                    },
                );
                (output, selected)
            };
            let key = |key| {
                vec![
                    egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                    egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: false,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]
            };
            let _ = frame(vec![]);
            let (output, _) = frame(vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let mut cards = tree
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label().is_some_and(|s| s.starts_with(title))
                })
                .map(|(_, node)| node.bounds().unwrap())
                .collect::<Vec<_>>();
            cards.sort_by(|left, right| {
                left.y0
                    .total_cmp(&right.y0)
                    .then(left.x0.total_cmp(&right.x0))
            });
            assert_eq!(cards.len(), 2);
            for expected in [
                format!("{title} · ID {} · Active", fragments[0].as_deref().unwrap()),
                format!("{title} · ID {} · Blocked", fragments[1].as_deref().unwrap()),
            ] {
                assert!(tree
                    .nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some(expected.as_str())));
            }
            assert!(!tree.nodes.iter().any(|(_, node)| node.label().is_some_and(|label|
                label.contains("task_first_long_internal_identifier")
                    || label.contains("task_second_long_internal_identifier"))));
            assert!(tree.nodes.iter().any(|(_, node)| node.value().is_some_and(|label|
                label.starts_with("Team · Updated "))));
            for expected in [
                "Next · Inspect the current result",
                "Waiting on · Review evidence is missing",
                "Next · Retry after evidence",
            ] {
                assert!(
                    tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Label
                            && node.value() == Some(expected)
                    }),
                    "Missing next step or blocker at {width}px: {expected}"
                );
            }
            let blocker_y = tree.nodes.iter().find(|(_, node)| node.value() == Some("Waiting on · Review evidence is missing"))
                .and_then(|(_, node)| node.bounds()).unwrap().y0;
            let next_y = tree.nodes.iter().find(|(_, node)| node.value() == Some("Next · Retry after evidence"))
                .and_then(|(_, node)| node.bounds()).unwrap().y0;
            assert!(blocker_y < next_y, "Blocker must precede the next action");
            for bounds in &cards {
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                    "Card must stay within {width}px: {bounds:?}"
                );
            }
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|label| label.starts_with("A task without a recorded identity · Planned"))
                    && node.is_disabled()
            }));
            let _ = frame(key(egui::Key::Tab));
            assert_eq!(frame(key(egui::Key::Enter)).1, Some(values[0].clone()));
            let _ = frame(key(egui::Key::Tab));
            let _ = frame(key(egui::Key::Tab));
            assert_eq!(frame(key(egui::Key::Enter)).1, Some(values[1].clone()));
            let position = egui::pos2((cards[1].x1 - 5.0) as f32, (cards[1].y1 - 5.0) as f32);
            let mut selected = None;
            for pressed in [true, false] {
                selected = frame(vec![
                    egui::Event::PointerMoved(position),
                    egui::Event::PointerButton {
                        pos: position,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ])
                .1
                .or(selected);
            }
            assert_eq!(
                selected,
                Some(values[1].clone()),
                "Padding must select the exact second record, not another task with the same goal"
            );
        }
    }

    #[test]
    fn task_inventory_unique_ids_preserve_order_and_exclude_every_duplicate() {
        let cases: &[&[&str]] = &[
            &[],
            &["task-a"],
            &["task-b", "task-a", "task-b", "task-c"],
            &["same", "same", "same"],
            &["task-b", "task-A", "task-a", "task-b", "task-a"],
            &["é", "e\u{301}", "任务", "é", "😀", "😀", " task-a "],
            &["", " ", "", "𐐷", "𐐷", "A", "a"],
        ];
        for case in cases {
            let ids: Vec<String> = case.iter().map(|id| (*id).to_owned()).collect();
            let expected: Vec<_> = ids.iter()
                .filter(|id| ids.iter().filter(|candidate| *candidate == *id).count() == 1)
                .cloned()
                .collect();
            assert_eq!(super::task_inventory_unique_ids(&ids), expected);
        }
        // Every supported page size has ordinary distinct identities; their
        // order must remain identical to the inventory, not hash iteration.
        for size in [25, 50, 100, 250] {
            let ids: Vec<_> = (0..size).rev().map(|index| format!("task-{index:04}")).collect();
            assert_eq!(super::task_inventory_unique_ids(&ids), ids);
        }
    }

    #[test]
    fn task_inventory_return_focus_requires_same_visible_rows_and_exact_identity() {
        let pending = super::TaskInventoryFocusReturn {
            task_id: "task-b".into(),
            visible_task_ids: vec!["task-a".into(), "task-b".into()],
        };
        assert_eq!(
            super::task_inventory_return_target(
                &pending,
                &["task-b".into(), "task-a".into()]
            ),
            Some("task-b")
        );
        assert_eq!(
            super::task_inventory_return_target(
                &pending,
                &["task-c".into(), "task-a".into()]
            ),
            None
        );
        assert_eq!(
            super::task_inventory_return_target(&pending, &["task-a".into()]),
            None
        );
        let duplicate = super::TaskInventoryFocusReturn {
            task_id: "task-a".into(),
            visible_task_ids: vec!["task-a".into(), "task-a".into()],
        };
        assert_eq!(
            super::task_inventory_return_target(
                &duplicate,
                &["task-a".into(), "task-a".into()]
            ),
            None
        );
    }

    #[test]
    fn task_analytics_link_opens_scoped_analytics_and_preserves_task_draft() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-analytics-test-installation".into();
        app.locale = crate::settings::Locale::Czech;
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.goal = "Unfinished task".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        assert!(update.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Analytika endpointů")
        }));
        assert!(
            update.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some("Hledat úkoly")
            }),
            "Accessible text: {:?}",
            update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>()
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Goal, keyword or task ID…"),
            "Cíl, klíčové slovo nebo ID úkolu…"
        );
        assert_eq!(
            super::translations::text(
                crate::settings::Locale::Czech,
                "Review request and tool performance"
            ),
            "Zobrazit výkon požadavků a nástrojů"
        );
        let bounds = update
            .nodes
            .into_iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Analytika endpointů"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("task analytics action must be visible");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(app.current(), "Endpoint analytics");
        assert_eq!(app.repo, "/repo");
        assert!(app.navigate_to(
            crate::view_destination("Tasks").unwrap().0,
            crate::view_destination("Tasks").unwrap().1,
            false
        ));
        assert_eq!(app.goal, "Unfinished task");
    }

    #[test]
    fn task_search_shortcut_and_enter_reload_the_first_page_without_touching_a_draft() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-search-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.task_query = "parser".into();
        app.task_status = "active".into();
        app.task_limit = 25;
        app.task_offset = 75;
        app.task_back = vec![0, 25, 50];
        app.goal = "Keep this unfinished task".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::F,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            Some(egui::Id::unique((
                "task_inventory_search",
                app.scope_id,
                "Tasks"
            )))
        );
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::Enter,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert_eq!(app.task_offset, 0);
        assert!(app.task_back.is_empty());
        assert_eq!(app.task_query, "parser");
        assert_eq!(app.task_status, "active");
        assert_eq!(app.task_limit, 25);
        assert_eq!(app.goal, "Keep this unfinished task");
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Tasks");
    }

    #[test]
    fn in_flight_task_search_keeps_query_state_size_and_page_with_the_matching_inventory() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo/exact".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.scope_id = 7;
        app.view_id = 11;
        app.task_query = "parser".into();
        app.task_status = "active".into();
        app.task_limit = 25;
        app.task_offset = 25;
        app.task_back = vec![0];
        app.snapshot_view = "Tasks".into();
        let inventory = json!({"success":true, "tasks":[{"task_id":"task_original","goal":"Review parser"}],
            "has_more":true,"next_offset":50});
        app.snapshot = Some(inventory.clone());
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::F,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );
        let payload = crate::request(
            "task_page",
            json!({
                "root":app.repo, "query":app.task_query,
                "status":app.task_status, "limit":app.task_limit,
                "offset":app.task_offset, "include_counts":false
            }),
        );
        let (key, mutating) = crate::request_operation_key(&payload);
        let (sender, receiver) = mpsc::channel();
        app.next_request_id = 1;
        app.operation_views.insert(1, app.view_id);
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: key.clone(),
            conflict_scope: app.repo.clone(),
            label: "Tasks".into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        assert!(app.task_inventory_loading());
        let output = frame(
            &mut app,
            vec![
                egui::Event::Text("different query".into()),
                egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        assert_eq!(
            app.task_query, "parser",
            "An already focused search cannot edit an in-flight query"
        );
        assert_eq!(
            app.task_offset, 25,
            "Input must not reset the in-flight page"
        );
        assert_eq!(
            app.snapshot,
            Some(inventory.clone()),
            "Input must preserve the matching inventory"
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        for label in ["Search", "Previous page", "Next page"] {
            assert!(
                tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node.label() == Some(label)
                        && node.is_disabled()
                }),
                "{label} must wait for the current inventory"
            );
        }
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::ComboBox
                    && node.value() == Some("Active")
                    && node.is_disabled()
            }),
            "The reported State cannot advance ahead of its request"
        );
        let menu = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("More filters")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Loaded filtering stays available");
        let pos = egui::pos2(
            ((menu.x0 + menu.x1) / 2.0) as f32,
            ((menu.y0 + menu.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let output = frame(&mut app, vec![]);
        assert!(
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some("25")
                        && node.is_disabled()
                }),
            "Page size must wait even while the loaded-filter menu is open"
        );
        assert_eq!(app.task_query, "parser");
        assert_eq!(app.task_status, "active");
        assert_eq!(app.task_limit, 25);
        assert_eq!(app.task_offset, 25);
        assert_eq!(app.task_back, [0]);
        assert_eq!(app.snapshot, Some(inventory));
        assert_eq!((app.scope_id, app.view_id), (7, 11));
        assert_eq!(app.repo, "/repo/exact");
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].key, key);
        assert_eq!(app.operations[0].conflict_scope, "/repo/exact");
        assert_eq!(app.next_request_id, 1, "No dropped replacement request");
        let refreshed = json!({"success":true,"tasks":[{"task_id":"task_updated","goal":"Review parser"}],
            "has_more":false});
        sender
            .send(Completed {
                request_id: 1,
                scope_id: 7,
                view_id: 11,
                label: "Tasks".into(),
                result: Ok(refreshed.clone()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert!(!app.task_inventory_loading());
        assert_eq!(app.snapshot, Some(refreshed));
        let output = frame(&mut app, vec![]);
        assert!(
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some("Active")
                        && !node.is_disabled()
                }),
            "Search controls resume after the matching response"
        );
    }

    #[test]
    fn compact_task_inventory_shows_a_complete_first_card_below_its_controls() {
        use eframe::egui;
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-inventory-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.snapshot_view = "Tasks".into();
        let title = "Review the current workspace";
        let next = "Open the task and inspect its recorded next step";
        app.snapshot = Some(json!({"success":true,"tasks":[
            {"task_id":"task_exact", "goal":title, "status":"active", "owner":"Team", "checkpoint":{"next_action":next}}
        ]}));
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app);
        let output = frame(&mut app);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|label| label.starts_with(title))
            })
            .and_then(|(_, node)| node.bounds())
            .expect("The first task card is reachable");
        assert!(
            bounds.x1 <= 800.0 && bounds.y1 <= 444.0,
            "The first task must fit with its actions at 800×500: {bounds:?}"
        );
        let text = format!("Next · {next}");
        let painted = output
            .shapes
            .iter()
            .find_map(|clipped| {
                if let egui::Shape::Text(shape) = &clipped.shape {
                    if shape.galley.job.text == text {
                        return Some((
                            clipped.clip_rect,
                            shape.galley.rect.translate(shape.pos.to_vec2()),
                        ));
                    }
                }
                None
            })
            .expect("Next step is painted in the first viewport");
        assert!(
            painted.0.contains_rect(painted.1),
            "Next step is fully inside its clip: {painted:?}"
        );
    }

    #[test]
    fn new_task_action_precedes_filters_and_opens_a_full_editor_without_losing_the_draft() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        let ctx = eframe::egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                eframe::egui::RawInput {
                    screen_rect: Some(eframe::egui::Rect::from_min_size(
                        eframe::egui::Pos2::ZERO,
                        eframe::egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    ui.set_width(520.0);
                    if app.shell.expanded_actions {
                        app.task_editor_header(ui);
                        app.tasks(ui, &ctx);
                    } else {
                        eframe::egui::ScrollArea::vertical()
                            .max_height(180.0)
                            .show(ui, |ui| app.tasks(ui, &ctx));
                    }
                },
            )
        };
        let click = |app: &mut Desktop, label: &str| {
            let _ = frame(app, vec![]);
            let output = frame(app, vec![]);
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == eframe::egui::accesskit::Role::Button
                        && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            if label == "New task" {
                assert!(
                    bounds.y1 < 70.0,
                    "Primary action must be above the filters: {bounds:?}"
                );
            }
            let pos = eframe::egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    app,
                    vec![
                        eframe::egui::Event::PointerMoved(pos),
                        eframe::egui::Event::PointerButton {
                            pos,
                            button: eframe::egui::PointerButton::Primary,
                            pressed,
                            modifiers: eframe::egui::Modifiers::NONE,
                        },
                    ],
                );
            }
        };
        click(&mut app, "New task");
        assert!(app.shell.expanded_actions);
        let output = frame(&mut app, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Goal"));
        assert!(!labels.contains(&"Server-side task search"));
        app.goal = "Keep my unfinished goal".into();
        click(&mut app, "Close editor");
        assert!(!app.shell.expanded_actions);
        assert_eq!(app.goal, "Keep my unfinished goal");
        assert!(app.pending.is_none());
        click(&mut app, "Resume task draft");
        assert!(app.shell.expanded_actions);
        assert_eq!(app.goal, "Keep my unfinished goal");
    }

    fn workspace_labels(app: &mut Desktop) -> Vec<String> {
        let ctx = eframe::egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            eframe::egui::RawInput {
                screen_rect: Some(eframe::egui::Rect::from_min_size(
                    eframe::egui::Pos2::ZERO,
                    eframe::egui::vec2(760.0, 1100.0),
                )),
                ..Default::default()
            },
            |ui| assert!(app.render_task_result(ui, &ctx)),
        );
        output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect()
    }

    #[test]
    fn sidebar_task_links_require_a_matching_task_and_project() {
        let mut app = workspace_app();
        assert!(app.has_selected_task_result());
        app.entity = "other".into();
        assert!(!app.has_selected_task_result());
        app.entity = "task_exact".into();
        app.snapshot_view = "Tasks".into();
        assert!(!app.has_selected_task_result());
        app.snapshot_view = "Inspect task contract".into();
        app.repo.clear();
        assert!(!app.has_selected_task_result());
    }

    #[test]
    fn live_task_events_require_a_root_bound_result_list_or_created_contract() {
        let mut app = workspace_app();
        assert!(app.can_open_selected_task_events());

        app.snapshot_view = "Tasks".into();
        app.snapshot = Some(json!({"success":true,"tasks":[
            {"task_id":"task_exact","root":"/repo"}
        ]}));
        assert!(app.can_open_selected_task_events());
        app.snapshot.as_mut().unwrap()["tasks"].as_array_mut().unwrap().push(
            json!({"task_id":"task_exact","root":"/repo"}),
        );
        assert!(!app.can_open_selected_task_events());
        app.snapshot.as_mut().unwrap()["tasks"] = json!([
            {"task_id":"task_exact","root":"/another-repo"}
        ]);
        assert!(!app.can_open_selected_task_events());

        app.snapshot_view = "Create task".into();
        app.snapshot = None;
        app.task_contract_lists = Some(super::TaskContractLists {
            observed_task: observed_task(),
            criteria: Vec::new(),
            non_goals: Vec::new(),
            constraints: Vec::new(),
        });
        assert!(app.can_open_selected_task_events());
        app.entity = "other".into();
        assert!(!app.can_open_selected_task_events());
        app.entity = "task_exact".into();
        app.repo.clear();
        assert!(!app.can_open_selected_task_events());
    }

    #[test]
    fn live_task_events_keep_the_selected_root_and_disable_auto_live() {
        let mut app = workspace_app();
        let (event_page, event_view) = crate::view_destination("Agent event stream").unwrap();
        assert!(app.navigate(event_page, event_view));
        app.entity = "cached_other_task".into();
        app.stream_id = "task:cached_other_task".into();
        let (task_page, task_view) = crate::view_destination("Tasks").unwrap();
        assert!(app.navigate(task_page, task_view));
        assert_eq!(app.entity, "task_exact");
        let scope_id = app.scope_id;
        app.open_live_task_events(&eframe::egui::Context::default());
        assert_eq!(app.current(), "Agent event stream");
        assert_eq!(app.repo, "/repo");
        assert_eq!(app.scope_id, scope_id);
        assert_eq!(app.entity, "task_exact");
        assert_eq!(app.stream_id, "task:task_exact");
        assert_eq!(app.event_cursor, 0);
        assert!(!app.auto_live);
    }

    #[test]
    fn single_event_page_has_task_identity_and_no_dead_navigation() {
        let mut app = workspace_app();
        app.snapshot_view = "Run events".into();
        app.snapshot = Some(json!({"success":true,"next_seq":1,"has_more":false,
            "events":[{"stream_id":"task:task_exact","seq":1,"payload":{"summary":"Fixture milestone"}}]}));
        let labels = workspace_labels(&mut app);
        for required in ["Selected task · task_exact", "Task processes", "Event · 1", "On this page · 1"] {
            assert!(labels.iter().any(|label| label == required), "{required} missing: {labels:?}");
        }
        assert!(!labels.iter().any(|label| label.contains("event page") || label.contains("No trace or request")));
        app.snapshot.as_mut().unwrap()["events"][0]["stream_id"] = json!("task:other");
        assert!(!workspace_labels(&mut app).iter().any(|label| label == "Task processes"));
    }

    #[test]
    fn task_event_workspace_keeps_paging_retention_and_recorded_trace_actions() {
        let mut app = workspace_app();
        app.snapshot_view = "Run events".into();
        app.snapshot = Some(json!({"success":true,"next_seq":41,"has_more":true,
            "cursor_reset":true,"gap_ranges":[{"from_seq":20,"to_seq":30}],
            "events":[{"stream_id":"task:task_exact","seq":41,"kind":"task.checkpoint",
                "trace_id":"trace_exact","payload":{"success":true,"message":"Checks passed"}}]}));
        let labels = workspace_labels(&mut app);
        for required in [
            "Run and verification events",
            "Next event page",
            "Checks passed",
            "Open linked trace",
            "Missing sequences 20–30",
            "History completeness is not established; retention metadata is unavailable.",
            "The Hub reset the event cursor to retained history.",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing history detail: {required}"
            );
        }
        assert!(!labels.iter().any(|label| label.contains("trace_exact")));
    }

    #[test]
    fn task_verification_workspace_exposes_each_receipt_link_and_preserves_unknown_counts() {
        let mut app = workspace_app();
        app.snapshot_view = "Completion gate".into();
        app.snapshot = Some(
            json!({"success":true,"completion":{"task_id":"task_exact","complete":false,
            "satisfied_criteria":[],"unsatisfied_criteria":[],"stale_criteria":[],"receipts":[
                {"criterion":"Readable contract","passed":true,"trace_id":"trace_a","evidence_type":"test"},
                {"criterion":"Installed runtime","details":{"request_id":"request_b"}}
            ]}}),
        );
        let labels = workspace_labels(&mut app);
        for required in [
            "Completion gate not satisfied",
            "Readable contract",
            "Installed runtime",
            "Passing evidence",
            "Evidence outcome unavailable",
            "Open verification trace",
            "Find verification request",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing verification detail: {required}"
            );
        }
        app.snapshot = Some(json!({"success":true,"completion":{"task_id":"task_exact"}}));
        let labels = workspace_labels(&mut app);
        for required in [
            "Verification not reported",
            "Satisfied: —",
            "Missing evidence: —",
            "Stale evidence: —",
            "Verification receipts · details unavailable",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing unknown state: {required}"
            );
        }
        assert!(!labels
            .iter()
            .any(|label| label == "Verification receipts (0)"));
    }

    #[test]
    fn repository_memory_writes_require_the_knowledge_workflow() {
        assert!(!memory_record_enabled("repository", "C:\\repo"));
        assert!(!memory_record_enabled("worktree", "C:\\repo"));
        assert!(!memory_record_enabled("session", "  "));
        assert!(memory_record_enabled("session", "C:\\repo"));
    }

    #[test]
    fn memory_panel_mode_defaults_search_and_is_scoped_without_a_request() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let ctx = egui::Context::default();
        let scope = app.scope_id;
        assert_eq!(app.memory_panel_key(&ctx), "search");
        let view_before_mode_change = app.view_id;
        app.set_memory_panel_key(&ctx, "create");
        assert_eq!(app.memory_panel_key(&ctx), "create");
        assert_ne!(app.view_id, view_before_mode_change);
        assert!(app.operations.is_empty());

        app.scope_id = scope.wrapping_add(1);
        assert_eq!(app.memory_panel_key(&ctx), "search");
        app.set_memory_panel_key(&ctx, "manage");
        assert_eq!(app.memory_panel_key(&ctx), "manage");
        assert!(app.operations.is_empty());
    }

    #[test]
    fn memory_modes_render_only_the_active_form_at_compact_and_wide_sizes() {
        for size in [egui::vec2(800.0, 600.0), egui::vec2(1200.0, 900.0)] {
            for (mode, visible, hidden) in [
                ("search", "Search memory", "New memory key"),
                ("create", "New memory key", "Search query"),
                ("manage", "Exact record ID (select a row or enter the ID)", "New memory key"),
            ] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                crate::theme::install(&ctx);
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = crate::settings::Locale::English;
                app.memory_scope = "global".into();
                (app.page, app.view) = super::view_destination("Memory").unwrap();
                app.set_memory_panel_key(&ctx, mode);
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.tasks(ui, &ctx),
                );
                let tree = output.platform_output.accesskit_update.unwrap();
                assert!(tree.nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(visible)
                }), "{mode} control missing at {size:?}");
                assert!(!tree.nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(hidden)
                }), "inactive {hidden} control visible in {mode} at {size:?}");
                if mode == "search" {
                    assert!(tree.nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value())
                            == Some("Global memory is shared. Check the scope before using its records.")
                    }));
                    assert!(!tree.nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value()).is_some_and(|text| {
                            text.contains("HTTP endpoint") || text.contains("Results are bounded")
                        })
                    }));
                }
                if mode == "manage" {
                    assert!(tree.nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value())
                            == Some("Compaction and global promotion are unavailable in memory management.")
                    }));
                }
                assert!(app.operations.is_empty());
            }
        }
    }

    #[test]
    fn memory_scope_change_advances_the_view_fence_for_pending_reads() {
        let mut app = Desktop::ready_for_test();
        app.repo = "/repo".into();
        app.memory_scope = "session".into();
        app.memory_scope_id = "session_old".into();
        let request_id = 1;
        let scope_id = app.scope_id;
        let pending_view_id = app.view_id;
        app.next_request_id = request_id;
        app.operation_views.insert(request_id, pending_view_id);
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id,
            scope_id,
            key: "read:memory".into(),
            conflict_scope: app.repo.clone(),
            label: "Memory".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        tx.send(Completed {
            request_id,
            scope_id,
            view_id: pending_view_id,
            label: "Memory".into(),
            result: Ok(json!({"success":true,"records":[{"key":"old scope"}]})),
            probe: false,
            live: false,
        })
        .unwrap();

        app.memory_scope_id = "session_new".into();
        advance_view_epoch(&mut app.view_id);
        app.receive();

        assert!(app.snapshot.is_none());
        assert!(app.background_results.contains_key(&request_id));
        assert!(app.status.contains("previous view"));
    }

    #[test]
    fn task_run_link_uses_the_backend_task_event_stream() {
        assert_eq!(
            task_run_events_request("/repo", "task_alpha", 12),
            json!({"op":"event_page","args":{"root":"/repo","stream":"task:task_alpha","after":12,"history":true}})
        );
    }

    #[test]
    fn event_links_resolve_only_recorded_trace_or_request_fields() {
        let event = json!({
            "kind": "task.failed",
            "payload": {
                "trace_id": "trace_123",
                "request_id": "request_123",
                "error": {"message": "verification command failed"}
            }
        });
        assert_eq!(event_trace_id(&event), Some("trace_123"));
        assert_eq!(event_request_id(&event), Some("request_123"));
        assert_eq!(
            event_result_summary(&event).as_deref(),
            Some("verification command failed")
        );
        assert_eq!(event_trace_id(&json!({"event_id": "evt_123"})), None);
    }

    #[test]
    fn event_summaries_hide_structured_payloads_and_internal_identifiers() {
        assert_eq!(
            safe_event_summary("verification command failed"),
            Some("verification command failed".into())
        );
        assert_eq!(
            safe_event_summary(r#"{"error":"verification failed"}"#),
            None
        );
        assert_eq!(
            safe_event_summary("request failed for request_123abc"),
            None
        );
        assert_eq!(safe_event_summary("trace_id: trace_123abc"), None);
        assert_eq!(
            safe_event_summary("worker failed for 12345678901234567890"),
            None
        );
    }

    #[test]
    fn hiding_an_unsafe_error_does_not_hide_recorded_trace_links() {
        let event = json!({
            "payload": {"success": false, "error": "request_id=request_123abc"},
            "trace_id": "trace_123abc"
        });
        assert_eq!(event_result_summary(&event), None);
        assert_eq!(event_trace_id(&event), Some("trace_123abc"));
        assert_eq!(event["payload"]["success"], false);
    }

    #[test]
    fn plan_binding_uses_selected_plan_and_execution_records() {
        assert_eq!(
            plan_binding_request("/repo", "plan_release", "ship_ui", "task_exec", "rev_1"),
            json!({"op":"plan_bind_task","args":{"root":"/repo","id":"plan_release",
                "task_id":"ship_ui","execution_id":"task_exec","revision":"rev_1","confirmed":true}})
        );
    }

    #[test]
    fn run_event_summary_redacts_inline_credentials_without_losing_navigation() {
        for message in [
            "Authorization: Bearer secret-value",
            "command failed --token secret-value",
            "password=secret-value",
        ] {
            let event = json!({"payload":{"success":false,"message":message,"request_id":"request_recorded"},"trace_id":"trace_recorded"});
            assert_eq!(event_result_summary(&event), None);
            assert_eq!(event_trace_id(&event), Some("trace_recorded"));
            assert_eq!(event_request_id(&event), Some("request_recorded"));
        }
    }

    #[test]
    fn missing_receipt_result_is_unknown_instead_of_failed() {
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":true})),
            "Passing evidence"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":false})),
            "Evidence did not pass"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({})),
            "Evidence outcome unavailable"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":"false"})),
            "Evidence outcome unavailable"
        );
    }

    #[test]
    fn incidents_render_their_own_controls_after_navigation_reordering() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = super::super::super::view_destination("Incidents").unwrap();
        for (locale, size) in [
            (crate::settings::Locale::English, eframe::egui::vec2(390.0, 700.0)),
            // 800x600 at 125% UI scale has this logical content size.
            (crate::settings::Locale::English, eframe::egui::vec2(640.0, 480.0)),
            (crate::settings::Locale::English, eframe::egui::vec2(530.0, 480.0)),
            (crate::settings::Locale::Czech, eframe::egui::vec2(530.0, 480.0)),
            (crate::settings::Locale::English, eframe::egui::vec2(1100.0, 900.0)),
        ] {
            app.locale = locale;
            let ctx = eframe::egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                eframe::egui::RawInput {
                    screen_rect: Some(eframe::egui::Rect::from_min_size(
                        eframe::egui::Pos2::ZERO,
                        size,
                    )),
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label())
                .collect();
            let record_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        == Some(super::translations::text(locale, "Record repository incident"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Incident editor action must be accessible");
            let list_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label() == Some(super::translations::text(locale, "List incidents"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Incident listing action must remain accessible");
            let knowledge_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        == Some(super::translations::text(locale, "Open repository Knowledge"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Knowledge shortcut must remain fully accessible");
            let status_name = super::translations::text(locale, "Incident status");
            let limit_name = super::translations::text(locale, "Incident limit");
            let limit_value = app.incident_limit.to_string();
            let status_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == eframe::egui::accesskit::Role::ComboBox
                        && node.label() == Some(status_name)
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Status filter must remain accessible");
            let limit_bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == eframe::egui::accesskit::Role::ComboBox
                        && node.label() == Some(limit_name)
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Limit filter must remain accessible");
            assert!(update.nodes.iter().any(|(_, node)| {
                node.role() == eframe::egui::accesskit::Role::ComboBox
                    && node.label() == Some(status_name)
                    && node.value() == Some(super::incident_status_label(locale, ""))
            }));
            assert!(update.nodes.iter().any(|(_, node)| {
                node.role() == eframe::egui::accesskit::Role::ComboBox
                    && node.label() == Some(limit_name)
                    && node.value() == Some(limit_value.as_str())
            }));
            if size.x == 530.0 || size.x == 640.0 {
                assert_eq!(
                    knowledge_bounds.y0,
                    list_bounds.y0,
                    "Compact incident toolbar should keep Knowledge and list controls together: {knowledge_bounds:?} vs {list_bounds:?}"
                );
            }
            if size.x == 530.0 {
                for bounds in [&status_bounds, &limit_bounds, &list_bounds, &knowledge_bounds] {
                    assert!(bounds.x0 >= 0.0 && bounds.x1 <= f64::from(size.x));
                    let center_y = (bounds.y0 + bounds.y1) / 2.0;
                    let list_center_y = (list_bounds.y0 + list_bounds.y1) / 2.0;
                    assert!(
                        (center_y - list_center_y).abs() <= 4.0,
                        "All four incident controls should fit on one row at {size:?}: {bounds:?} vs {list_bounds:?}"
                    );
                }
            }
            assert!(update.nodes.iter().any(|(_, node)| {
                node.label() == Some(super::translations::text(locale, "List incidents"))
                    && !node.is_disabled()
            }));
            assert!(
                record_bounds.y0 < list_bounds.y0,
                "Incident editor must precede list controls at {size:?}: {record_bounds:?} vs {list_bounds:?}"
            );
            assert!(
                record_bounds.y0 >= 0.0 && record_bounds.y1 <= f64::from(size.y),
                "Incident editor must remain visible at {size:?}: {record_bounds:?}"
            );
            assert!(!labels.contains(&super::translations::text(locale, "Search tasks")));
            assert!(!labels.contains(&super::translations::text(locale, "Create a task")));
        }
    }

    #[test]
    fn incident_reads_require_a_project_and_explain_the_scope_in_both_locales() {
        use eframe::egui;

        for (locale, size) in [
            (crate::settings::Locale::English, egui::vec2(390.0, 700.0)),
            (crate::settings::Locale::Czech, egui::vec2(1100.0, 900.0)),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.incident_query = "network timeout".into();
            (app.page, app.view) = super::super::super::view_destination("Incidents").unwrap();

            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for label in ["List incidents", "Search negative knowledge"] {
                let localized = super::translations::text(locale, label);
                let button = nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(localized)
                    })
                    .unwrap_or_else(|| panic!("Missing incident action {localized}"));
                assert!(
                    button.1.is_disabled(),
                    "{localized} must require project scope"
                );
            }
            assert!(nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value())
                    == Some(super::translations::text(
                        locale,
                        "Choose a project to list or search incidents.",
                    ))
            }));
            assert!(app.operations.is_empty());

            let root = r"C:\work\alpha";
            let mut scoped = Desktop::ready_for_test();
            scoped.auto_probe = false;
            scoped.locale = locale;
            scoped.repo = root.into();
            (scoped.page, scoped.view) =
                super::super::super::view_destination("Incidents").unwrap();
            let scoped_ctx = egui::Context::default();
            crate::theme::install(&scoped_ctx);
            scoped_ctx.enable_accesskit();
            let scoped_output = crate::run_ui_frame(
                &scoped_ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    ..Default::default()
                },
                |ui| scoped.tasks(ui, &scoped_ctx),
            );
            let expected_scope = format!(
                "{} · {root}",
                super::translations::text(locale, "Project scope")
            );
            assert!(scoped_output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| node.label().or_else(|| node.value()) == Some(expected_scope.as_str())));
        }
    }

    #[test]
    fn incident_inventory_uses_the_same_reported_state_as_the_record() {
        let cz = crate::settings::Locale::Czech;
        for (row, expected) in [
            (json!({"resolved":false}), "Nevyřešeno"),
            (json!({"resolved":true}), "Vyřešeno"),
            (
                json!({"resolved":false, "ignored":true}),
                super::translations::text(cz, "Ignored"),
            ),
            (json!({}), super::translations::text(cz, "Unknown")),
        ] {
            assert_eq!(
                super::incident_cell(cz, "status", &row).as_deref(),
                Some(expected)
            );
        }
        assert_eq!(
            super::incident_cell(cz, "operation_class", &json!({"operation_class":"command"}))
                .as_deref(),
            Some("Příkaz")
        );
    }

    #[test]
    fn incident_verification_requires_a_single_exact_current_record() {
        let mut response = json!({"success":true,"incidents":[
            {"incident_id":"inc-ab","redacted_message":"same"},
            {"incident_id":"inc-a","redacted_message":"same"}
        ]});
        assert_eq!(
            super::verified_incident(&response, "inc-a"),
            Some(&response["incidents"][1])
        );
        assert!(super::verified_incident(&response, "inc").is_none());
        for key in ["snapshot_stale", "outcome_unknown"] {
            response[key] = json!(true);
            assert!(super::verified_incident(&response, "inc-a").is_none());
            response[key] = json!(false);
        }
        response["incidents"][0]["incident_id"] = json!("inc-a");
        assert!(super::verified_incident(&response, "inc-a").is_none());
    }

    #[test]
    fn incident_creation_reviews_exact_project_preview_before_confirming_save() {
        use eframe::egui;

        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-incident-flow-test-installation".into();
        app.installation_open = false;
        app.installation_prompted = true;
        app.repo = "/synthetic/incidents-project".into();
        app.incident_error_class = "SyntheticError".into();
        app.incident_message = "Synthetic redacted failure summary".into();
        app.incident_root_cause = "Synthetic configuration mismatch".into();
        (app.page, app.view) = super::super::super::view_destination("Incidents").unwrap();

        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let bounds = |output: &egui::FullOutput, label: &str| {
            output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing incident control {label:?}"))
        };
        let click_events = |bounds: egui::accesskit::Rect| {
            let pixels_per_point = ctx.pixels_per_point();
            let position = egui::pos2(
                (((bounds.x0 + bounds.x1) * 0.5) / f64::from(pixels_per_point)) as f32,
                (((bounds.y0 + bounds.y1) * 0.5) / f64::from(pixels_per_point)) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            (position, pointer(true), pointer(false))
        };

        let initial = frame(&mut app, vec![]);
        let (header_pos, header_press, header_release) =
            click_events(bounds(&initial, "Record repository incident"));
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(header_pos), header_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(header_pos), header_release],
        );
        let description = std::mem::take(&mut app.incident_message);
        let mut opened = frame(&mut app, vec![]);
        for _ in 0..10 {
            opened = frame(&mut app, vec![]);
        }
        assert!(opened
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| {
                node.label() == Some("Preview incident record") && node.is_disabled()
            }));
        assert!(app.operations.is_empty());
        app.incident_message = description;
        opened = frame(&mut app, vec![]);
        let preview_button = opened
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("Preview incident record")
            })
            .expect("Opening the incident composer should expose preview");
        assert!(!preview_button.1.is_disabled());
        let preview_bounds = preview_button.1.bounds().unwrap();
        assert!(
            preview_bounds.y0 >= 0.0 && preview_bounds.y1 <= 900.0,
            "incident preview should be visible before it is clicked: {preview_bounds:?}"
        );
        let (preview_pos, preview_press, preview_release) = click_events(preview_bounds);
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(preview_pos), preview_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(preview_pos), preview_release],
        );
        assert!(app.operations.iter().any(|operation| {
            operation.key.starts_with("incident_record_preview:")
                && operation.conflict_scope == "/synthetic/incidents-project"
        }), "button bounds: {preview_bounds:?}; installation open: {}; pending: {:?}; operations: {:?}; status: {}",
            app.installation_open,
            app.pending.as_ref().map(|pending| &pending.label),
            app.operations.iter().map(|operation| (&operation.key, &operation.conflict_scope)).collect::<Vec<_>>(),
            app.status
        );

        // Use a synthetic, successful preview receipt to exercise the exact
        // reviewed-save path without writing incident data to any Hub.
        app.operations.clear();
        app.snapshot_view = "Incident preview".into();
        app.snapshot = Some(json!({
            "success":true,
            "writable_mode":true,
            "preview_digest":"d".repeat(64),
            "expected_revision":"a".repeat(64),
            "after":{"id":"incident_synthetic"}
        }));
        let reviewed = frame(&mut app, vec![]);
        let save_button = reviewed
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("Save reviewed incident")
            })
            .expect("A successful preview should expose the reviewed save action");
        assert!(!save_button.1.is_disabled());
        let (save_pos, save_press, save_release) = click_events(save_button.1.bounds().unwrap());
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(save_pos), save_press],
        );
        frame(
            &mut app,
            vec![egui::Event::PointerMoved(save_pos), save_release],
        );

        let pending = app.pending.as_ref().expect("Saving requires final review");
        assert_eq!(pending.label, "Save reviewed incident");
        assert_eq!(pending.payload["op"], "incident_record_save");
        assert_eq!(
            pending.payload["args"]["root"],
            "/synthetic/incidents-project"
        );
        assert_eq!(
            pending.payload["args"]["incident"]["error_class"],
            "SyntheticError"
        );
        assert_eq!(
            pending.payload["args"]["incident"]["redacted_message"],
            "Synthetic redacted failure summary"
        );
        assert_eq!(pending.payload["args"]["expected_revision"], "a".repeat(64));
        assert_eq!(pending.payload["args"]["preview_digest"], "d".repeat(64));
        assert_eq!(
            pending.payload["args"]["operation_id"],
            format!("incident_{}", "d".repeat(32))
        );
        assert_eq!(pending.payload["args"]["confirmed"], true);
    }

    #[test]
    fn image_preview_rejects_bad_dimensions_and_incomplete_pixels() {
        let valid = json!({"width":1,"height":1,"rgba":"0000ffff"});
        assert_eq!(local_image_pixels(&valid).unwrap().size, [1, 1]);
        for invalid in [
            json!({"width":0,"height":1,"rgba":""}),
            json!({"width":1,"height":161,"rgba":"00"}),
            json!({"width":1,"height":1,"rgba":"0123"}),
            json!({"width":1,"height":1,"rgba":"zzzzzzzz"}),
        ] {
            assert!(local_image_pixels(&invalid).is_none());
        }
    }

    #[test]
    fn removing_an_image_fences_a_late_local_preview_and_keeps_the_question() {
        use crate::read_order_tests::{begin_read, finish_read};
        use crate::{request, view_destination};
        let mut app = workspace_app();
        (app.page, app.view) = view_destination("Vision review").unwrap();
        app.vision_local = true;
        app.vision_path = "fixture.png".into();
        app.prompt = "Describe this shape".into();
        let read = begin_read(&mut app, "Image inspection",
            request("vision_inspect", json!({"file":"fixture.png","local_preview":true})));
        app.vision_path.clear();
        app.clear_vision_selection();
        finish_read(&mut app, &read, Ok(json!({
            "success":true,"file":"fixture.png","image_sha256":"a".repeat(64),
            "local_preview":{"width":1,"height":1,"rgba":"0000ffff"}
        })));
        assert!(app.vision_pixels.is_none() && app.vision_texture.is_none());
        assert_eq!(app.prompt, "Describe this shape");
        assert!(app.snapshot.is_none() && app.pending.is_none());
        let receipt = app.background_results.get(&read.0).unwrap();
        assert!(receipt.result.as_ref().unwrap().get("local_preview").is_none());
    }

    #[test]
    fn vision_capture_help_names_the_browser_extension_and_refresh_action() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::view_destination("Vision review").unwrap();
        app.snapshot = Some(json!({"success":true,"artifacts":[]}));

        let ctx = egui::Context::default();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.tasks(ui, &ctx),
        );
        let help = "Open Browser Bridge, review the capture notice and any extra confirmation, then choose Capture page. Return here and refresh saved captures.";
        let shows_text = |expected| {
            output.shapes.iter().any(|clipped| {
                matches!(
                    &clipped.shape,
                    egui::Shape::Text(text) if text.galley.text() == expected
                )
            })
        };
        assert!(shows_text(help));
        assert!(shows_text("Refresh saved captures"));
    }

    #[test]
    fn saved_vision_review_requires_positive_server_readiness_and_exact_bundle_kind() {
        let ready = json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa",
            "kind":"frontend-review-bundle","review_ready":true});
        assert!(super::review_bundle_ready(&ready));
        for invalid in [
            json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa","kind":"frontend-review-bundle"}),
            json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa","kind":"other","review_ready":true}),
            json!({"artifact_id":"arbitrary","kind":"frontend-review-bundle","review_ready":true}),
            json!({"artifact_id":"art_AAAAAAAAAAAAAAAAAAAAAAAA","kind":"frontend-review-bundle","review_ready":true}),
        ] {
            assert!(!super::review_bundle_ready(&invalid));
        }
    }

    #[test]
    fn saved_vision_review_uses_only_the_server_next_cursor() {
        let cursor = json!({"created_at":1234,"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa"});
        let first = super::vision_artifact_list_request(None);
        assert_eq!(first["op"], "vision_artifact_list");
        assert!(first["args"].get("cursor").is_none());
        let next = super::vision_artifact_list_request(Some(cursor.clone()));
        assert_eq!(next["args"]["cursor"], cursor);
    }

    #[test]
    fn saved_vision_listing_is_read_only_and_result_labels_match_the_view() {
        let listing = crate::request(
            "vision_artifact_list",
            json!({"kind":"frontend-review-bundle"}),
        );
        assert!(!crate::request_operation_key(&listing).1);
        assert_eq!(
            crate::operation_result_label(
                crate::settings::Locale::English,
                Some("vision_artifact_list"),
                "Vision review".into()
            ),
            "Vision captures"
        );
        assert_eq!(
            crate::operation_result_label(
                crate::settings::Locale::English,
                Some("vision_bundle_review"),
                "Send bundle".into()
            ),
            "Vision review"
        );
    }
}
