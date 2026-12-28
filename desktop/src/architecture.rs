//! Explicit-scope, read-only views of positive observations in the deterministic index.
use super::*;
use std::collections::BTreeSet;

const VIEW: &str = "Architecture connections";
const MAX_ROOTS: usize = 12;
type Key = (u64, u64);

#[derive(Debug)]
enum Job {
    Inventory,
    Graph(Vec<String>),
}
struct Running {
    key: Key,
    job: Job,
    receiver: mpsc::Receiver<Result<Value, String>>,
}

#[derive(Default)]
pub(super) struct State {
    key: Option<Key>,
    projects: BTreeMap<String, String>,
    excluded: Vec<(String, &'static str)>,
    selected: BTreeSet<String>,
    attempted: bool,
    loaded: bool,
    running: Option<Running>,
    graph: Option<Value>,
    error: Option<String>,
    filter: String,
    shown: usize,
}

#[cfg(test)]
impl State {
    pub(super) fn loading_for_review(&self) -> bool {
        self.running.is_some()
    }
}

fn tr(locale: settings::Locale, en: &'static str, cs: &'static str) -> &'static str {
    if locale == settings::Locale::Czech {
        cs
    } else {
        en
    }
}
fn rows<'a>(value: &'a Value, field: &str) -> &'a [Value] {
    value[field]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default()
}
fn txt(value: &Value) -> &str {
    value.as_str().unwrap_or("—")
}
fn safe(value: &Value) -> String {
    txt(&inspector::sanitized_record(value))
        .chars()
        .take(500)
        .collect()
}
fn count(locale: settings::Locale, value: &Value) -> String {
    value
        .as_u64()
        .map(|n| n.to_string())
        .unwrap_or_else(|| tr(locale, "Unknown", "Neznámé").into())
}
fn index_age(locale: settings::Locale, value: &Value, now: Option<f64>) -> String {
    if value
        .as_f64()
        .is_some_and(|epoch| epoch.is_finite() && epoch > 0.0)
    {
        if let Some(age) = records::localized_relative_time(locale, "updated_at", value, now) {
            return age;
        }
    }
    tr(locale, "Unknown", "Neznámé").into()
}
fn same_scope(graph: &Value, roots: &[String]) -> bool {
    let nodes = rows(graph, "nodes");
    let actual: BTreeSet<_> = nodes
        .iter()
        .filter_map(|row| row["root"].as_str())
        .collect();
    graph["success"] == true
        && nodes.len() == roots.len()
        && actual == roots.iter().map(String::as_str).collect()
}
fn route_paths_verified(graph: &Value) -> bool {
    graph["coverage"]["route_semantics"] == "literal_path_only"
}
fn complete(graph: &Value) -> bool {
    route_paths_verified(graph)
        && graph["coverage"]["scope"] == "recorded_deterministic_index"
        && graph["coverage"]["read_complete"] == true
        && graph["coverage"]["observation_complete"] == true
}
fn labels(edge: &Value) -> Vec<&Value> {
    if let Some(items) = edge["labels"].as_array().filter(|items| !items.is_empty()) {
        items.iter().collect()
    } else {
        edge.get("label").into_iter().collect()
    }
}

impl State {
    pub(super) fn sync(&mut self, key: Option<Key>) {
        if self.key == key {
            return;
        }
        // Never adopt a result after navigation/scope change, but drain its bounded read.
        let running = self.running.take();
        *self = Self {
            key,
            running,
            ..Self::default()
        };
    }
    fn start(&mut self, job: Job, install: Install, ctx: &egui::Context) {
        if self.running.is_some() {
            return;
        }
        let Some(key) = self.key else {
            return;
        };
        let payload = match &job {
            Job::Inventory => view_request("Projects", "", ""),
            Job::Graph(roots) => request("architecture_graph", json!({"roots": roots})),
        };
        self.attempted = true;
        self.error = None;
        self.graph = None;
        self.shown = 16;
        if matches!(&job, Job::Inventory) {
            self.loaded = false;
        }
        let (sender, receiver) = mpsc::channel();
        self.running = Some(Running { key, job, receiver });
        let ctx = ctx.clone();
        thread::spawn(move || {
            let _ = sender.send(install.call(&payload, |_| {}));
            ctx.request_repaint();
        });
    }
    fn receive(&mut self) {
        let Some(running) = self.running.as_ref() else {
            return;
        };
        let result = match running.receiver.try_recv() {
            Ok(result) => result,
            Err(mpsc::TryRecvError::Empty) => return,
            Err(mpsc::TryRecvError::Disconnected) => {
                Err("Architecture read ended unexpectedly.".into())
            }
        };
        let running = self.running.take().expect("pending read");
        if self.key != Some(running.key) {
            return;
        }
        let result = result.and_then(|value| match running.job {
            Job::Inventory => global_tasks::registered_inventory(&value)
                .map(|(projects, excluded)| {
                    self.projects = projects;
                    self.excluded = excluded;
                    self.selected
                        .retain(|root| self.projects.contains_key(root));
                    self.loaded = true;
                })
                .map_err(str::to_owned),
            Job::Graph(roots) => {
                if same_scope(&value, &roots) && self.selected.iter().eq(roots.iter()) {
                    self.graph = Some(value);
                    Ok(())
                } else {
                    Err("Architecture response does not match the selected projects.".into())
                }
            }
        });
        if let Err(error) = result {
            self.error = Some(feedback::Failure::new(VIEW, &error).detail().to_owned());
        }
    }
}

