//! The health check's report (agent/src/ai_agent/health.py, written every
//! hour by ai-health.timer), the disks' SMART report, and how a question is
//! put to the agent.

use std::{
    env, fs,
    os::unix::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
    time::{Duration, SystemTime},
};

use serde_json::Value;

use crate::words::tr;

/// Older than this, the timer is not running (STALE_HOURS in health.py).
const STALE: Duration = Duration::from_secs(3 * 3600);

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Severity {
    Problem,
    Warning,
    Info,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Finding {
    pub severity: Severity,
    pub title: String,
    pub detail: String,
    pub ask: String,
}

#[derive(Debug, Clone, Default)]
pub struct Report {
    pub findings: Vec<Finding>,
    /// Checks that could not run, with the reason.
    pub errors: Vec<String>,
    /// Seconds since the check.
    pub age: u64,
    pub stale: bool,
}

impl Report {
    /// What needs attention: the problems and warnings.
    pub fn urgent(&self) -> impl Iterator<Item = &Finding> {
        self.findings.iter().filter(|f| f.severity != Severity::Info)
    }
}

fn path(key: &str, default: &str) -> String {
    env::var(key).unwrap_or_else(|_| default.to_string())
}

/// None when there is no report to read.
pub fn load() -> Option<Report> {
    let path = path("AI_HEALTH_REPORT", "/var/lib/ai-health/report.json");
    let text = fs::read_to_string(&path).ok()?;
    let age = fs::metadata(Path::new(&path))
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| SystemTime::now().duration_since(t).ok())
        .unwrap_or_default();
    let mut report = parse(&text)?;
    report.age = age.as_secs();
    report.stale = age > STALE;
    Some(report)
}

fn text(v: &Value, key: &str) -> String {
    v.get(key).and_then(Value::as_str).unwrap_or("").to_string()
}

fn parse(json: &str) -> Option<Report> {
    let report: Value = serde_json::from_str(json).ok()?;
    let mut findings: Vec<Finding> = report
        .get("findings")?
        .as_array()?
        .iter()
        .map(|f| Finding {
            severity: match f.get("severity").and_then(Value::as_str) {
                Some("problem") => Severity::Problem,
                Some("warning") => Severity::Warning,
                _ => Severity::Info,
            },
            title: text(f, "title"),
            detail: text(f, "detail"),
            ask: text(f, "ask"),
        })
        .filter(|f| !f.title.is_empty())
        .collect();
    findings.sort_by_key(|f| f.severity);
    let errors = report
        .get("errors")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .map(|e| format!("{}: {}", text(e, "check"), text(e, "error")))
        .collect();
    Some(Report { findings, errors, ..Default::default() })
}

/// One disk in ai-disk-health's daily report.
#[derive(Debug, Clone, PartialEq)]
pub struct DiskHealth {
    pub device: String,
    pub model: String,
    pub passed: Option<bool>,
    /// Percent of the rated life that is used up.
    pub worn: Option<u64>,
    pub written_tb: Option<f64>,
    pub media_errors: Option<u64>,
}

pub fn disks() -> Vec<DiskHealth> {
    let path = path("AI_DISK_REPORT", "/var/cache/ai-disk-health/report.json");
    fs::read_to_string(path).map(|t| parse_disks(&t)).unwrap_or_default()
}

fn parse_disks(json: &str) -> Vec<DiskHealth> {
    let Ok(report) = serde_json::from_str::<Value>(json) else { return Vec::new() };
    let disks = report.get("disks").and_then(Value::as_array);
    disks
        .into_iter()
        .flatten()
        .map(|d| DiskHealth {
            device: text(d, "device"),
            model: text(d, "model"),
            passed: d.get("passed").and_then(Value::as_bool),
            worn: d.get("percentage_used").and_then(Value::as_u64),
            written_tb: d.get("written_tb").and_then(Value::as_f64),
            media_errors: d.get("media_errors").and_then(Value::as_u64),
        })
        .collect()
}

/// The terminals the launcher and the notifications use
/// (agent/src/ai_agent/launcher_plugin.py), in the same order.
const TERMINALS: [&[&str]; 6] = [
    &["ai-terminal", "-e"],
    &["cosmic-term", "-e"],
    &["foot"],
    &["alacritty", "-e"],
    &["kitty"],
    &["xterm", "-e"],
];

fn terminal() -> Option<Vec<String>> {
    if let Ok(custom) = env::var("AI_TERMINAL")
        && !custom.trim().is_empty()
    {
        return Some(custom.split_whitespace().map(str::to_string).collect());
    }
    let dirs = env::var_os("PATH")?;
    TERMINALS
        .iter()
        .find(|t| env::split_paths(&dirs).any(|d| d.join(t[0]).is_file()))
        .map(|t| t.iter().map(|s| s.to_string()).collect())
}

fn command(mut terminal: Vec<String>, question: &str) -> Vec<String> {
    terminal.extend(["ai", "-i", "--", question].map(str::to_string));
    terminal
}

/// Open a terminal where the agent answers, as the health notifications do.
pub fn ask(question: &str) -> Result<(), String> {
    let terminal = terminal().ok_or_else(|| {
        tr("Hittar ingen terminal att fråga agenten i.", "Found no terminal to ask the agent in.").to_string()
    })?;
    let argv = command(terminal, question);
    let mut child = Command::new(&argv[0])
        .args(&argv[1..])
        .current_dir(env::var("HOME").unwrap_or_else(|_| "/".into()))
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|e| format!("{}: {e}", argv[0]))?;
    // Take care of the terminal's exit, so that it does not stay as a zombie.
    std::thread::spawn(move || child.wait());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worst_first_with_everything_kept() {
        let r = parse(
            r#"{"checked": "x", "errors": [{"check": "disk", "error": "boom"}], "findings": [
            {"id": "u", "severity": "info", "title": "1 package has a newer recipe"},
            {"id": "d", "severity": "warning", "title": "/ is almost full", "detail": "9 %", "ask": "What?"},
            {"id": "f", "severity": "problem", "title": "cups.service has failed"},
            {"id": "x", "severity": "problem"}]}"#,
        )
        .unwrap();
        let titles: Vec<&str> = r.findings.iter().map(|f| f.title.as_str()).collect();
        assert_eq!(titles, ["cups.service has failed", "/ is almost full", "1 package has a newer recipe"]);
        assert_eq!(r.urgent().count(), 2);
        assert_eq!(r.errors, ["disk: boom"]);
        assert!(parse("{broken").is_none());
        assert!(parse(r#"{"findings": 3}"#).is_none());
    }

    #[test]
    fn disk_report() {
        let d = parse_disks(
            r#"{"disks": [{"device": "/dev/nvme0", "model": "X", "passed": true,
                "percentage_used": 3, "written_tb": 12.5, "media_errors": 0}, {"device": "/dev/sda"}]}"#,
        );
        assert_eq!((d[0].passed, d[0].worn, d[0].written_tb), (Some(true), Some(3), Some(12.5)));
        assert_eq!((d[1].passed, d[1].worn), (None, None));
        assert!(parse_disks("no").is_empty());
    }

    #[test]
    fn the_question_is_one_argument() {
        let argv = command(vec!["cosmic-term".into(), "-e".into()], "-rf; $(x) why?");
        assert_eq!(argv, ["cosmic-term", "-e", "ai", "-i", "--", "-rf; $(x) why?"]);
    }
}
