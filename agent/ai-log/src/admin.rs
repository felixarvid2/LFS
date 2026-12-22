//! What needs root goes through /usr/libexec/ai-log-admin
//! (agent/src/ai_agent/log_admin.py), started by pkexec. polkit decides, and
//! asks for the password where one is needed.

use std::process::Stdio;

use serde_json::Value;

use crate::words::tr;

const HELPER: &str = "/usr/libexec/ai-log-admin";

#[derive(Debug, Clone, PartialEq)]
pub enum Failure {
    /// The password was not given: nothing to say about it.
    Dismissed,
    Because(String),
}

async fn run(args: Vec<String>) -> Result<Value, Failure> {
    let out = tokio::process::Command::new("pkexec")
        .arg(HELPER)
        .args(&args)
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| Failure::Because(format!("pkexec: {e}")))?;
    answer(out.status.code(), &String::from_utf8_lossy(&out.stdout), &String::from_utf8_lossy(&out.stderr))
}

fn answer(code: Option<i32>, out: &str, err: &str) -> Result<Value, Failure> {
    if let Ok(v) = serde_json::from_str::<Value>(out) {
        return match v.get("error").and_then(Value::as_str) {
            Some(e) => Err(Failure::Because(e.to_string())),
            None => Ok(v),
        };
    }
    Err(match code {
        // The dialog was closed
        Some(126) => Failure::Dismissed,
        Some(127) if err.contains("No such file") => Failure::Because(
            tr("ai-log-admin saknas: kör install-agent.sh igen.", "ai-log-admin is missing: run install-agent.sh again.").into(),
        ),
        Some(127) => Failure::Because(tr("Du fick inte lov att göra det.", "You were not allowed to do that.").into()),
        _ => Failure::Because(err.lines().last().unwrap_or("pkexec").to_string()),
    })
}

pub async fn diff(id: String) -> Result<String, Failure> {
    let v = run(vec!["diff".into(), id]).await?;
    Ok(v.get("diff").and_then(Value::as_str).unwrap_or_default().to_string())
}

pub async fn undo(id: String) -> Result<(), Failure> {
    run(vec!["undo".into(), id]).await.map(|_| ())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Choice {
    Ask,
    Allow,
    Never,
}

impl Choice {
    fn word(self) -> &'static str {
        match self {
            Choice::Ask => "ask",
            Choice::Allow => "allow",
            Choice::Never => "never",
        }
    }

    fn of(word: Option<&str>) -> Self {
        match word {
            Some("allow") => Choice::Allow,
            Some("never") => Choice::Never,
            _ => Choice::Ask,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Tool {
    pub name: String,
    pub description: String,
    pub reads: bool,
    pub choice: Choice,
    /// Without a choice of yours goose asks; otherwise it just runs.
    pub asks: bool,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Approvals {
    pub mode: String,
    pub tools: Vec<Tool>,
}

pub async fn approvals() -> Result<Approvals, Failure> {
    Ok(parse(&run(vec!["approvals".into()]).await?))
}

fn parse(v: &Value) -> Approvals {
    let text = |v: &Value, k: &str| v.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
    let list = |k: &str| v.get(k).and_then(Value::as_array).cloned().unwrap_or_default();
    let mut tools: Vec<Tool> = list("tools")
        .iter()
        .chain(&list("others"))
        .map(|t| Tool {
            name: text(t, "name"),
            description: text(t, "description"),
            reads: t.get("read_only").and_then(Value::as_bool).unwrap_or(false),
            choice: Choice::of(t.get("choice").and_then(Value::as_str)),
            asks: t.get("asks").and_then(Value::as_bool).unwrap_or(true),
        })
        .collect();
    tools.sort_by_key(|t| t.reads); // stable: the servers' own order within
    Approvals { mode: text(v, "mode"), tools }
}

pub async fn approve(wanted: Vec<(String, Choice)>) -> Result<(), Failure> {
    let mut args = vec!["approve".to_string()];
    args.extend(wanted.into_iter().map(|(tool, c)| format!("{tool}={}", c.word())));
    run(args).await.map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn answers() {
        assert_eq!(answer(Some(0), r#"{"diff": "x"}"#, "").unwrap()["diff"], "x");
        assert_eq!(answer(Some(1), r#"{"error": "has changed since"}"#, ""), Err(Failure::Because("has changed since".into())));
        assert_eq!(answer(Some(126), "", "Request dismissed"), Err(Failure::Dismissed));
        let Err(Failure::Because(e)) = answer(Some(127), "", "pkexec: /usr/libexec/ai-log-admin: No such file or directory") else { panic!() };
        assert!(e.contains("install-agent.sh"));
        assert!(matches!(answer(Some(127), "", "Not authorized"), Err(Failure::Because(_))));
    }

    #[test]
    fn the_changing_tools_come_first() {
        let v: Value = serde_json::from_str(
            r#"{"mode": "approve", "tools": [
              {"name": "systemd__journal", "read_only": true, "description": "d", "choice": null, "asks": true},
              {"name": "actions__restart_service", "read_only": false, "choice": "allow", "asks": true}],
              "others": [{"name": "developer__shell", "choice": "never"}]}"#,
        )
        .unwrap();
        let a = parse(&v);
        let short: Vec<_> = a.tools.iter().map(|t| (t.name.as_str(), t.choice)).collect();
        assert_eq!(short, [
            ("actions__restart_service", Choice::Allow),
            ("developer__shell", Choice::Never),
            ("systemd__journal", Choice::Ask),
        ]);
    }
}