impl Desktop {
    fn architecture_key(&self) -> Option<Key> {
        (self.current() == VIEW).then_some((self.scope_id, self.view_id))
    }
    fn architecture_allowed(&self) -> bool {
        self.service == Some(true)
            && self.can_edit_context()
            && self.operations.is_empty()
            && !self.inventory_prefetch_pending()
    }
    pub(super) fn poll_architecture(&mut self, ctx: &egui::Context) {
        let key = self.architecture_key();
        self.architecture.sync(key);
        self.architecture.receive();
        #[cfg(test)]
        if self.test_transport.is_some() {
            return;
        }
        if key.is_some() && self.architecture_allowed() && !self.architecture.attempted {
            self.architecture
                .start(Job::Inventory, self.install.clone(), ctx);
        }
    }
    pub(super) fn refresh_architecture(&mut self, ctx: &egui::Context) {
        let key = self.architecture_key();
        self.architecture.sync(key);
        if self.architecture_allowed() {
            let job = if self.architecture.graph.is_some() && self.architecture.selected.len() >= 2
            {
                Job::Graph(self.architecture.selected.iter().cloned().collect())
            } else {
                Job::Inventory
            };
            self.architecture.start(job, self.install.clone(), ctx);
        }
    }
    pub(super) fn render_architecture_technical(&self, ui: &mut egui::Ui) {
        if let Some(graph) = self.architecture.graph.as_ref() {
            let safe = inspector::sanitized_record(graph);
            let text = serde_json::to_string_pretty(&safe).unwrap_or_default();
            ui.code(text.chars().take(100_000).collect::<String>());
        } else {
            ui.label(tr(self.locale, "No architecture graph loaded.", "Graf architektury není načten."));
        }
    }

