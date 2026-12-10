//! Where goose serve listens and the secret to reach it: the same sources as
//! the `ai` command (agent/src/ai_agent/acp_client.py and config.py).

use std::{env, fs, io::ErrorKind, path::Path};

const DEFAULT_CONFIG: &str = "/etc/ai/agent.toml";
const CLIENT_SECRET: &str = "/etc/ai/client/goose-secret";
const DEFAULT_HOST: &str = "127.0.0.1";
const DEFAULT_PORT: i64 = 3284;

pub struct Endpoint {
    pub url: String,
    pub secret: String,
}

/// ws://host:port/acp from [goose] in /etc/ai/agent.toml ($AI_AGENT_CONFIG),
/// and the secret from $AI_ACP_SECRET or the file readable by ai-users.
pub fn endpoint() -> Result<Endpoint, String> {
    let path = env::var("AI_AGENT_CONFIG").unwrap_or_else(|_| DEFAULT_CONFIG.to_string());
    let (host, port) = goose_address(Path::new(&path))?;
    // An IPv6 address goes in brackets in a URL.
    let host = if host.contains(':') { format!("[{host}]") } else { host };
    Ok(Endpoint {
        url: format!("ws://{host}:{port}/acp"),
        secret: secret()?,
    })
}

fn goose_address(path: &Path) -> Result<(String, i64), String> {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == ErrorKind::NotFound => String::new(),
        Err(e) => return Err(format!("cannot read {}: {e}", path.display())),
    };
    parse_goose_address(&text).map_err(|e| format!("{}: {e}", path.display()))
}

pub fn parse_goose_address(text: &str) -> Result<(String, i64), String> {
    let table: toml::Table = text.parse().map_err(|e: toml::de::Error| e.message().to_string())?;
    let goose = table.get("goose").and_then(|g| g.as_table());
    let host = match goose.and_then(|g| g.get("host")) {
        None => DEFAULT_HOST.to_string(),
        Some(v) => v.as_str().ok_or("[goose] host must be a string")?.to_string(),
    };
    let port = match goose.and_then(|g| g.get("port")) {
        None => DEFAULT_PORT,
        Some(v) => v
            .as_integer()
            .filter(|p| (1..=65535).contains(p))
            .ok_or("[goose] port must be a number 1-65535")?,
    };
    Ok((host, port))
}

fn secret() -> Result<String, String> {
    if let Ok(s) = env::var("AI_ACP_SECRET") {
        if !s.trim().is_empty() {
            return Ok(s.trim().to_string());
        }
    }
    match fs::read_to_string(CLIENT_SECRET) {
        Ok(s) => Ok(s.trim().to_string()),
        Err(e) if e.kind() == ErrorKind::PermissionDenied => Err(format!(
            "cannot read {CLIENT_SECRET}: you are not in the group ai-users. \
             Run: sudo usermod -aG ai-users $USER, then log out and in again."
        )),
        Err(e) if e.kind() == ErrorKind::NotFound => Err(format!(
            "{CLIENT_SECRET} is missing: run system/install-agent.sh as root."
        )),
        Err(e) => Err(format!("cannot read {CLIENT_SECRET}: {e}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_without_goose_section() {
        assert_eq!(parse_goose_address("").unwrap(), ("127.0.0.1".into(), 3284));
        assert_eq!(
            parse_goose_address("[provider]\ntype = \"anthropic\"\n").unwrap(),
            ("127.0.0.1".into(), 3284)
        );
    }

    #[test]
    fn reads_host_and_port() {
        let text = "[goose]\nmode = \"approve\"\nhost = \"::1\"\nport = 3299\n";
        assert_eq!(parse_goose_address(text).unwrap(), ("::1".into(), 3299));
    }

    #[test]
    fn rejects_bad_values() {
        assert!(parse_goose_address("[goose]\nport = \"x\"\n").is_err());
        assert!(parse_goose_address("[goose]\nport = 70000\n").is_err());
        assert!(parse_goose_address("[goose\n").is_err());
    }
}
