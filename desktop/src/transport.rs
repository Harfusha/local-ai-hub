//! Bounded subprocess transport between the native UI and the Hub adapter.

use serde_json::Value;
use std::{
    io::{self, BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

const MAX_ADAPTER_RESPONSE: usize = 8_100_000;

// Absolute IPC deadline, separate from individual HTTP/CLI timeouts. A
// timed-out mutation is NOT replayed, and the Hub/supervisor is not killed.
pub(crate) fn adapter_timeout(request: &Value) -> Duration {
    let seconds = match request["op"].as_str().unwrap_or("") {
        "probe" => 15,
        "change_plan" if request["args"]["mode"] == "semantic" => 1860,
        "benchmark_run" | "eval_suite" | "eval_drift" => 960,
        "evaluation_report" | "evaluation_record" => 150,
        "semaphore_acquire" => request["args"]["timeout"]
            .as_u64()
            .unwrap_or(0)
            .min(600)
            .saturating_add(60)
            .max(300),
        "read" | "log_tail" | "timeline_page" | "trace_page" | "task_page" | "event_page"
        | "log_sources" | "repair_priorities" | "swarm_page" | "swarm_detail"
        | "task_blackboard" | "daemon_status" | "event_stream" | "operator_catalog"
        | "vision_inspect" => 60,
        "vision_review" => 450,
        "lifecycle" | "operator_run" | "compare" | "bundle_import" | "bundle_export"
        | "diagnostics_export" | "model_manage" => 900,
        "prompt_eval" => 90,
        // Some scoped mutations perform two sequential 120-second requests.
        _ => 300,
    };
    Duration::from_secs(seconds)
}
// Drain all output so an oversized response cannot deadlock the child on
// a full pipe. Retain only a bounded prefix and never parse partial JSON.
pub(crate) fn read_bounded(mut reader: impl Read, limit: usize) -> io::Result<(Vec<u8>, bool)> {
    let mut data = Vec::new();
    let mut overflow = false;
    let mut chunk = [0_u8; 16_384];
    loop {
        let size = match reader.read(&mut chunk) {
            Ok(0) => break,
            Ok(size) => size,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        };
        let retained = size.min(limit.saturating_sub(data.len()));
        data.extend_from_slice(&chunk[..retained]);
        overflow |= retained < size;
    }
    Ok((data, overflow))
}

#[derive(Clone, Debug, PartialEq)]
pub(crate) struct TransferProgress {
    pub(crate) direction: &'static str,
    pub(crate) completed: u64,
    pub(crate) total: u64,
}

impl TransferProgress {
    pub(crate) fn fraction(&self) -> f32 {
        if self.total == 0 {
            0.0
        } else {
            (self.completed.min(self.total) as f64 / self.total as f64) as f32
        }
    }
}

pub(crate) fn parse_transfer_progress(line: &[u8]) -> Option<TransferProgress> {
    let payload = line.strip_prefix(b"LOCAL_AI_PROGRESS ")?.trim_ascii();
    let value: Value = serde_json::from_slice(payload).ok()?;
    let direction = match value["direction"].as_str()? {
        "upload" => "upload",
        "download" => "download",
        _ => return None,
    };
    let completed = value["completed"].as_u64()?;
    let total = value["total"].as_u64()?;
    (total > 0 && completed <= total).then_some(TransferProgress {
        direction,
        completed,
        total,
    })
}

fn forward_transfer_progress(reader: impl Read, tx: mpsc::SyncSender<TransferProgress>) {
    let mut reader = BufReader::new(reader);
    let mut line = Vec::with_capacity(256);
    let mut oversized = false;
    loop {
        let (count, complete) = match reader.fill_buf() {
            Ok([]) | Err(_) => break,
            Ok(available) => {
                let count = available
                    .iter()
                    .position(|byte| *byte == b'\n')
                    .map_or(available.len(), |index| index + 1);
                if !oversized && line.len() + count <= 2048 {
                    line.extend_from_slice(&available[..count]);
                } else {
                    oversized = true;
                }
                (count, available[count - 1] == b'\n')
            }
        };
        reader.consume(count);
        if complete {
            if !oversized {
                if let Some(progress) = parse_transfer_progress(&line) {
                    let _ = tx.try_send(progress);
                }
            }
            line.clear();
            oversized = false;
        }
    }
}

pub(crate) fn adapter_exchange(
    command: &mut Command,
    bytes: Vec<u8>,
    timeout: Duration,
    mut on_progress: impl FnMut(TransferProgress),
) -> Result<(std::process::ExitStatus, Vec<u8>, bool), String> {
    command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = command
        .spawn()
        .map_err(|e| format!("Cannot launch Hub adapter: {e}"))?;
    let Some(stdout) = child.stdout.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return Err("Missing adapter stdout".into());
    };
    let Some(mut stdin) = child.stdin.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return Err("Missing adapter stdin".into());
    };
    let Some(stderr) = child.stderr.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return Err("Missing adapter stderr".into());
    };
    let deadline = Instant::now() + timeout;
    let (read_tx, read_rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = read_tx.send(read_bounded(stdout, MAX_ADAPTER_RESPONSE));
    });
    let (progress_tx, progress_rx) = mpsc::sync_channel(8);
    thread::spawn(move || forward_transfer_progress(stderr, progress_tx));
    let (write_tx, write_rx) = mpsc::channel();
    thread::spawn(move || {
        let result = stdin.write_all(&bytes);
        drop(stdin); // EOF is the JSON bridge request boundary.
        let _ = write_tx.send(result);
    });
    let mut write_complete = false;
    let status = loop {
        while let Ok(progress) = progress_rx.try_recv() {
            on_progress(progress);
        }
        if !write_complete {
            match write_rx.try_recv() {
                Ok(Ok(())) => write_complete = true,
                Ok(Err(error)) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(format!("Adapter input failed: {error}; outcome unknown"));
                }
                Err(mpsc::TryRecvError::Disconnected) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("Adapter input worker disconnected; outcome unknown".into());
                }
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("Adapter wait failed: {error}; outcome unknown"));
            }
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            // Terminate only the short-lived bridge, never the service or
            // its detached supervisor. An already sent operation may finish.
            let _ = child.kill();
            let _ = child.wait();
            return Err(
                "Adapter deadline exceeded; operation outcome unknown. Reload before retrying."
                    .into(),
            );
        }
        thread::sleep(remaining.min(Duration::from_millis(50)));
    };
    while let Ok(progress) = progress_rx.try_recv() {
        on_progress(progress);
    }
    if !write_complete {
        write_rx
            .recv_timeout(
                deadline
                    .saturating_duration_since(Instant::now())
                    .min(Duration::from_secs(5)),
            )
            .map_err(|_| "Adapter input receipt unavailable; outcome unknown".to_string())?
            .map_err(|e| format!("Adapter input failed: {e}; outcome unknown"))?;
    }
    // A descendant can inherit a pipe handle. Do not wait indefinitely
    // for EOF after the actual adapter process has already exited.
    let (stdout, overflow) = read_rx
        .recv_timeout(
            deadline
                .saturating_duration_since(Instant::now())
                .min(Duration::from_secs(5)),
        )
        .map_err(|_| "Adapter output did not close; outcome unknown".to_string())?
        .map_err(|e| format!("Cannot read adapter response: {e}; outcome unknown"))?;
    Ok((status, stdout, overflow))
}

