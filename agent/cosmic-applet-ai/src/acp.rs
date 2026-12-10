//! ACP (Agent Client Protocol) client for `goose serve`: JSON-RPC 2.0 over a
//! WebSocket at ws://host:port/acp with the secret in X-Secret-Key. The same
//! protocol as agent/src/ai_agent/acp_client.py, run as an iced subscription
//! that keeps one session open and reconnects when goose restarts.
//!
//!   applet -> goose  initialize, session/new, session/prompt (requests),
//!                    session/cancel (notification)
//!   goose -> applet  session/update (notification),
//!                    session/request_permission (request)

use std::{collections::HashMap, time::Duration};

use cosmic::iced::{Subscription, stream};
use futures::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::sync::mpsc;
use tokio_tungstenite::{
    connect_async,
    tungstenite::{Message as Ws, client::IntoClientRequest, http::HeaderValue},
};

use crate::config;

const PROTOCOL_VERSION: u64 = 1;
/// goose's working directory for sessions: the agent's own home.
const AGENT_CWD: &str = "/var/lib/ai";
const MAX_ARGS_SHOWN: usize = 600;

/// From the connection to the applet.
#[derive(Debug, Clone)]
pub enum Event {
    /// Once, at start: where to send commands.
    Ready(mpsc::UnboundedSender<Command>),
    /// A new session is open (after connecting, or after Command::NewSession).
    SessionStarted { reconnected: bool },
    Disconnected(String),
    Text(String),
    ToolCall { id: String, title: String },
    ToolFailed { id: String },
    Permission(PermissionRequest),
    /// The answer to a prompt is complete (stop reason from goose).
    TurnEnded(String),
    PromptFailed(String),
}

#[derive(Debug, Clone)]
pub struct PermissionRequest {
    /// JSON-RPC id of goose's request, echoed in the answer.
    pub request_id: Value,
    pub title: String,
    pub arguments: String,
    pub allow_once: Option<String>,
    pub allow_always: Option<String>,
    pub reject_once: Option<String>,
}

/// From the applet to the connection.
#[derive(Debug, Clone)]
pub enum Command {
    Prompt(String),
    Cancel,
    /// option_id None cancels the request, which goose treats as a refusal.
    Answer { request_id: Value, option_id: Option<String> },
    NewSession,
}

pub fn subscription() -> Subscription<Event> {
    Subscription::run_with("lfs-ai-acp", |_| {
        stream::channel(64, async |mut out: futures::channel::mpsc::Sender<Event>| {
            let (tx, mut rx) = mpsc::unbounded_channel();
            let _ = out.send(Event::Ready(tx)).await;
            let mut delay = 1u64;
            let mut was_connected = false;
            loop {
                let (connected, reason) = connection(&mut out, &mut rx, was_connected).await;
                was_connected |= connected;
                if connected {
                    delay = 1;
                }
                let _ = out.send(Event::Disconnected(reason)).await;
                // Wait before trying again; prompts sent meanwhile fail at once.
                let wait = tokio::time::sleep(Duration::from_secs(delay));
                tokio::pin!(wait);
                loop {
                    tokio::select! {
                        () = &mut wait => break,
                        cmd = rx.recv() => match cmd {
                            None => return,
                            Some(Command::Prompt(_)) => {
                                let _ = out.send(Event::PromptFailed(
                                    "not connected to the agent".into())).await;
                            }
                            Some(_) => {}
                        },
                    }
                }
                delay = (delay * 2).min(30);
            }
        })
    })
}

