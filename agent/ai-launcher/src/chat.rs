//! The conversation with the agent, in the launcher itself. The connection to
//! goose (../cosmic-applet-ai/src/acp.rs) is made with the first question and
//! closed with the conversation, so an idle launcher holds none.

use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

use cosmic::widget::markdown;
use tokio::sync::mpsc::UnboundedSender;

use crate::{
    acp::{Command, Event, PermissionRequest, tool_name},
    words::{sv, tr},
};

/// A conversation nobody has gone on with for so long is closed.
const LEFT: Duration = Duration::from_secs(30 * 60);

#[derive(Debug, Clone, PartialEq)]
pub enum Status {
    Connecting,
    Ready,
    Working,
    /// The connection is gone. The next question makes a new one.
    Lost,
}

pub enum Entry {
    You(String),
    Agent(markdown::Content),
    Tool { title: String, failed: bool },
    Note(String),
    Problem(String),
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Choice {
    Once,
    Always,
    Deny,
}

/// Something to tell a user who does not have the launcher open.
#[derive(Debug, Clone, PartialEq)]
pub enum News {
    Asks(String),
    Answered,
    Failed,
}

pub struct Chat {
    commands: Option<UnboundedSender<Command>>,
    pub status: Status,
    pub entries: Vec<Entry>,
    /// toolCallId -> its line.
    tools: HashMap<String, usize>,
    pub permission: Option<PermissionRequest>,
    /// Asked before the session was open.
    waiting: Option<String>,
    /// The latest question.
    pub question: String,
    touched: Instant,
    /// An answer or a question came while the launcher was closed.
    pub unseen: bool,
}

impl Chat {
    pub fn new(question: String) -> Self {
        let mut chat = Self {
            commands: None,
            status: Status::Connecting,
            entries: Vec::new(),
            tools: HashMap::new(),
            permission: None,
            waiting: None,
            question: String::new(),
            touched: Instant::now(),
            unseen: false,
        };
        chat.ask(question);
        chat
    }

    /// Whether there is to be a connection.
    pub fn connected(&self) -> bool {
        self.status != Status::Lost
    }

    pub fn may_ask(&self) -> bool {
        matches!(self.status, Status::Ready | Status::Lost) && self.permission.is_none()
    }

    pub fn is_left(&self) -> bool {
        self.may_ask() && !self.unseen && self.touched.elapsed() > LEFT
    }

    fn send(&self, command: Command) {
        if let Some(tx) = &self.commands {
            let _ = tx.send(command);
        }
    }

    pub fn ask(&mut self, question: String) {
        self.touched = Instant::now();
        self.entries.push(Entry::You(question.clone()));
        self.question.clone_from(&question);
        if self.status == Status::Ready {
            self.status = Status::Working;
            self.send(Command::Prompt(question));
        } else {
            self.commands = None;
            self.status = Status::Connecting;
            self.waiting = Some(question);
        }
    }

    pub fn stop(&mut self) {
        if self.permission.is_some() {
            self.answer(Choice::Deny);
        }
        self.send(Command::Cancel);
    }

    pub fn answer(&mut self, choice: Choice) {
        let Some(p) = self.permission.take() else { return };
        self.touched = Instant::now();
        let (option_id, note) = match choice {
            Choice::Once => (p.allow_once, format!("{}: {}", tr("Tilläts en gång", "Allowed once"), p.title)),
            Choice::Always => {
                let undo = tool_name(&p.title);
                let note = if sv() {
                    format!("Tillåts alltid: {} körs nu utan fråga. Ångra: sudo ai-approvals ask {undo}", p.title)
                } else {
                    format!("Always allowed: {} now runs without asking. Undo: sudo ai-approvals ask {undo}", p.title)
                };
                (p.allow_always, note)
            }
            Choice::Deny => (p.reject_once, format!("{}: {}", tr("Nekades", "Denied"), p.title)),
        };
        self.entries.push(Entry::Note(note));
        self.send(Command::Answer { request_id: p.request_id, option_id });
    }

