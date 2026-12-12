use std::collections::BTreeMap;

use serde_json::Value;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum LineCounts {
    Unavailable,
    Binary,
    Text { added: u64, removed: u64 },
}

#[derive(Clone, Debug)]
pub(super) struct ChangedFile {
    pub(super) status: String,
    pub(super) staged: LineCounts,
    pub(super) unstaged: LineCounts,
    pub(super) committed: LineCounts,
}

fn line_counts(value: Option<&Value>) -> LineCounts {
    let Some(value) = value else {
        return LineCounts::Unavailable;
    };
    let Some(pair) = value.as_array() else {
        return LineCounts::Unavailable;
    };
    if pair.len() != 2 {
        return LineCounts::Unavailable;
    }
    if pair[0].is_null() && pair[1].is_null() {
        return LineCounts::Binary;
    }
    match (pair[0].as_u64(), pair[1].as_u64()) {
        (Some(added), Some(removed)) => LineCounts::Text { added, removed },
        _ => LineCounts::Unavailable,
    }
}

pub(super) fn change_file_catalog(value: &Value) -> BTreeMap<String, ChangedFile> {
    let mut files = BTreeMap::new();
    let Some(clusters) = value.get("clusters").and_then(Value::as_array) else {
        return files;
    };

    for cluster in clusters {
        let Some(changes) = cluster.get("changes").and_then(Value::as_array) else {
            continue;
        };
        for change in changes {
            let Some(path) = change.get("path").and_then(Value::as_str) else {
                continue;
            };
            let Some(status) = change.get("status").and_then(Value::as_str) else {
                continue;
            };
            let committed = change.get("committed_lines");
            files.insert(
                path.to_owned(),
                ChangedFile {
                    status: status.to_owned(),
                    staged: line_counts(change.get("staged_lines")),
                    unstaged: line_counts(change.get("unstaged_lines")),
                    committed: line_counts(committed),
                },
            );
        }
    }
    files
}

pub(super) fn status_label(status: &str) -> &'static str {
    const CONFLICTS: [&str; 7] = ["DD", "AU", "UD", "UA", "DU", "AA", "UU"];
    if status == "??" {
        return "Untracked";
    }
    if status == "!!" {
        return "Ignored";
    }
    if CONFLICTS.contains(&status) {
        return "Conflict";
    }

    let bytes = status.as_bytes();
    if bytes.len() == 2 && bytes.iter().all(|byte| b" MADRCUT".contains(byte)) && bytes != b"  " {
        let staged = bytes[0] != b' ';
        let unstaged = bytes[1] != b' ';
        if staged && unstaged {
            return "Staged and unstaged";
        }
        if staged {
            return "Staged";
        }
        if unstaged {
            return "Unstaged";
        }
    }

    match status {
        "A" => "Added",
        "M" => "Modified",
        "D" => "Deleted",
        "R" => "Renamed",
        "C" => "Copied",
        "T" => "Type changed",
        _ => "Unknown",
    }
}

#[cfg(test)]
mod tests {
    use super::{change_file_catalog, status_label, LineCounts};
    use serde_json::json;

    #[test]
    fn catalog_preserves_text_binary_and_unavailable_counts() {
        let files = change_file_catalog(&json!({"clusters": [{"changes": [
            {"path": "text", "status": "M ", "staged_lines": [3, 1]},
            {"path": "binary", "status": "M ", "staged_lines": [null, null]},
            {"path": "bad", "status": "M ", "staged_lines": ["3", 1]}
        ]}]}));
        assert_eq!(
            files["text"].staged,
            LineCounts::Text {
                added: 3,
                removed: 1
            }
        );
        assert_eq!(files["binary"].staged, LineCounts::Binary);
        assert_eq!(files["bad"].staged, LineCounts::Unavailable);
        assert_eq!(files["text"].unstaged, LineCounts::Unavailable);
    }

    #[test]
    fn labels_status_without_exposing_raw_codes() {
        assert_eq!(status_label("??"), "Untracked");
        assert_eq!(status_label("UU"), "Conflict");
        assert_eq!(status_label("MM"), "Staged and unstaged");
        assert_eq!(status_label("R"), "Renamed");
        assert_eq!(status_label("??x"), "Unknown");
    }
}