    pub(super) fn render_architecture(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        let allowed = self.architecture_allowed();
        ui.heading(tr(locale, VIEW, "Vazby mezi projekty"));
        ui.label(tr(locale, "Compare recorded package names and route paths. Links are undirected observations, not proof of dependencies or communication. A shared path is not necessarily the same HTTP operation.", "Porovnání evidovaných názvů balíčků a cest tras. Vazby jsou nesměrová pozorování, nikoli důkaz závislostí nebo komunikace. Stejná cesta nemusí označovat stejnou HTTP operaci."));
        let refresh_enabled = self.architecture.running.is_none()
            && self.can_edit_context()
            && self.busy.is_none()
            && self.operations.is_empty()
            && !self.inventory_prefetch_pending();
        let idle = self.architecture.running.is_none() && allowed;
        let mut refresh = false;
        ui.horizontal_wrapped(|ui| {
            let refresh_button = ui
                .add_enabled(
                    refresh_enabled,
                    egui::Button::new(tr(locale, "Refresh", "Obnovit")),
                )
                .on_hover_text(tr(
                    locale,
                    "Refresh project inventory or check Hub connectivity.",
                    "Obnoví seznam projektů nebo ověří spojení s Hubem.",
                ));
            if refresh_button.clicked() {
                refresh = true;
            }
            if ui
                .add_enabled(
                    idle && self.architecture.loaded && self.architecture.selected.len() >= 2,
                    egui::Button::new(tr(
                        locale,
                        "Analyze recorded links",
                        "Analyzovat evidované vazby",
                    )),
                )
                .clicked()
            {
                self.architecture.start(
                    Job::Graph(self.architecture.selected.iter().cloned().collect()),
                    self.install.clone(),
                    ctx,
                );
            }
            if self.architecture.running.is_some() {
                ui.spinner();
                ui.label(tr(locale, "Reading…", "Načítání…"));
            } else if !allowed {
                ui.weak(tr(
                    locale,
                    "Hub is busy or unavailable.",
                    "Hub je zaneprázdněný nebo nedostupný.",
                ));
            }
        });
        if refresh {
            if allowed {
                self.refresh_architecture(ctx);
            } else {
                self.submit(
                    ctx,
                    "Check service".into(),
                    request("probe", json!({"inventory_watch": true})),
                );
            }
        }
        let state = &mut self.architecture;
        if let Some(error) = &state.error {
            ui.colored_label(ui.visuals().error_fg_color, error);
        }
        if !state.loaded {
            return;
        }
        if state.projects.is_empty() {
            ui.label(tr(
                locale,
                "No available registered roots.",
                "Žádné dostupné registrované složky.",
            ));
        }
        ui.label(format!(
            "{}: {}/{} (min 2)",
            tr(locale, "Selected projects", "Vybrané projekty"),
            state.selected.len(),
            MAX_ROOTS
        ));
        let mut changed = false;
        egui::CollapsingHeader::new(tr(
            locale,
            "Choose projects (paths distinguish identical names)",
            "Vybrat projekty (cesty rozlišují stejné názvy)",
        ))
        .default_open(state.graph.is_none())
        .show(ui, |ui| {
            for (root, name) in &state.projects {
                let mut selected = state.selected.contains(root);
                if ui
                    .add_enabled(
                        idle && (selected || state.selected.len() < MAX_ROOTS),
                        egui::Checkbox::new(&mut selected, format!("{}  —  {}", name, root)),
                    )
                    .changed()
                {
                    if selected {
                        state.selected.insert(root.clone());
                    } else {
                        state.selected.remove(root);
                    }
                    changed = true;
                }
            }
        });
        if changed {
            state.graph = None;
            state.filter.clear();
        }
        if !state.excluded.is_empty() {
            egui::CollapsingHeader::new(format!(
                "{} ({})",
                tr(locale, "Excluded roots", "Vynechané složky"),
                state.excluded.len()
            ))
            .show(ui, |ui| {
                for (root, reason) in &state.excluded {
                    let why = match *reason {
                        "Missing root identity" => tr(locale, *reason, "Chybí identita složky"),
                        "Duplicate registered root" => tr(locale, *reason, "Duplicitní složka"),
                        "Metadata only" => tr(locale, *reason, "Pouze metadata"),
                        "Missing folder" => tr(locale, *reason, "Chybějící složka"),
                        "Batch limit; open project separately" => {
                            tr(locale, *reason, "Limit seznamu")
                        }
                        _ => tr(
                            locale,
                            "Availability not confirmed",
                            "Dostupnost nepotvrzena",
                        ),
                    };
                    ui.label(format!("{}: {}", root, why));
                }
            });
        }
        let Some(graph) = &state.graph else {
            return;
        };
        ui.separator();
        ui.heading(tr(
            locale,
            "Recorded index snapshot",
            "Snímek evidovaného indexu",
        ));
        ui.horizontal_wrapped(|ui| {
            ui.label(format!(
                "{}: {}",
                tr(locale, "Shared package names", "Společné názvy balíčků"),
                count(locale, &graph["shared_packages"])
            ));
            ui.label(format!(
                "{}: {}",
                tr(locale, "Shared route paths", "Společné cesty tras"),
                if route_paths_verified(graph) {
                    count(locale, &graph["shared_routes"])
                } else {
                    tr(locale, "Unknown", "Neznámé").into()
                }
            ));
        });
        ui.label(if complete(graph) {
            tr(
                locale,
                "Recorded snapshot read complete. Current source freshness is unknown.",
                "Načtení evidovaného snímku je úplné. Aktuálnost zdrojů není potvrzena.",
            )
        } else {
            tr(
                locale,
                "Partial or unknown coverage. Missing observations are not proof of absence.",
                "Neúplné nebo neznámé pokrytí. Chybějící pozorování nejsou důkazem neexistence.",
            )
        });
        let routes_verified = route_paths_verified(graph);
        if !routes_verified {
            ui.weak(tr(
                locale,
                "This Hub has not confirmed literal route semantics. Route connections are hidden.",
                "Hub nepotvrdil význam cest tras. Vazby tras jsou skryté.",
            ));
        }
        let roots: Vec<_> = state.selected.iter().collect();
        let edges: Vec<_> = rows(graph, "edges")
            .iter()
            .filter(|edge| routes_verified || edge["type"] != "shared_route")
            .collect();
        let examples: BTreeMap<_, _> = rows(graph, "evidence")
            .iter()
            .map(|row| {
                (
                    (txt(&row["root"]), txt(&row["type"]), txt(&row["label"])),
                    row,
                )
            })
            .collect();
        let coverage = rows(&graph["coverage"], "roots");
        let name = |root: &str| {
            roots
                .iter()
                .position(|candidate| candidate.as_str() == root)
                .map(|ix| {
                    format!(
                        "{} · {}",
                        ix + 1,
                        state.projects.get(root).map(String::as_str).unwrap_or(root)
                    )
                })
                .unwrap_or_else(|| root.to_owned())
        };
        if ui.available_width() >= 360. && roots.len() >= 2 {
            let (rect, _) = ui
                .allocate_exact_size(egui::vec2(ui.available_width(), 184.), egui::Sense::hover());
            let center = rect.center();
            let radius = (rect.height() * 0.39).min(rect.width() * 0.4);
            let pos = |i: usize| {
                let a = std::f32::consts::TAU * i as f32 / roots.len() as f32
                    - std::f32::consts::FRAC_PI_2;
                center + egui::vec2(a.cos(), a.sin()) * radius
            };
            let painter = ui.painter_at(rect);
            for edge in &edges {
                if let (Some(a), Some(b)) = (
                    roots.iter().position(|r| r.as_str() == txt(&edge["from"])),
                    roots.iter().position(|r| r.as_str() == txt(&edge["to"])),
                ) {
                    painter.line_segment(
                        [pos(a), pos(b)],
                        egui::Stroke::new(1.5, ui.visuals().weak_text_color()),
                    );
                }
            }
            for i in 0..roots.len() {
                painter.circle_filled(pos(i), 13., ui.visuals().widgets.inactive.bg_fill);
                painter.circle_stroke(
                    pos(i),
                    13.,
                    egui::Stroke::new(1., ui.visuals().text_color()),
                );
                painter.text(
                    pos(i),
                    egui::Align2::CENTER_CENTER,
                    (i + 1).to_string(),
                    egui::FontId::proportional(12.),
                    ui.visuals().text_color(),
                );
            }
        }
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()
            .map(|time| time.as_secs_f64());
        for root in &roots {
            ui.group(|ui| {
                ui.strong(name(root));
                ui.weak(root.as_str());
                let entry = coverage
                    .iter()
                    .find(|row| row["root"].as_str() == Some(root.as_str()));
                let Some(entry) = entry else {
                    ui.label(tr(locale, "Coverage unknown", "Pokrytí neznámé"));
                    return;
                };
                let state_label = match entry["recorded_index_state"]
                    .as_str()
                    .or_else(|| entry["index_state"].as_str())
                {
                    Some("recorded") => tr(locale, "Recorded", "Evidováno"),
                    Some("partial") => tr(locale, "Partial", "Neúplné"),
                    Some("unrecorded") => tr(locale, "Not recorded", "Neevidováno"),
                    _ => tr(locale, "Unknown", "Neznámé"),
                };
                let read = match entry["read_state"].as_str() {
                    Some("observed") => tr(locale, "Read", "Načteno"),
                    Some("partial") => tr(locale, "Partial read", "Částečně načteno"),
                    _ => tr(locale, "Unavailable", "Nedostupné"),
                };
                ui.label(format!(
                    "{} · {} · {}: {}",
                    state_label,
                    read,
                    tr(locale, "Indexed file rows", "Řádky indexu souborů"),
                    count(locale, &entry["indexed_file_rows"])
                ));
                let manifest = match entry["manifest_scan_recorded"].as_bool() {
                    Some(true) => tr(locale, "Recorded", "Evidováno"),
                    Some(false) => tr(locale, "Not recorded", "Neevidováno"),
                    None => tr(locale, "Unknown", "Neznámé"),
                };
                ui.weak(format!(
                    "{}: {} · {}: {}",
                    tr(locale, "Manifest scan", "Sken manifestu"),
                    manifest,
                    tr(locale, "Index generation", "Generace indexu"),
                    count(locale, &entry["generation"])
                ));
                ui.weak(format!(
                    "{}: {}",
                    tr(locale, "Index updated", "Index aktualizován"),
                    index_age(locale, &entry["index_updated_at"], now)
                ));
                ui.horizontal_wrapped(|ui| {
                    for (field, label) in [
                        ("packages", tr(locale, "Packages", "Balíčky")),
                        ("routes", tr(locale, "Routes", "Trasy")),
                        ("entrypoints", tr(locale, "Entry points", "Vstupní body")),
                    ] {
                        if field == "routes" && !routes_verified {
                            ui.label(format!("{}: {}", label, tr(locale, "Unknown", "Neznámé")));
                            continue;
                        }
                        let item = &entry["collections"][field];
                        let suffix = match item["truncated"].as_bool() {
                            Some(true) => tr(locale, " · capped", " · limit"),
                            Some(false) => "",
                            None => " · ?",
                        };
                        ui.label(format!(
                            "{}: {}/{}{}",
                            label,
                            count(locale, &item["returned"]),
                            count(locale, &item["limit"]),
                            suffix
                        ));
                    }
                });
                if routes_verified {
                    let routes = &entry["collections"]["routes"];
                    ui.weak(format!(
                        "{}: {} · {}: {}",
                        tr(locale, "Legacy path labels", "Starší záznamy cest"),
                        count(locale, &routes["legacy_path_fallback_labels"]),
                        tr(
                            locale,
                            "Invalid route rows ignored",
                            "Vynechané neplatné řádky tras"
                        ),
                        count(locale, &routes["ignored_invalid_rows"])
                    ));
                }
                for error in rows(entry, "errors") {
                    ui.colored_label(
                        ui.visuals().error_fg_color,
                        format!("{}: {}", safe(&error["stage"]), safe(&error["error_class"])),
                    );
                }
            });
        }
        ui.separator();
        ui.heading(tr(
            locale,
            "Observed connections and index evidence",
            "Evidované vazby a doklady v indexu",
        ));
        if edges.is_empty() {
            ui.label(tr(
                locale,
                "No shared evidence returned.",
                "Nebyl nalezen společný doklad.",
            ));
            return;
        }
        let filter_response = ui.add(egui::TextEdit::singleline(&mut state.filter).hint_text(tr(
            locale,
            "Filter project, package or route",
            "Filtrovat projekt, balíček nebo trasu",
        )));
        if ctx.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F)) {
            filter_response.request_focus();
            filter_response.scroll_to_me(None);
        }
        if filter_response.changed() {
            state.shown = 16;
        }
        let filter = state.filter.to_lowercase();
        let filtered: Vec<_> = edges
            .iter()
            .filter(|edge| {
                filter.is_empty()
                    || name(txt(&edge["from"])).to_lowercase().contains(&filter)
                    || name(txt(&edge["to"])).to_lowercase().contains(&filter)
                    || labels(edge)
                        .iter()
                        .any(|label| txt(label).to_lowercase().contains(&filter))
            })
            .collect();
        ui.weak(format!("{} / {}", filtered.len(), edges.len()));
        for (ix, edge) in filtered.iter().take(state.shown).enumerate() {
            let a = txt(&edge["from"]);
            let b = txt(&edge["to"]);
            let kind = if edge["type"] == "shared_package" {
                tr(locale, "Shared package", "Společný balíček")
            } else if edge["type"] == "shared_route" {
                tr(locale, "Shared route path", "Společná cesta trasy")
            } else {
                tr(locale, "Unknown type", "Neznámý typ")
            };
            let labels = labels(edge);
            egui::CollapsingHeader::new(format!(
                "{} ↔ {} · {} ({})",
                name(a),
                name(b),
                kind,
                labels.len()
            ))
            .id_salt(("architecture_edge", ix))
            .show(ui, |ui| {
                for label in labels.iter().filter(|label| {
                    filter.is_empty()
                        || txt(label).to_lowercase().contains(&filter)
                        || name(a).to_lowercase().contains(&filter)
                        || name(b).to_lowercase().contains(&filter)
                }) {
                    ui.strong(safe(label));
                    for root in [a, b] {
                        let example = examples.get(&(root, txt(&edge["type"]), txt(label)));
                        ui.label(format!(
                            "{}: {}",
                            name(root),
                            example
                                .map(|row| {
                                    let path = safe(&row["path"]);
                                    if edge["type"] == "shared_route" {
                                        let method = row["method"]
                                            .as_str()
                                            .filter(|m| !m.is_empty())
                                            .map(|_| safe(&row["method"]))
                                            .unwrap_or_else(|| {
                                                tr(locale, "Method unknown", "Metoda neznámá")
                                                    .into()
                                            });
                                        format!("{} · {}", path, method)
                                    } else {
                                        path
                                    }
                                })
                                .unwrap_or_else(|| tr(
                                    locale,
                                    "Example unavailable",
                                    "Doklad nedostupný"
                                )
                                .into())
                        ));
                    }
                }
            });
        }
        if filtered.len() > state.shown
            && ui
                .button(tr(locale, "Show more connections", "Zobrazit další vazby"))
                .clicked()
        {
            state.shown += 16;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn offline_refresh_click_checks_hub_connection() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.service = Some(false);
        (app.page, app.view) = view_destination(VIEW).expect("architecture view");
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 600.0),
                    )),
                    focused: true,
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .expect("accessibility tree")
            .nodes
            .into_iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Refresh")
                    && !node.is_disabled()
            })
            .and_then(|(_, node)| node.bounds())
            .expect("enabled Refresh button");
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
        let expected = request("probe", json!({"inventory_watch": true}));
        assert_eq!(
            app.operations.last().expect("Hub connectivity probe").key,
            request_operation_key(&expected).0
        );
    }

    #[test]
    fn populated_graph_keyboard_filter_receives_text() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.service = Some(false);
        app.architecture.loaded = true;
        app.architecture.shown = 32;
        app.architecture.graph = Some(json!({
            "edges": [
                {"type": "shared_package", "from": "a", "to": "b", "labels": ["needle"]},
                {"type": "shared_package", "from": "a", "to": "c", "labels": ["other"]}
            ]
        }));
        let frame = |app: &mut Desktop, events| {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(900.0, 600.0),
                    )),
                    focused: true,
                    events,
                    ..Default::default()
                },
                |ui| {
                    let ctx = ui.ctx().clone();
                    app.render_architecture(ui, &ctx);
                },
            );
        };
        frame(&mut app, vec![]);
        frame(&mut app, vec![egui::Event::Key {
            key: egui::Key::F,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::COMMAND,
        }]);
        frame(&mut app, vec![egui::Event::Text("needle".into())]);
        assert_eq!(app.architecture.filter, "needle");
        assert_eq!(app.architecture.shown, 16);
    }

    #[test]
    fn numeric_index_timestamp_displays_age_or_explicit_unknown() {
        assert_eq!(
            index_age(settings::Locale::English, &json!(940.0), Some(1000.0)),
            "1 min ago"
        );
        assert_eq!(
            index_age(settings::Locale::Czech, &json!(940.0), Some(1000.0)),
            records::localized_relative_time(
                settings::Locale::Czech,
                "updated_at",
                &json!(940.0),
                Some(1000.0)
            )
            .unwrap()
        );
        for value in [Value::Null, json!(0), json!(-10), json!("invalid")] {
            assert_eq!(
                index_age(settings::Locale::English, &value, Some(1000.0)),
                "Unknown"
            );
        }
        assert_eq!(
            index_age(settings::Locale::Czech, &json!(940.0), None),
            "Neznámé"
        );
    }
    #[test]
    fn recorded_scope_and_unknown_coverage() {
        let roots = vec!["a".to_owned(), "b".to_owned()];
        let mut graph =
            json!({"success": true, "nodes": [{"root":"a"}, {"root":"b"}], "edges": []});
        assert!(same_scope(&graph, &roots));
        assert!(!complete(&graph));
        graph["coverage"] = json!({"scope":"recorded_deterministic_index","read_complete":true,"observation_complete":false});
        assert!(!route_paths_verified(&graph));
        graph["coverage"]["route_semantics"] = "literal_path_only".into();
        assert!(route_paths_verified(&graph));
        assert!(!complete(&graph));
        graph["coverage"]["observation_complete"] = true.into();
        assert!(complete(&graph));
        graph["nodes"][1]["root"] = "a".into();
        assert!(!same_scope(&graph, &roots));
    }
}