/// `cosmic-applet-ai --check [QUESTION]`: connect and open a session the way
/// the applet does, ask QUESTION if given and print the answer, without a
/// panel. Approval questions are refused. Exit status 0 when all went well.
pub async fn check(question: Option<String>) -> i32 {
    let (mut out, mut events) = futures::channel::mpsc::channel(64);
    let (tx, mut rx) = mpsc::unbounded_channel();
    tokio::spawn(async move {
        let (_, reason) = connection(&mut out, &mut rx, false).await;
        let _ = out.send(Event::Disconnected(reason)).await;
    });
    while let Some(event) = events.next().await {
        match event {
            Event::SessionStarted { .. } => {
                println!("connected: session open");
                match &question {
                    Some(q) => {
                        let _ = tx.send(Command::Prompt(q.clone()));
                    }
                    None => return 0,
                }
            }
            Event::Text(t) => print!("{t}"),
            Event::ToolCall { title, .. } => println!("\n  tool: {title}"),
            Event::ToolFailed { id } => println!("\n  tool failed: {id}"),
            Event::Permission(p) => {
                println!("\n  approval asked for {} {}: refused (--check never allows)", p.title, p.arguments);
                let _ = tx.send(Command::Answer { request_id: p.request_id, option_id: p.reject_once });
            }
            Event::TurnEnded(reason) => {
                println!("\nanswer complete ({reason})");
                return 0;
            }
            Event::PromptFailed(e) => {
                eprintln!("\nquestion failed: {e}");
                return 1;
            }
            Event::Disconnected(reason) => {
                eprintln!("cosmic-applet-ai: {reason}");
                return 1;
            }
            Event::Ready(_) => {}
        }
    }
    1
}

#[derive(Clone, Copy)]
enum Pending {
    Initialize,
    NewSession,
    Prompt,
}

struct Conn {
    next_id: u64,
    pending: HashMap<u64, Pending>,
    session: Option<String>,
    prompting: bool,
    tools: HashMap<String, String>,
}

impl Conn {
    fn request(&mut self, kind: Pending, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.pending.insert(id, kind);
        json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params})
    }
}

