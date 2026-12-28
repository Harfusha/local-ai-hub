//! Explicit installed-desktop checks using the same bounded adapter as the UI.
use crate::transport::Install;
use serde_json::{json, Value};
use std::{ffi::OsString, fs, io::Write, path::PathBuf};

fn root_key(path: &std::path::Path) -> String {
    let value = path.to_string_lossy().replace('\\', "/").to_lowercase();
    value
        .strip_prefix("//?/")
        .unwrap_or(&value)
        .trim_end_matches('/')
        .to_owned()
}

fn projects_readable(projects: &Value) -> bool {
    projects["projects"].is_array()
        && projects
            .get("success")
            .is_none_or(|success| success == true)
}

pub(crate) fn run(args: impl IntoIterator<Item = OsString>) -> i32 {
    let args: Vec<_> = args.into_iter().map(PathBuf::from).collect();
    if args.len() != 1 && args.len() != 3 {
        return 2;
    }
    let report_path = &args[0];
    if !report_path.is_absolute() {
        return 2;
    }
    let Ok(mut report_file) = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(report_path)
    else {
        return 2;
    };
    let install = Install::from_env();
    let mut report = json!({"checks": {}, "success": false});
    let call = |op: &str, args: Value| install.call(&json!({"op": op, "args": args}), |_| {});
    let result = (|| -> Result<(), String> {
        let probe = call("probe", json!({}))?;
        report["checks"]["hub_online"] = probe["online"].clone();
        if probe["online"] != true {
            return Err("Hub readiness was not confirmed".into());
        }
        let projects = call("read", json!({"view": "Projects"}))?;
        report["checks"]["projects_read"] = json!(projects_readable(&projects));
        if !projects_readable(&projects) {
            return Err("Projects could not be read".into());
        }
        if args.len() == 3 {
            let archive = &args[1];
            let target = &args[2];
            if !archive.is_absolute()
                || !archive.is_file()
                || !target.is_absolute()
                || target.file_name().is_none()
            {
                return Err("Restore requires an archive and an absolute target".into());
            }
            let base = install
                .root
                .join("artifacts/build/verification")
                .canonicalize()
                .map_err(|e| e.to_string())?;
            let parent = target
                .parent()
                .ok_or("Target has no parent")?
                .canonicalize()
                .map_err(|e| e.to_string())?;
            let resolved_target = parent.join(target.file_name().ok_or("Target has no name")?);
            let registered = projects["projects"]
                .as_array()
                .ok_or("Project inventory is unavailable")?;
            if !parent.starts_with(&base)
                || !projects["next_offset"].is_null()
                || projects["total_projects"].as_u64() != Some(registered.len() as u64)
                || registered.iter().any(|p| {
                    p["root"].as_str().is_none_or(|root| {
                        root_key(std::path::Path::new(root)) == root_key(&resolved_target)
                    })
                })
            {
                return Err("Target must be an unregistered verification fixture".into());
            }
            if target.exists() {
                // A prepared fixture must be explicitly marked and confined to
                // the installation's verification directory.
                let resolved = target.canonicalize().map_err(|e| e.to_string())?;
                let marker = target.join(".local-ai-hub-verification-target");
                if !resolved.starts_with(&base)
                    || resolved == base
                    || fs::symlink_metadata(target)
                        .map_err(|e| e.to_string())?
                        .file_type()
                        .is_symlink()
                    || !fs::symlink_metadata(&marker)
                        .map_err(|e| e.to_string())?
                        .is_file()
                    || fs::read(&marker).map_err(|e| e.to_string())?
                        != b"synthetic desktop verification\n"
                {
                    return Err(
                        "Existing restore target is not a marked verification fixture".into(),
                    );
                }
            } else {
                fs::create_dir(target).map_err(|e| e.to_string())?;
            }
            // A missing receipt never authorizes replay of an import.
            fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(target.join(".local-ai-hub-verification-used"))
                .map_err(|e| format!("Fixture already used or unavailable: {e}"))?;
            let result = call(
                "bundle_import",
                json!({
                    "file": archive, "root": target, "confirmed": true
                }),
            )?;
            report["checks"]["restore_success"] = result["success"].clone();
            report["checks"]["restore_status"] = result["desktop_transfer"]["http_status"].clone();
            report["checks"]["files_imported"] = result["files_imported"].clone();
            report["checks"]["cards_imported"] = result["cards_imported"].clone();
            report["checks"]["rag_chunks_imported"] = result["rag_chunks_imported"].clone();
            if result["success"] != true {
                return Err(
                    "Restore was not confirmed; inspect the target before any retry".into(),
                );
            }
        }
        Ok(())
    })();
    match result {
        Ok(()) => report["success"] = json!(true),
        Err(error) => report["error"] = json!(error),
    }
    if serde_json::to_writer_pretty(&mut report_file, &report).is_err()
        || report_file.write_all(b"\n").is_err()
    {
        return 2;
    }
    if report["success"] == true {
        0
    } else {
        1
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn project_read_requires_an_inventory() {
        assert!(projects_readable(&json!({"projects": []})));
        assert!(projects_readable(&json!({"success": true, "projects": []})));
        assert!(!projects_readable(&json!({})));
        assert!(!projects_readable(
            &json!({"success": false, "projects": []})
        ));
        assert!(!projects_readable(&json!({"projects": null})));
    }
}