fn decode_adapter_response(stdout: &[u8], overflow: bool) -> Result<Value, String> {
    // The request has already crossed the process boundary. A missing receipt
    // cannot establish whether the Hub applied a mutation.
    if overflow {
        return Err(
            "Adapter response exceeds limit; operation outcome unknown. Reload before retrying."
                .into(),
        );
    }
    let mut envelope: Value = serde_json::from_slice(stdout).map_err(|_| {
        "Invalid adapter response; operation outcome unknown. Check Python installation and Hub dependencies, then reload before retrying."
            .to_string()
    })?;
    if envelope["outcome_unknown"] == true {
        return Err(format!(
            "Operation outcome unknown: {}. Reload before retrying.",
            envelope["error"].as_str().unwrap_or("No verified receipt")
        ));
    }
    match envelope["ok"].as_bool() {
        Some(true) if envelope.get("result").is_some() => Ok(envelope["result"].take()),
        Some(false)
            if envelope["error"]
                .as_str()
                .is_some_and(|error| !error.is_empty()) =>
        {
            Err(envelope["error"].as_str().unwrap().to_owned())
        }
        _ => Err(
            "Incomplete adapter response; operation outcome unknown. Reload before retrying."
                .into(),
        ),
    }
}

#[derive(Clone)]
pub(crate) struct Install {
    pub(crate) root: PathBuf,
    pub(crate) python: PathBuf,
    pub(crate) config: Option<PathBuf>,
}
impl Install {
    fn bundled_install_root(executable: &Path) -> Option<PathBuf> {
        let bundle = executable.ancestors().find(|path| {
            path.file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.ends_with(".app"))
        })?;
        let name = bundle.file_name()?.to_str()?;
        let owner = bundle.with_file_name(format!("{name}.local-ai-hub-owner.json"));
        let metadata = std::fs::symlink_metadata(&owner).ok()?;
        if !metadata.file_type().is_file() || metadata.len() > 8_192 {
            return None;
        }
        let record: Value = serde_json::from_slice(&std::fs::read(owner).ok()?).ok()?;
        if record["format"].as_u64() != Some(1) {
            return None;
        }
        let root = PathBuf::from(record["install_root"].as_str()?);
        (root.is_absolute() && root.is_dir()).then_some(root)
    }

    pub(crate) fn from_env() -> Self {
        let root = std::env::var_os("LOCAL_AI_HUB_ROOT")
            .map(PathBuf::from)
            .or_else(|| {
                std::env::current_exe()
                    .ok()
                    .and_then(|executable| Self::bundled_install_root(&executable))
            })
            .or_else(|| std::env::current_dir().ok())
            .unwrap_or_default();
        let venv = root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        });
        let python = std::env::var_os("LOCAL_AI_DESKTOP_PYTHON")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                if venv.is_file() {
                    venv
                } else {
                    PathBuf::from(if cfg!(windows) {
                        "python.exe"
                    } else {
                        "python3"
                    })
                }
            });
        Self {
            root,
            python,
            config: std::env::var_os("LOCAL_AI_CONFIG").map(PathBuf::from),
        }
    }

    pub(crate) fn call(
        &self,
        request: &Value,
        on_progress: impl FnMut(TransferProgress),
    ) -> Result<Value, String> {
        let root = self
            .root
            .canonicalize()
            .map_err(|e| format!("Hub installation: {e}"))?;
        let adapter = root.join("tools/desktop.py");
        if !adapter.is_file() || !root.join("tools/hubctl.py").is_file() {
            return Err("Select a trusted Local AI Hub source checkout containing tools/desktop.py and tools/hubctl.py.".into());
        }
        let mut command = Command::new(&self.python);
        command
            .arg(&adapter)
            .arg("--bridge")
            .current_dir(root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        if let Some(config) = &self.config {
            command.arg("--config").arg(config);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let bytes = serde_json::to_vec(request).map_err(|e| e.to_string())?;
        if bytes.len() > 65_536 {
            return Err("Request too large".into());
        }
        let (status, stdout, overflow) =
            adapter_exchange(&mut command, bytes, adapter_timeout(request), on_progress)?;
        if !status.success() {
            return Err(format!(
                "Adapter exited: {status}; operation outcome unknown. Reload before retrying."
            ));
        }
        decode_adapter_response(&stdout, overflow)
    }
}

#[cfg(test)]
mod response_tests {
    use super::decode_adapter_response;
    use serde_json::json;

    #[test]
    fn an_unreadable_or_incomplete_receipt_never_claims_a_known_outcome() {
        for response in [
            b"".as_slice(),
            b"{invalid",
            b"null",
            b"{}",
            br#"{"ok":true}"#,
            br#"{"ok":"true","result":{}}"#,
            br#"{"ok":false}"#,
            br#"{"ok":false,"error":""}"#,
            br#"{"ok":false,"error":"Receipt unavailable","outcome_unknown":true}"#,
            br#"{"ok":true,"result":{"success":true},"outcome_unknown":true}"#,
        ] {
            let error = decode_adapter_response(response, false).unwrap_err();
            assert!(error.contains("outcome unknown"), "{error}");
        }
        let error = decode_adapter_response(br#"{"ok":true,"result":{}}"#, true).unwrap_err();
        assert!(error.contains("outcome unknown"));
    }

    #[test]
    fn verified_bridge_results_and_explicit_failures_are_preserved() {
        assert_eq!(
            decode_adapter_response(br#"{"ok":true,"result":{"success":true,"count":2}}"#, false),
            Ok(json!({"success":true,"count":2})),
        );
        assert_eq!(
            decode_adapter_response(br#"{"ok":true,"result":null}"#, false),
            Ok(json!(null))
        );
        assert_eq!(
            decode_adapter_response(br#"{"ok":false,"error":"Invalid request"}"#, false),
            Err("Invalid request".into()),
        );
    }
}

#[cfg(test)]
mod install_discovery_tests {
    use super::Install;
    use std::{
        fs,
        time::{SystemTime, UNIX_EPOCH},
    };

    #[test]
    fn macos_bundle_uses_its_owned_hub_install_root() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let temp = std::env::temp_dir().join(format!("local-ai-hub-test-{nonce}"));
        let root = temp.join("hub");
        let bundle = temp.join("Local AI Hub.app");
        let executable = bundle.join("Contents/MacOS/local-ai-hub-desktop");
        fs::create_dir_all(executable.parent().unwrap()).unwrap();
        fs::create_dir_all(&root).unwrap();
        fs::write(
            bundle.with_file_name("Local AI Hub.app.local-ai-hub-owner.json"),
            serde_json::json!({"format": 1, "install_root": root}).to_string(),
        )
        .unwrap();

        assert_eq!(
            Install::bundled_install_root(&executable),
            Some(root.clone())
        );

        fs::remove_dir_all(temp).unwrap();
    }

    #[test]
    fn macos_bundle_ignores_invalid_ownership_record() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let temp = std::env::temp_dir().join(format!("local-ai-hub-invalid-{nonce}"));
        let bundle = temp.join("Local AI Hub.app");
        let executable = bundle.join("Contents/MacOS/local-ai-hub-desktop");
        fs::create_dir_all(executable.parent().unwrap()).unwrap();
        fs::write(
            bundle.with_file_name("Local AI Hub.app.local-ai-hub-owner.json"),
            b"{invalid",
        )
        .unwrap();

        assert_eq!(Install::bundled_install_root(&executable), None);

        fs::remove_dir_all(temp).unwrap();
    }
}
