//! What the agent has asked its tools to do, from the journal: each MCP
//! server writes a line for every call (agent/src/ai_agent/mcp_common.py).

use std::process::Stdio;

use jiff::Timestamp;
use serde_json::Value;

use crate::tools;

const SERVERS: [&str; 7] = ["systemd", "packages", "network", "hardware", "snapshot", "actions", "changes"];
const LINES: &str = "3000";

#[derive(Debug, Clone, PartialEq)]
pub struct Call {
    pub time: Timestamp,
    /// As goose names it: actions__restart_service.
    pub tool: String,
    /// What it was about: a service, a file, a package.
    pub about: String,
    pub reason: String,
}

/// The last month, newest first. Empty also when the user may not read the
/// system's journal: journalctl only says so in words.
pub async fn load() -> Result<Vec<Call>, String> {
    // By the unit too, so that nobody else can write lines as the agent.
    let mut args: Vec<String> = ["--unit=ai-goose.service", "--since=-30days", "--reverse", "--output=json", "--no-pager", "--quiet"]
        .map(String::from)
        .into();
    args.push(format!("--lines={LINES}"));
    args.push("--output-fields=MESSAGE,SYSLOG_IDENTIFIER".into());
    args.extend(SERVERS.iter().map(|s| format!("--identifier=ai-mcp-{s}")));
    let out = tokio::process::Command::new("journalctl")
        .args(&args)
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| format!("journalctl: {e}"))?;
    if !out.status.success() {
        return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
    }
    Ok(String::from_utf8_lossy(&out.stdout).lines().filter_map(parse).collect())
}

fn parse(line: &str) -> Option<Call> {
    let v: Value = serde_json::from_str(line).ok()?;
    let server = v.get("SYSLOG_IDENTIFIER")?.as_str()?.strip_prefix("ai-mcp-")?;
    let time = v.get("__REALTIME_TIMESTAMP")?.as_str()?.parse::<i64>().ok()?;
    let (tool, args) = v.get("MESSAGE")?.as_str()?.strip_prefix("tool=")?.split_once(" args=")?;
    if !tool.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_') {
        return None;
    }
    let args: Value = serde_json::from_str(args).unwrap_or_default();
    let text = |k: &str| args.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
    let about = ["unit", "path", "connection", "profile", "name", "change_id", "description", "pattern", "device", "job", "snapshot_id"]
        .iter()
        .map(|k| text(k))
        .find(|s| !s.is_empty())
        .unwrap_or_default();
    Some(Call {
        time: Timestamp::from_microsecond(time).ok()?,
        tool: format!("{server}__{tool}"),
        about,
        reason: text("reason"),
    })
}

impl Call {
    pub fn changes(&self) -> bool {
        tools::changes(&self.tool)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_of_the_journal() {
        let line = r#"{"__REALTIME_TIMESTAMP":"1798000000000000","SYSLOG_IDENTIFIER":"ai-mcp-actions","MESSAGE":"tool=restart_service args={\"unit\": \"cups.service\", \"reason\": \"skrivaren sv\\u00e5rar inte\"}"}"#;
        let c = parse(line).unwrap();
        assert_eq!((c.tool.as_str(), c.about.as_str()), ("actions__restart_service", "cups.service"));
        assert_eq!(c.reason, "skrivaren svårar inte");
        assert!(c.changes());
        // What came of it is another line, and is not a call
        assert!(parse(&line.replace("tool=restart_service args=", "restarted ")).is_none());
        assert!(parse(&line.replace("restart_service", "../x")).is_none());
        assert!(parse(&line.replace("ai-mcp-actions", "sshd")).is_none());
        let read = parse(&line.replace("restart_service", "failed_units").replace("ai-mcp-actions", "ai-mcp-systemd")).unwrap();
        assert!(!read.changes());
        assert!(parse("-- No entries --").is_none());
    }
}
