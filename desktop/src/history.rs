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
    back: VecDeque<Destination>,
    forward: VecDeque<Destination>,
}

impl History {
    pub(super) fn record(&mut self, from: Destination, to: Destination) {
        if from != to {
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
        if self.navigate_history(direction)
            && self.snapshot.is_none()
            && (!needs_repository(self.current()) || !self.repo.is_empty())
        {
            self.refresh(ctx);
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
    fn a_new_destination_after_going_back_replaces_forward_history() {
        let mut app = Desktop::new();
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
    fn confirmations_and_scope_changes_cannot_replay_old_navigation() {
        let mut app = Desktop::new();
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
