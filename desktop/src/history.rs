//! Bounded, project-local navigation. Entries identify views, never stored writes.
use super::*;

type Destination = (usize, usize);
const LIMIT: usize = 64;

#[derive(Clone, Copy)]
pub(super) enum Direction {
    Back,
    Forward,
}

#[derive(Default)]
pub(super) struct History {
    recent: VecDeque<Destination>,
    back: VecDeque<Destination>,
    forward: VecDeque<Destination>,
    pub(super) project_list_filter: Option<String>,
}

impl History {
    fn remember(&mut self, from: Destination) {
        self.recent.retain(|entry| *entry != from);
        self.recent.push_front(from);
        // Keep one spare because revisiting a view can make it current again.
        self.recent.truncate(6);
    }

    pub(super) fn recent_views(&self, current: Destination) -> impl Iterator<Item = Destination> + '_ {
        self.recent.iter().copied().filter(move |entry| *entry != current).take(5)
    }

    pub(super) fn record(&mut self, from: Destination, to: Destination) {
        if from != to {
            self.remember(from);
            Self::push(&mut self.back, from);
            self.forward.clear();
        }
    }

    pub(super) fn target(&self, direction: Direction) -> Option<Destination> {
        match direction {
            Direction::Back => self.back.back().copied(),
            Direction::Forward => self.forward.back().copied(),
        }
    }

    fn traversed(&mut self, direction: Direction, from: Destination) {
        self.remember(from);
        let (source, destination) = match direction {
            Direction::Back => (&mut self.back, &mut self.forward),
            Direction::Forward => (&mut self.forward, &mut self.back),
        };
        source.pop_back();
        Self::push(destination, from);
    }

    fn push(stack: &mut VecDeque<Destination>, destination: Destination) {
        if stack.back() != Some(&destination) {
            stack.push_back(destination);
        }
        while stack.len() > LIMIT {
            stack.pop_front();
        }
    }
}

impl Desktop {
    pub(super) fn navigate_history(&mut self, direction: Direction) -> bool {
        let Some((page, view)) = self.history.target(direction) else {
            return false;
        };
        let from = (self.page, self.view);
        // A confirmation or a full draft cache can refuse navigation. Consume
        // the history entry only after the ordinary preservation path succeeds.
        if !self.navigate_to(page, view, false) {
            return false;
        }
        self.history.traversed(direction, from);
        true
    }