    pub fn on_event(&mut self, event: Event) -> Option<News> {
        self.touched = Instant::now();
        match event {
            Event::Ready(tx) => self.commands = Some(tx),
            Event::SessionStarted { .. } => {
                self.status = Status::Ready;
                if let Some(question) = self.waiting.take() {
                    self.status = Status::Working;
                    self.send(Command::Prompt(question));
                }
            }
            Event::Disconnected(reason) => {
                // A question in the air is lost with the connection.
                self.permission = None;
                self.waiting = None;
                self.commands = None;
                if self.status == Status::Lost {
                    return None;
                }
                let worked = self.status != Status::Ready;
                self.status = Status::Lost;
                self.entries.push(Entry::Problem(format!(
                    "{}: {reason}",
                    tr("Når inte agenten", "Cannot reach the agent")
                )));
                self.entries.push(Entry::Note(
                    tr("Nästa fråga börjar ett nytt samtal.", "The next question begins a new conversation.").into(),
                ));
                return worked.then_some(News::Failed);
            }
            Event::Text(text) => match self.entries.last_mut() {
                Some(Entry::Agent(answer)) => answer.push_str(&text),
                _ => self.entries.push(Entry::Agent(markdown::Content::parse(&text))),
            },
            Event::ToolCall { id, title } => {
                self.tools.insert(id, self.entries.len());
                self.entries.push(Entry::Tool { title, failed: false });
            }
            Event::ToolFailed { id } => {
                if let Some(Entry::Tool { failed, .. }) = self.tools.get(&id).and_then(|i| self.entries.get_mut(*i)) {
                    *failed = true;
                }
            }
            Event::Permission(p) => {
                let title = p.title.clone();
                if let Some(old) = self.permission.replace(p) {
                    // Only one at a time: what was left unanswered is refused.
                    self.send(Command::Answer { request_id: old.request_id, option_id: old.reject_once });
                }
                return Some(News::Asks(title));
            }
            Event::TurnEnded(reason) => {
                self.permission = None;
                self.status = Status::Ready;
                if reason == "cancelled" {
                    self.entries.push(Entry::Note(tr("Avbrutet.", "Stopped.").into()));
                } else {
                    return Some(News::Answered);
                }
            }
            Event::PromptFailed(reason) => {
                self.permission = None;
                self.status = Status::Ready;
                self.entries.push(Entry::Problem(reason));
                return Some(News::Failed);
            }
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tokio::sync::mpsc::unbounded_channel;

    fn permission(id: u64) -> Event {
        Event::Permission(PermissionRequest {
            request_id: json!(id),
            title: "actions: restart service".into(),
            arguments: String::new(),
            allow_once: Some("once".into()),
            allow_always: Some("always".into()),
            reject_once: Some("deny".into()),
        })
    }

    #[test]
    fn a_question_waits_for_the_session() {
        let (tx, mut rx) = unbounded_channel();
        let mut chat = Chat::new("Hej".into());
        assert!(chat.connected() && !chat.may_ask());
        chat.on_event(Event::Ready(tx));
        assert!(rx.try_recv().is_err());
        chat.on_event(Event::SessionStarted { reconnected: false });
        assert!(matches!(rx.try_recv(), Ok(Command::Prompt(q)) if q == "Hej"));
        assert_eq!(chat.status, Status::Working);
        chat.on_event(Event::Text("Hej ".into()));
        chat.on_event(Event::Text("själv".into()));
        assert_eq!(chat.entries.len(), 2);
        assert_eq!(chat.on_event(Event::TurnEnded("end_turn".into())), Some(News::Answered));
        assert!(chat.may_ask());
        chat.ask("Och nu?".into());
        assert!(matches!(rx.try_recv(), Ok(Command::Prompt(q)) if q == "Och nu?"));
    }

    #[test]
    fn approvals() {
        let (tx, mut rx) = unbounded_channel();
        let mut chat = Chat::new("x".into());
        chat.on_event(Event::Ready(tx));
        chat.on_event(Event::SessionStarted { reconnected: false });
        let _ = rx.try_recv();
        assert!(matches!(chat.on_event(permission(1)), Some(News::Asks(_))));
        assert!(!chat.may_ask());
        // A second one: the first is refused, never allowed.
        chat.on_event(permission(2));
        assert!(matches!(rx.try_recv(), Ok(Command::Answer { request_id, option_id })
            if request_id == json!(1) && option_id.as_deref() == Some("deny")));
        chat.answer(Choice::Once);
        assert!(matches!(rx.try_recv(), Ok(Command::Answer { option_id, .. }) if option_id.as_deref() == Some("once")));
        // There is nothing left to answer.
        chat.answer(Choice::Always);
        assert!(rx.try_recv().is_err());
        // Stop refuses what is asked.
        chat.on_event(permission(3));
        chat.stop();
        assert!(matches!(rx.try_recv(), Ok(Command::Answer { option_id, .. }) if option_id.as_deref() == Some("deny")));
        assert!(matches!(rx.try_recv(), Ok(Command::Cancel)));
    }

    #[test]
    fn a_lost_connection_is_made_again_by_the_next_question() {
        let mut chat = Chat::new("x".into());
        assert_eq!(chat.on_event(Event::Disconnected("no answer".into())), Some(News::Failed));
        assert!(!chat.connected() && chat.may_ask());
        assert_eq!(chat.on_event(Event::Disconnected("no answer".into())), None);
        chat.ask("y".into());
        assert!(chat.connected());
        let (tx, mut rx) = unbounded_channel();
        chat.on_event(Event::Ready(tx));
        chat.on_event(Event::SessionStarted { reconnected: false });
        assert!(matches!(rx.try_recv(), Ok(Command::Prompt(q)) if q == "y"));
    }
}
