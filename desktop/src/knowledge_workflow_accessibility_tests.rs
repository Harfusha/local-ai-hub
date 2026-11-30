use super::{choice_labels, Choice};
use serde_json::json;

#[test]
fn knowledge_choice_labels_are_distinguishable_without_exposing_internal_ids() {
    let choices = [
        Choice {
            id: "task-private-a91f".into(),
            title: "Repair retrieval results".into(),
            status: "active".into(),
            detail: json!({}),
        },
        Choice {
            id: "task-private-b72c".into(),
            title: "Repair retrieval results".into(),
            status: "active".into(),
            detail: json!({}),
        },
    ];

    let labels = choice_labels(&choices, "");

    assert_eq!(
        labels,
        [
            "Repair retrieval results · active · option 1 of 2",
            "Repair retrieval results · active · option 2 of 2",
        ]
    );
    for (choice, label) in choices.iter().zip(labels) {
        assert!(!label.contains(&choice.id));
        assert!(!label.contains("private"));
    }
}