    pub(super) fn open_history(&mut self, ctx: &egui::Context, direction: Direction) {
        if self.navigate_history(direction) {
            let restore_project_row =
                egui::Id::unique(("restore_project_row", self.scope_id));
            let restore_overview_row =
                egui::Id::unique(("restore_overview_row", self.scope_id));
            let restore_overview_row_input_grace =
                egui::Id::unique(("restore_overview_row_input_grace", self.scope_id));
            if matches!(direction, Direction::Back) && self.current() == "Projects" {
                ctx.data_mut(|data| data.insert_temp(restore_project_row, true));
            } else {
                ctx.data_mut(|data| data.remove::<bool>(restore_project_row));
            }
            if matches!(direction, Direction::Back) && self.current() == "Overview" {
                ctx.data_mut(|data| data.insert_temp(restore_overview_row, true));
                ctx.data_mut(|data| data.insert_temp(restore_overview_row_input_grace, true));
            } else {
                ctx.data_mut(|data| data.remove::<bool>(restore_overview_row));
                ctx.data_mut(|data| data.remove::<bool>(restore_overview_row_input_grace));
            }
            self.read_after_navigation(ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn visit(app: &mut Desktop, view: &str) {
        let (page, index) = view_destination(view).unwrap();
        assert!(app.navigate(page, index));
    }

    #[test]
    fn back_and_forward_restore_view_filters_selection_and_unsaved_task() {
        let mut app = Desktop::new();
        app.installation_open = false;
        app.repo = "/workspace/project".into();
        visit(&mut app, "Tasks");
        app.entity = "task_exact".into();
        app.filter = "parser failure".into();
        app.goal = "Keep this unsaved goal".into();
        app.criteria = "Keep the criterion\nwith its draft".into();
        visit(&mut app, "Trace index");
        app.entity = "trace_exact".into();
        app.filter = "failed route".into();
        assert!(app.navigate_history(Direction::Back));
        assert_eq!(app.current(), "Tasks");
        assert_eq!(app.entity, "task_exact");
        assert_eq!(app.filter, "parser failure");
        assert_eq!(app.goal, "Keep this unsaved goal");
        assert!(app.task_form_dirty());
        assert!(app.navigate_history(Direction::Forward));
        assert_eq!(app.current(), "Trace index");
        assert_eq!(app.entity, "trace_exact");
        assert_eq!(app.filter, "failed route");
    }

    #[test]
    fn project_row_restore_signal_only_applies_to_back_navigation_into_projects() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.installation_open = false;
        app.inventory_loaded_at = Some(std::time::Instant::now());
        visit(&mut app, "Projects");
        visit(&mut app, "Tasks");
        let restore = egui::Id::unique(("restore_project_row", app.scope_id));

        app.open_history(&ctx, Direction::Back);
        assert_eq!(app.current(), "Projects");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), Some(true));

        app.pending = Some(Pending {
            label: "Save".into(),
            payload: json!({}),
        });
        app.open_history(&ctx, Direction::Forward);
        assert_eq!(app.current(), "Projects");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), Some(true));

        app.pending = None;
        app.open_history(&ctx, Direction::Forward);
        assert_eq!(app.current(), "Tasks");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), None);

        app.open_history(&ctx, Direction::Back);
        assert_eq!(app.current(), "Projects");
        app.open_history(&ctx, Direction::Back);
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), None);
        ctx.data_mut(|data| data.insert_temp(restore, true));
        app.open_history(&ctx, Direction::Forward);
        assert_eq!(app.current(), "Projects");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), None);
    }

    #[test]
    fn overview_row_restore_signal_is_one_shot_scoped_and_requires_a_successful_back() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Overview");
        app.snapshot = Some(json!({"success":true,"hub_online":true}));
        app.snapshot_view = "Overview".into();
        app.inventory_loaded_at = Some(std::time::Instant::now());
        visit(&mut app, "Tasks");
        let restore = egui::Id::unique(("restore_overview_row", app.scope_id));

        app.open_history(&ctx, Direction::Back);
        assert_eq!(app.current(), "Overview");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), Some(true));

        app.pending = Some(Pending {
            label: "Save".into(),
            payload: json!({}),
        });
        app.open_history(&ctx, Direction::Back);
        assert_eq!(app.current(), "Overview");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), Some(true));

        app.pending = None;
        app.open_history(&ctx, Direction::Forward);
        assert_eq!(app.current(), "Tasks");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), None);

        app.open_history(&ctx, Direction::Back);
        assert_eq!(app.current(), "Overview");
        assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(restore)), Some(true));
        app.reset_scope();
        let next_scope_restore =
            egui::Id::unique(("restore_overview_row", app.scope_id));
        assert_eq!(
            ctx.data_mut(|data| data.get_temp::<bool>(next_scope_restore)),
            None
        );
    }

    #[test]
    fn returning_from_plans_reopens_only_an_open_dirty_task_editor() {
        for editing in [true, false] {
            let mut app = Desktop::new();
        app.installation_open = false;
            app.repo = "/workspace/beta".into();
            visit(&mut app, "Tasks");
            app.entity = "task_b".into();
            app.task_query = "import".into();
            app.goal = "Keep draft 42".into();
            app.shell.expanded_actions = editing;
            visit(&mut app, "Plans");
            assert!(!app.shell.expanded_actions);
            assert!(app.navigate_history(Direction::Back));
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.repo, "/workspace/beta");
            assert_eq!(app.entity, "task_b");
            assert_eq!(app.task_query, "import");
            assert_eq!(app.goal, "Keep draft 42");
            assert_eq!(app.shell.open_plan_editor, editing);
            assert_eq!(app.shell.expanded_actions, editing);
        }
    }

    #[test]
    fn a_new_destination_after_going_back_replaces_forward_history() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Tasks");
        visit(&mut app, "Trace index");
        assert!(app.navigate_history(Direction::Back));
        visit(&mut app, "Tasks"); // Selecting the active view is not a new visit.
        assert!(app.history.target(Direction::Forward).is_some());
        visit(&mut app, "Knowledge");
        assert!(app.history.target(Direction::Forward).is_none());
        assert!(app.navigate_history(Direction::Back));
        assert_eq!(app.current(), "Tasks");
    }

    #[test]
    fn task_and_run_searches_keep_their_own_server_filters_and_page_cursors() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Tasks");
        app.task_query = "parser".into();
        app.task_status = "active".into();
        app.task_limit = 25;
        app.task_offset = 25;
        app.task_back = vec![0];
        visit(&mut app, "Run history");
        assert_eq!(app.task_query, "");
        assert_eq!(app.task_offset, 0);
        app.task_query = "release".into();
        app.task_status = "completed".into();
        app.history_cursor = 812;
        assert!(app.navigate_history(Direction::Back));
        assert_eq!(app.task_query, "parser");
        assert_eq!(app.task_status, "active");
        assert_eq!(app.task_limit, 25);
        assert_eq!(app.task_offset, 25);
        assert_eq!(app.task_back, vec![0]);
        assert_eq!(app.history_cursor, 0);
        assert!(app.navigate_history(Direction::Forward));
        assert_eq!(app.task_query, "release");
        assert_eq!(app.task_status, "completed");
        assert_eq!(app.history_cursor, 812);
    }

    #[test]
    fn request_and_telemetry_history_keep_their_own_pages_when_navigating() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Requests");
        app.telemetry_limit = 50;
        app.telemetry_page_older(800);
        app.telemetry_page_older(700);
        let requests = json!({"timeline":[{"id":650}],"next_cursor":650,"has_more":true});
        app.snapshot = Some(requests.clone());
        app.snapshot_view = "Requests".into();

        visit(&mut app, "Telemetry history");
        assert_eq!(
            app.telemetry_before, 0,
            "a new history starts at its newest page"
        );
        assert_eq!(app.telemetry_limit, 100);
        assert!(app.telemetry_page_back.is_empty());
        app.telemetry_limit = 250;
        app.telemetry_page_older(450);
        let telemetry = json!({"timeline":[{"id":400}],"next_cursor":400,"has_more":true});
        app.snapshot = Some(telemetry.clone());
        app.snapshot_view = "Telemetry history".into();

        assert!(app.navigate_history(Direction::Back));
        assert_eq!(app.snapshot.as_ref(), Some(&requests));
        assert_eq!(app.telemetry_before, 700);
        assert_eq!(app.telemetry_limit, 50);
        assert_eq!(app.telemetry_page_back, vec![0, 800]);
        assert!(app.telemetry_page_newer());
        assert_eq!(app.telemetry_before, 800);

        assert!(app.navigate_history(Direction::Forward));
        assert_eq!(app.snapshot.as_ref(), Some(&telemetry));
        assert_eq!(app.telemetry_before, 450);
        assert_eq!(app.telemetry_limit, 250);
        assert_eq!(app.telemetry_page_back, vec![0]);
    }

    #[test]
    fn an_evicted_history_cannot_reuse_another_views_cursor() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Requests");
        app.telemetry_page_older(200);
        visit(&mut app, "Telemetry history");
        app.telemetry_page_older(900);
        app.view_cache.clear();

        assert!(app.navigate_history(Direction::Back));
        assert_eq!(app.telemetry_before, 0);
        assert!(app.telemetry_page_back.is_empty());
    }

    #[test]
    fn confirmations_and_scope_changes_cannot_replay_old_navigation() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Tasks");
        let target = app.history.target(Direction::Back);
        app.pending = Some(Pending {
            label: "Save".into(),
            payload: json!({}),
        });
        assert!(!app.navigate_history(Direction::Back));
        assert_eq!(app.history.target(Direction::Back), target);
        assert_eq!(app.current(), "Tasks");
        app.pending = None;
        app.reset_scope();
        assert!(app.history.target(Direction::Back).is_none());
        assert!(app.history.target(Direction::Forward).is_none());
        assert!(!app.navigate_history(Direction::Back));
    }

    #[test]
    fn a_full_dirty_cache_does_not_consume_a_back_entry() {
        let mut app = Desktop::new();
        app.installation_open = false;
        visit(&mut app, "Tasks");
        app.goal = "x".repeat(MAX_VIEW_CACHE_BYTES + 1);
        let target = app.history.target(Direction::Back);
        assert!(!app.navigate_history(Direction::Back));
        assert_eq!(app.current(), "Tasks");
        assert_eq!(app.history.target(Direction::Back), target);
        assert_eq!(app.goal.len(), MAX_VIEW_CACHE_BYTES + 1);
    }

    #[test]
    fn history_has_a_fixed_bound_and_ignores_repeat_selections() {
        let mut history = History::default();
        for index in 0..100 {
            history.record((0, index), (0, index + 1));
        }
        history.record((0, 100), (0, 100));
        assert_eq!(history.back.len(), LIMIT);
        assert_eq!(history.target(Direction::Back), Some((0, 99)));
        assert_eq!(history.back.front(), Some(&(0, 36)));
    }
}
