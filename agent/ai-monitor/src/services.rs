//! systemd's services: the system's and the user's own. Changing one goes
//! through systemctl, and polkit asks for the password when it is needed.

use std::process::Stdio;

use crate::words::tr;

#[derive(Debug, Clone, PartialEq)]
pub struct Service {
    pub name: String,
    pub description: String,
    pub state: State,
    /// systemd's own word for the state, e.g. "running" or "exited".
    pub sub: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum State {
    Failed,
    /// Starting or stopping.
    Changing,
    Active,
    Inactive,
}

impl State {
    pub fn label(self) -> &'static str {
        match self {
            State::Failed => tr("Misslyckad", "Failed"),
            State::Changing => tr("Byter läge", "Changing"),
            State::Active => tr("Igång", "Running"),
            State::Inactive => tr("Av", "Off"),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Start,
    Stop,
    Restart,
}

impl Action {
    fn verb(self) -> &'static str {
        match self {
            Action::Start => "start",
            Action::Stop => "stop",
            Action::Restart => "restart",
        }
    }
    pub fn label(self) -> &'static str {
        match self {
            Action::Start => tr("Starta", "Start"),
            Action::Stop => tr("Stoppa", "Stop"),
            Action::Restart => tr("Starta om", "Restart"),
        }
    }
}

/// Services whose end is the end of the login session.
pub fn ends_session(name: &str) -> bool {
    ["cosmic-greeter.service", "greetd.service", "display-manager.service", "dbus.service",
     "dbus-broker.service", "systemd-logind.service"].contains(&name)
        || name.starts_with("user@")
}

async fn run(program: &str, args: &[&str]) -> Result<String, String> {
    let out = tokio::process::Command::new(program)
        .args(args)
        .env("SYSTEMD_COLORS", "0")
        .env("SYSTEMD_PAGER", "")
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| format!("{program}: {e}"))?;
    if out.status.success() {
        return Ok(String::from_utf8_lossy(&out.stdout).into_owned());
    }
    let why = String::from_utf8_lossy(&out.stderr).trim().to_string();
    Err(if why.is_empty() { format!("{program}: {}", out.status) } else { why })
}

pub async fn list(user: bool) -> Result<Vec<Service>, String> {
    let mut args = vec!["list-units", "--type=service", "--all", "--no-pager", "--output=json"];
    if user {
        args.push("--user");
    }
    parse(&run("systemctl", &args).await?)
}

fn parse(text: &str) -> Result<Vec<Service>, String> {
    let units: Vec<serde_json::Value> =
        serde_json::from_str(text).map_err(|e| format!("systemctl: {e}"))?;
    let mut out: Vec<Service> = units
        .iter()
        .filter_map(|u| {
            let get = |k: &str| u.get(k).and_then(|v| v.as_str()).unwrap_or("");
            // Named by another unit but not installed, or a program from the
            // menu: those are on the page for programs.
            if get("load") == "not-found" || get("unit").is_empty() || get("unit").starts_with("app-") {
                return None;
            }
            Some(Service {
                name: get("unit").to_string(),
                description: get("description").to_string(),
                state: match get("active") {
                    "active" => State::Active,
                    "failed" => State::Failed,
                    "inactive" => State::Inactive,
                    _ => State::Changing,
                },
                sub: get("sub").to_string(),
            })
        })
        .collect();
    out.sort_by(|a, b| a.state.cmp(&b.state).then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase())));
    Ok(out)
}

/// Waits until the service has started or stopped, and for the password.
pub async fn act(name: String, user: bool, action: Action) -> Result<(), String> {
    let mut args = vec![action.verb()];
    if user {
        args.push("--user");
    }
    args.extend(["--", &name]);
    run("systemctl", &args).await.map(|_| ())
}

/// logind asks polkit; programs that hold the computer awake can refuse.
pub async fn restart_computer() -> Result<(), String> {
    run("systemctl", &["reboot"]).await.map(|_| ())
}

/// The last lines of the service's log.
pub async fn log(name: String, user: bool) -> Result<String, String> {
    let unit = format!("--unit={name}");
    let mut args = vec!["--no-pager", "--no-hostname", "--quiet", "--lines=80", "--output=short", &unit];
    if user {
        args.push("--user");
    }
    run("journalctl", &args).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn failed_first_and_missing_left_out() {
        let text = r#"[
          {"unit":"b.service","load":"loaded","active":"active","sub":"running","description":"B"},
          {"unit":"gone.service","load":"not-found","active":"inactive","sub":"dead","description":"gone"},
          {"unit":"app-x@1.service","load":"loaded","active":"active","sub":"running","description":"X"},
          {"unit":"a.service","load":"loaded","active":"inactive","sub":"dead","description":"A"},
          {"unit":"c.service","load":"loaded","active":"failed","sub":"failed","description":"C"},
          {"unit":"d.service","load":"loaded","active":"activating","sub":"start","description":"D"}]"#;
        let s = parse(text).unwrap();
        let names: Vec<&str> = s.iter().map(|s| s.name.as_str()).collect();
        assert_eq!(names, ["c.service", "d.service", "b.service", "a.service"]);
        assert_eq!(s[0].state, State::Failed);
        assert!(parse("Failed to connect").is_err());
    }

    #[test]
    fn session_services() {
        assert!(ends_session("user@1000.service"));
        assert!(ends_session("cosmic-greeter.service"));
        assert!(!ends_session("cups.service"));
    }
}
