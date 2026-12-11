//! The installer does nothing itself: `ai-install` (agent/src/ai_agent/installer.py)
//! lists the disks and installs, as root through pkexec. Its JSON lines are
//! read here. AI_INSTALL names another program, for tests and screenshots.

use std::os::unix::fs::MetadataExt;
use std::process::Stdio;

use futures::{SinkExt, Stream};
use serde::Deserialize;
use serde_json::Value;
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::process::Command;

const AI_INSTALL: &str = "/usr/sbin/ai-install";

fn program() -> String {
    std::env::var("AI_INSTALL").unwrap_or_else(|_| AI_INSTALL.to_string())
}

#[derive(Debug, Clone, Deserialize)]
pub struct Partition {
    pub path: String,
    pub size: u64,
    #[serde(default)]
    pub fstype: String,
    #[serde(default)]
    pub label: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Disk {
    pub path: String,
    pub size: u64,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub transport: String,
    #[serde(default)]
    pub partitions: Vec<Partition>,
    pub usable: bool,
    #[serde(default)]
    pub why_not: Option<String>,
}

pub async fn disks() -> Result<Vec<Disk>, String> {
    let out = Command::new(program())
        .args(["--json", "disks"])
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| format!("{}: {e}", program()))?;
    if !out.status.success() {
        return Err(error_of(&out.stdout, &out.stderr));
    }
    serde_json::from_slice(&out.stdout).map_err(|e| format!("ai-install disks: {e}"))
}

#[derive(Debug, Clone)]
pub struct Request {
    pub disk: String,
    pub user: String,
    pub fullname: String,
    pub hostname: String,
    pub timezone: String,
    pub password: String,
}

#[derive(Debug, Clone)]
pub enum Progress {
    Step { step: String, done: usize, total: usize, message: String },
    Done,
    Failed(String),
}

fn is_root() -> bool {
    std::fs::metadata("/proc/self").map(|m| m.uid() == 0).unwrap_or(false)
}

/// Run `ai-install run` and report its steps. The password goes on stdin,
/// never on the command line, where every user could read it.
pub fn install(req: Request) -> impl Stream<Item = Progress> {
    cosmic::iced::stream::channel(16, async move |mut out: futures::channel::mpsc::Sender<Progress>| {
        let result = run(&req, &mut out).await;
        let _ = out.send(result).await;
    })
}

async fn run(req: &Request, out: &mut futures::channel::mpsc::Sender<Progress>) -> Progress {
    let mut cmd = if is_root() {
        Command::new(program())
    } else {
        let mut c = Command::new("pkexec");
        c.arg(program());
        c
    };
    cmd.args(["--json", "run", "--disk", &req.disk, "--erase", &req.disk, "--user", &req.user,
              "--fullname", &req.fullname, "--hostname", &req.hostname,
              "--timezone", &req.timezone, "--password-stdin"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => return Progress::Failed(format!("could not start ai-install: {e}")),
    };
    if let Some(mut stdin) = child.stdin.take() {
        let line = format!("{}\n", req.password);
        if let Err(e) = stdin.write_all(line.as_bytes()).await {
            return Progress::Failed(format!("could not hand over the password: {e}"));
        }
    }
    let mut stderr = child.stderr.take();
    let mut last: Option<Progress> = None;
    if let Some(stdout) = child.stdout.take() {
        let mut lines = BufReader::new(stdout).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            match parse(&line) {
                Some(p @ Progress::Step { .. }) => {
                    let _ = out.send(p).await;
                }
                Some(p) => last = Some(p),
                None => {}
            }
        }
    }
    let status = child.wait().await;
    let mut err = String::new();
    if let Some(e) = stderr.as_mut() {
        let _ = e.read_to_string(&mut err).await;
    }
    match (last, status) {
        (Some(p), _) => p,
        (None, Ok(s)) if s.code() == Some(126) => Progress::Failed("the request for administrator rights was cancelled".into()),
        (None, Ok(s)) if s.code() == Some(127) => Progress::Failed("not allowed to install (polkit said no)".into()),
        (None, Ok(s)) => Progress::Failed(if err.trim().is_empty() {
            format!("ai-install ended without a result ({s})")
        } else {
            err.trim().to_string()
        }),
        (None, Err(e)) => Progress::Failed(e.to_string()),
    }
}

