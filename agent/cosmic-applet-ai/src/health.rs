//! The health check's report (agent/src/ai_agent/health.py), written every
//! hour by ai-health.timer: what the applet shows above the conversation.

use std::{
    env, fs,
    path::Path,
    time::{Duration, SystemTime},
};

const DEFAULT_REPORT: &str = "/var/lib/ai-health/report.json";
/// An older report is not shown: the timer is not running.
const STALE: Duration = Duration::from_secs(3 * 3600);
pub const SHOWN: usize = 3;

#[derive(Debug, Clone, PartialEq)]
pub struct Finding {
    pub problem: bool,
    pub title: String,
    pub detail: String,
    pub ask: String,
}

/// The problems and warnings in the report, problems first; none when it is
/// missing, unreadable or stale.
pub fn load() -> Vec<Finding> {
    let path = env::var("AI_HEALTH_REPORT").unwrap_or_else(|_| DEFAULT_REPORT.to_string());
    let path = Path::new(&path);
    let fresh = fs::metadata(path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| SystemTime::now().duration_since(t).ok())
        .is_some_and(|age| age < STALE);
    if !fresh {
        return Vec::new();
    }
    fs::read_to_string(path).map(|t| parse(&t)).unwrap_or_default()
}

pub fn parse(text: &str) -> Vec<Finding> {
    let Ok(report) = serde_json::from_str::<serde_json::Value>(text) else {
        return Vec::new();
    };
    let field = |f: &serde_json::Value, k: &str| f.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();
    let mut out: Vec<Finding> = report
        .get("findings")
        .and_then(|f| f.as_array())
        .into_iter()
        .flatten()
        .filter_map(|f| {
            let problem = match f.get("severity").and_then(|s| s.as_str()) {
                Some("problem") => true,
                Some("warning") => false,
                _ => return None,
            };
            Some(Finding {
                problem,
                title: field(f, "title"),
                detail: field(f, "detail"),
                ask: field(f, "ask"),
            })
        })
        .filter(|f| !f.title.is_empty())
        .collect();
    out.sort_by_key(|f| !f.problem);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn problems_and_warnings_problems_first() {
        let text = r#"{"checked": "2026-12-10T10:00:00+01:00", "errors": [], "findings": [
            {"id": "disk:/", "severity": "warning", "title": "/ is almost full",
             "detail": "9 %", "ask": "What takes space?"},
            {"id": "u", "severity": "info", "title": "1 package(s) have a newer recipe"},
            {"id": "f", "severity": "problem", "title": "cups.service has failed",
             "detail": "CUPS", "ask": "Why?"},
            {"id": "x", "severity": "problem"}]}"#;
        let found = parse(text);
        assert_eq!(found.len(), 2);
        assert_eq!(found[0].title, "cups.service has failed");
        assert!(found[0].problem);
        assert_eq!(found[1].ask, "What takes space?");
        assert!(!found[1].problem);
    }

    #[test]
    fn broken_report() {
        assert!(parse("{broken").is_empty());
        assert!(parse(r#"{"findings": 3}"#).is_empty());
    }
}