/// One connection, until it ends. Returns whether a session was opened, and why it ended.
async fn connection(
    out: &mut futures::channel::mpsc::Sender<Event>,
    rx: &mut mpsc::UnboundedReceiver<Command>,
    reconnecting: bool,
) -> (bool, String) {
    let ep = match config::endpoint() {
        Ok(ep) => ep,
        Err(e) => return (false, e),
    };
    let mut req = match ep.url.as_str().into_client_request() {
        Ok(r) => r,
        Err(e) => return (false, format!("bad address {}: {e}", ep.url)),
    };
    match HeaderValue::from_str(&ep.secret) {
        Ok(v) => {
            req.headers_mut().insert("X-Secret-Key", v);
        }
        Err(_) => return (false, "the ACP secret is not a valid header value".into()),
    }
    let ws = match tokio::time::timeout(Duration::from_secs(10), connect_async(req)).await {
        Err(_) => return (false, format!("no answer from goose at {}", ep.url)),
        Ok(Err(tokio_tungstenite::tungstenite::Error::Http(r))) if r.status().as_u16() == 401 => {
            return (false, "goose refused the ACP secret (401): reinstall it with system/install-agent.sh".into());
        }
        Ok(Err(e)) => {
            return (false, format!("cannot reach goose at {} ({e}). Is ai-goose.service running?", ep.url));
        }
        Ok(Ok((ws, _))) => ws,
    };
    let (mut sink, mut incoming) = ws.split();
    let mut conn = Conn {
        next_id: 1,
        pending: HashMap::new(),
        session: None,
        prompting: false,
        tools: HashMap::new(),
    };
    let mut opened = false;
    let mut first_session = true;

    let init = conn.request(Pending::Initialize, "initialize", json!({
        "protocolVersion": PROTOCOL_VERSION,
        // No file system or terminal access for the agent through us.
        "clientCapabilities": {"fs": {"readTextFile": false, "writeTextFile": false},
                               "terminal": false},
        "clientInfo": {"name": "cosmic-applet-ai", "version": env!("CARGO_PKG_VERSION")},
    }));
    if let Err(e) = sink.send(text(&init)).await {
        return (false, format!("connection to goose lost: {e}"));
    }

    loop {
        let mut send: Vec<Value> = Vec::new();
        tokio::select! {
            msg = incoming.next() => {
                let raw = match msg {
                    None | Some(Ok(Ws::Close(_))) => return (opened, "goose closed the connection".into()),
                    Some(Err(e)) => return (opened, format!("connection to goose lost: {e}")),
                    Some(Ok(Ws::Text(t))) => t,
                    Some(Ok(_)) => continue,   // ping/pong are answered by tungstenite
                };
                let Ok(msg) = serde_json::from_str::<Value>(raw.as_str()) else { continue };
                match classify(&msg) {
                    Incoming::Response { id, result } => {
                        match (conn.pending.remove(&id), result) {
                            (Some(Pending::Initialize), Ok(_)) => {
                                // An empty mcpServers list keeps the extensions of goose's config.yaml.
                                send.push(conn.request(Pending::NewSession, "session/new",
                                    json!({"cwd": AGENT_CWD, "mcpServers": []})));
                            }
                            (Some(Pending::NewSession), Ok(result)) => {
                                let Some(sid) = result.get("sessionId").and_then(Value::as_str) else {
                                    return (opened, "goose sent no session id".into());
                                };
                                conn.session = Some(sid.to_string());
                                opened = true;
                                let _ = out.send(Event::SessionStarted {
                                    reconnected: reconnecting && first_session,
                                }).await;
                                first_session = false;
                            }
                            (Some(Pending::Prompt), result) => {
                                conn.prompting = false;
                                let _ = out.send(match result {
                                    Ok(r) => Event::TurnEnded(
                                        r.get("stopReason").and_then(Value::as_str).unwrap_or("").into()),
                                    Err(e) => Event::PromptFailed(e),
                                }).await;
                            }
                            (Some(Pending::Initialize | Pending::NewSession), Err(e)) => {
                                return (opened, format!("goose: {e}"));
                            }
                            (None, _) => {}
                        }
                    }
                    Incoming::Request { id, method, params } => {
                        if method == "session/request_permission" {
                            let _ = out.send(Event::Permission(permission(id, &params, &conn.tools))).await;
                        } else {
                            // fs/*, terminal/*: we announce no such capabilities.
                            send.push(json!({"jsonrpc": "2.0", "id": id, "error": {
                                "code": -32601, "message": format!("method not supported: {method}")}}));
                        }
                    }
                    Incoming::Update(update) => {
                        if let Some(event) = update_event(&update, &mut conn.tools) {
                            let _ = out.send(event).await;
                        }
                    }
                    Incoming::Other => {}
                }
            }
            cmd = rx.recv() => match cmd {
                None => return (opened, "the applet is closing".into()),
                Some(Command::Prompt(prompt)) => match (&conn.session, conn.prompting) {
                    (None, _) => {
                        let _ = out.send(Event::PromptFailed("the session is not open yet".into())).await;
                    }
                    (Some(_), true) => {
                        let _ = out.send(Event::PromptFailed("the agent is still answering".into())).await;
                    }
                    (Some(sid), false) => {
                        let params = json!({"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]});
                        send.push(conn.request(Pending::Prompt, "session/prompt", params));
                        conn.prompting = true;
                    }
                },
                Some(Command::Cancel) => {
                    if let (Some(sid), true) = (&conn.session, conn.prompting) {
                        send.push(json!({"jsonrpc": "2.0", "method": "session/cancel",
                                         "params": {"sessionId": sid}}));
                    }
                }
                Some(Command::Answer { request_id, option_id }) => {
                    send.push(answer(request_id, option_id));
                }
                Some(Command::NewSession) => {
                    if let (Some(sid), true) = (&conn.session, conn.prompting) {
                        send.push(json!({"jsonrpc": "2.0", "method": "session/cancel",
                                         "params": {"sessionId": sid}}));
                    }
                    conn.session = None;
                    conn.tools.clear();
                    send.push(conn.request(Pending::NewSession, "session/new",
                        json!({"cwd": AGENT_CWD, "mcpServers": []})));
                }
            },
        }
        for msg in send {
            if let Err(e) = sink.send(text(&msg)).await {
                return (opened, format!("connection to goose lost: {e}"));
            }
        }
    }
}

fn text(v: &Value) -> Ws {
    Ws::Text(v.to_string().into())
}

#[derive(Debug, PartialEq)]
enum Incoming {
    Response { id: u64, result: Result<Value, String> },
    Request { id: Value, method: String, params: Value },
    Update(Value),
    Other,
}

fn classify(msg: &Value) -> Incoming {
    let params = msg.get("params").cloned().unwrap_or(Value::Null);
    match (msg.get("method").and_then(Value::as_str), msg.get("id")) {
        (None, Some(id)) => {
            let Some(id) = id.as_u64() else { return Incoming::Other };
            let result = match msg.get("error") {
                Some(e) => {
                    let mut text = e.get("message").and_then(Value::as_str).unwrap_or("error").to_string();
                    if let Some(data) = e.get("data").filter(|d| !d.is_null()) {
                        let data = data.as_str().map(str::to_string).unwrap_or_else(|| data.to_string());
                        text = format!("{text}: {data}");
                    }
                    Err(text)
                }
                None => Ok(msg.get("result").cloned().unwrap_or(Value::Null)),
            };
            Incoming::Response { id, result }
        }
        (Some(method), Some(id)) => Incoming::Request {
            id: id.clone(),
            method: method.to_string(),
            params,
        },
        (Some("session/update"), None) => Incoming::Update(params.get("update").cloned().unwrap_or(Value::Null)),
        _ => Incoming::Other,
    }
}

fn update_event(update: &Value, tools: &mut HashMap<String, String>) -> Option<Event> {
    let s = |v: &Value, k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
    match update.get("sessionUpdate").and_then(Value::as_str)? {
        "agent_message_chunk" => {
            let content = update.get("content")?;
            (s(content, "type")? == "text").then(|| Event::Text(s(content, "text").unwrap_or_default()))
        }
        "tool_call" => {
            let id = s(update, "toolCallId").unwrap_or_default();
            let title = s(update, "title").unwrap_or_else(|| "tool".into());
            tools.insert(id.clone(), title.clone());
            Some(Event::ToolCall { id, title })
        }
        "tool_call_update" if s(update, "status").as_deref() == Some("failed") => {
            Some(Event::ToolFailed { id: s(update, "toolCallId").unwrap_or_default() })
        }
        _ => None,
    }
}

fn permission(request_id: Value, params: &Value, tools: &HashMap<String, String>) -> PermissionRequest {
    let call = params.get("toolCall").cloned().unwrap_or(Value::Null);
    let title = call
        .get("title")
        .and_then(Value::as_str)
        .map(str::to_string)
        .or_else(|| call.get("toolCallId").and_then(Value::as_str).and_then(|id| tools.get(id).cloned()))
        .unwrap_or_else(|| "tool".into());
    let arguments = match call.get("rawInput") {
        None | Some(Value::Null) => String::new(),
        Some(Value::Object(m)) if m.is_empty() => String::new(),
        Some(Value::String(s)) => short(s),
        Some(v) => short(&v.to_string()),
    };
    let options = params.get("options").and_then(Value::as_array).cloned().unwrap_or_default();
    let option = |kind: &str| {
        options
            .iter()
            .find(|o| o.get("kind").and_then(Value::as_str) == Some(kind))
            .and_then(|o| o.get("optionId").and_then(Value::as_str))
            .map(str::to_string)
    };
    PermissionRequest {
        request_id,
        title,
        arguments,
        allow_once: option("allow_once"),
        allow_always: option("allow_always"),
        reject_once: option("reject_once"),
    }
}

fn short(text: &str) -> String {
    match text.char_indices().nth(MAX_ARGS_SHOWN) {
        Some((i, _)) => format!("{} …", &text[..i]),
        None => text.to_string(),
    }
}

fn answer(request_id: Value, option_id: Option<String>) -> Value {
    let outcome = match option_id {
        Some(id) => json!({"outcome": "selected", "optionId": id}),
        None => json!({"outcome": "cancelled"}),
    };
    json!({"jsonrpc": "2.0", "id": request_id, "result": {"outcome": outcome}})
}

/// goose's tool name from the title it shows ("actions: restart service" ->
/// "actions__restart_service"), as `ai-approvals` takes it.
pub fn tool_name(title: &str) -> String {
    // goose may add the main argument after " · ", which is not part of the name.
    let title = title.split(" · ").next().unwrap_or(title);
    match title.split_once(": ") {
        Some((ext, rest)) => format!("{ext}__{}", rest.replace(' ', "_")),
        None => title.replace(' ', "_"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_messages() {
        assert_eq!(
            classify(&json!({"jsonrpc": "2.0", "id": 3, "result": {"sessionId": "s"}})),
            Incoming::Response { id: 3, result: Ok(json!({"sessionId": "s"})) }
        );
        assert_eq!(
            classify(&json!({"id": 4, "error": {"code": -32603, "message": "Internal error", "data": "no cwd"}})),
            Incoming::Response { id: 4, result: Err("Internal error: no cwd".into()) }
        );
        assert_eq!(
            classify(&json!({"id": "x", "method": "fs/read_text_file", "params": {}})),
            Incoming::Request { id: json!("x"), method: "fs/read_text_file".into(), params: json!({}) }
        );
        assert_eq!(
            classify(&json!({"method": "session/update", "params": {"update": {"a": 1}}})),
            Incoming::Update(json!({"a": 1}))
        );
    }

    #[test]
    fn updates_become_events() {
        let mut tools = HashMap::new();
        let ev = update_event(
            &json!({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hej"}}),
            &mut tools,
        );
        assert!(matches!(ev, Some(Event::Text(t)) if t == "Hej"));
        let ev = update_event(
            &json!({"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "systemd: unit status"}),
            &mut tools,
        );
        assert!(matches!(ev, Some(Event::ToolCall { ref id, ref title }) if id == "t1" && title == "systemd: unit status"));
        assert_eq!(tools["t1"], "systemd: unit status");
        let ev = update_event(
            &json!({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "failed"}),
            &mut tools,
        );
        assert!(matches!(ev, Some(Event::ToolFailed { ref id }) if id == "t1"));
        let ev = update_event(
            &json!({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}),
            &mut tools,
        );
        assert!(ev.is_none());
    }

    #[test]
    fn permission_request() {
        let mut tools = HashMap::new();
        tools.insert("t9".to_string(), "actions: restart service".to_string());
        let params = json!({
            "sessionId": "s",
            "toolCall": {"toolCallId": "t9", "rawInput": {"unit": "cups.service", "reason": "stuck"}},
            "options": [
                {"optionId": "a1", "kind": "allow_once", "name": "Allow"},
                {"optionId": "a2", "kind": "allow_always", "name": "Always"},
                {"optionId": "r1", "kind": "reject_once", "name": "Deny"},
            ]
        });
        let p = permission(json!(7), &params, &tools);
        assert_eq!(p.title, "actions: restart service");
        assert!(p.arguments.contains("cups.service"));
        assert_eq!(p.allow_once.as_deref(), Some("a1"));
        assert_eq!(p.allow_always.as_deref(), Some("a2"));
        assert_eq!(p.reject_once.as_deref(), Some("r1"));
        assert_eq!(
            answer(json!(7), Some("a2".to_string())),
            json!({"jsonrpc": "2.0", "id": 7, "result": {"outcome": {"outcome": "selected", "optionId": "a2"}}})
        );
        assert_eq!(
            answer(json!(7), None)["result"]["outcome"],
            json!({"outcome": "cancelled"})
        );
    }

    #[test]
    fn long_arguments_are_cut() {
        let s = "å".repeat(700);
        let cut = short(&s);
        assert!(cut.ends_with(" …"));
        assert_eq!(cut.chars().count(), MAX_ARGS_SHOWN + 2);
    }

    #[test]
    fn tool_names() {
        assert_eq!(tool_name("actions: restart service"), "actions__restart_service");
        assert_eq!(tool_name("shell"), "shell");
        assert_eq!(tool_name("changes: edit config · /etc/locale.conf"), "changes__edit_config");
    }
}