fn parse(line: &str) -> Option<Progress> {
    let v: Value = serde_json::from_str(line).ok()?;
    if let Some(e) = v.get("error").and_then(Value::as_str) {
        return Some(Progress::Failed(e.to_string()));
    }
    if v.get("done") == Some(&Value::Bool(true)) {
        return Some(Progress::Done);
    }
    let step = v.get("step")?.as_str()?.to_string();
    let message = v.get("message")?.as_str()?.to_string();
    let done = v.get("done")?.as_u64()? as usize;
    let total = v.get("total")?.as_u64()? as usize;
    Some(Progress::Step { step, done, total, message })
}

fn error_of(stdout: &[u8], stderr: &[u8]) -> String {
    serde_json::from_slice::<Value>(stdout)
        .ok()
        .and_then(|v| v.get("error").and_then(Value::as_str).map(str::to_string))
        .unwrap_or_else(|| String::from_utf8_lossy(stderr).trim().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_lines_ai_install_writes() {
        match parse(r#"{"step": "copy", "done": 3, "total": 10, "message": "Copying"}"#) {
            Some(Progress::Step { step, done: 3, total: 10, message }) => {
                assert_eq!((step.as_str(), message.as_str()), ("copy", "Copying"))
            }
            other => panic!("{other:?}"),
        }
        assert!(matches!(parse(r#"{"done": true}"#), Some(Progress::Done)));
        assert!(matches!(parse(r#"{"error": "x"}"#), Some(Progress::Failed(e)) if e == "x"));
        assert!(parse("not json").is_none());
    }

    #[test]
    fn reads_the_disk_list() {
        let disks: Vec<Disk> = serde_json::from_str(
            r#"[{"path": "/dev/nvme0n1", "size": 512110190592, "model": "WD SN7100S",
                 "transport": "nvme", "removable": false, "usable": true, "why_not": null,
                 "partitions": [{"path": "/dev/nvme0n1p1", "size": 1073741824,
                                 "fstype": "vfat", "label": "EFI"}]}]"#,
        )
        .unwrap();
        assert_eq!(disks[0].partitions[0].label, "EFI");
        assert!(disks[0].usable && disks[0].why_not.is_none());
    }

    /// The whole way through a stand-in for ai-install: the arguments, the
    /// password on stdin, the steps and the end. Run as root, so no pkexec.
    #[test]
    fn runs_ai_install_and_reads_its_steps() {
        if !is_root() {
            return;
        }
        let dir = std::env::temp_dir().join(format!("ai-installer-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let fake = dir.join("ai-install");
        let args = dir.join("args");
        std::fs::write(&fake, format!(
            "#!/bin/sh\necho \"$*\" > {args}\nread -r pw\necho \"$pw\" >> {args}\n\
             echo '{{\"step\": \"check\", \"done\": 0, \"total\": 2, \"message\": \"Checking\"}}'\n\
             echo 'not json'\n\
             if [ \"$pw\" = bad ]; then echo '{{\"error\": \"no\"}}'; exit 1; fi\n\
             echo '{{\"done\": true}}'\n", args = args.display())).unwrap();
        std::fs::set_permissions(&fake, std::os::unix::fs::PermissionsExt::from_mode(0o755)).unwrap();
        // SAFETY: only this test reads AI_INSTALL, and it sets it before running.
        unsafe { std::env::set_var("AI_INSTALL", &fake) };
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
        let req = |pw: &str| Request {
            disk: "/dev/nvme0n1".into(), user: "felix".into(), fullname: "Felix Arvid".into(),
            hostname: "legion".into(), timezone: "Europe/Stockholm".into(), password: pw.into(),
        };
        let (mut tx, mut rx) = futures::channel::mpsc::channel(16);
        let end = rt.block_on(run(&req("rätt häst"), &mut tx));
        assert!(matches!(end, Progress::Done), "{end:?}");
        assert!(matches!(rx.try_recv(), Ok(Progress::Step { done: 0, .. })));
        let seen = std::fs::read_to_string(&args).unwrap();
        assert_eq!(seen, "--json run --disk /dev/nvme0n1 --erase /dev/nvme0n1 --user felix \
            --fullname Felix Arvid --hostname legion --timezone Europe/Stockholm --password-stdin\n\
            rätt häst\n");
        let end = rt.block_on(run(&req("bad"), &mut tx));
        assert!(matches!(end, Progress::Failed(ref e) if e == "no"), "{end:?}");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
