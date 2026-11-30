use crate::records::{request_matches, request_outcome};
use serde_json::json;

#[test]
fn request_history_separates_unknown_outcomes_from_failures() {
    let unknown = json!({
        "success": false,
        "status_code": 503,
        "error_type": "outcome_unknown",
    });
    assert_eq!(request_outcome(&unknown), "Outcome unknown · HTTP 503");
    assert!(request_matches(&unknown, "outcome_unknown", ""));
    assert!(!request_matches(&unknown, "failed", ""));
    assert!(request_matches(&unknown, "5xx", ""));

    let failed = json!({
        "success": false,
        "status_code": 503,
        "error_type": "http_error",
    });
    assert_eq!(request_outcome(&failed), "Failed · HTTP 503");
    assert!(request_matches(&failed, "failed", ""));
    assert!(!request_matches(&failed, "outcome_unknown", ""));
}
