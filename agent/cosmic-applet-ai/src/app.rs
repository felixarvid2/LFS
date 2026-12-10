//! The panel applet: an icon showing the agent's state, and a popup with the
//! conversation, a question field and buttons for the agent's approvals.

use std::collections::HashMap;

use cosmic::{
    Element, Task, app,
    cosmic_theme::Spacing,
    iced::{Alignment, Length, Limits, Subscription, widget::column, widget::row, window},
    theme,
    widget::{self, button, container, divider, icon, space, text, text_input},
};
use tokio::sync::mpsc::UnboundedSender;

use crate::acp::{self, Command, Event, PermissionRequest};
use crate::health::{self, Finding};

const APP_ID: &str = "lfs.ainative.CosmicAppletAi";
const WIDTH: f32 = 440.0;
const TRANSCRIPT_HEIGHT: f32 = 380.0;
/// How often the health report is read again (ai-health.timer writes it hourly).
const HEALTH_EVERY: std::time::Duration = std::time::Duration::from_secs(60);

#[derive(Debug, Clone, PartialEq)]
enum Status {
    Connecting,
    Disconnected(String),
    Idle,
    Working,
}

#[derive(Debug, Clone)]
enum Entry {
    You(String),
    Agent(String),
    Tool { title: String, failed: bool },
    Note(String),
    Problem(String),
}

#[derive(Debug, Clone, Copy)]
pub enum Choice {
    Once,
    Always,
    Deny,
}

#[derive(Debug, Clone)]
pub enum Message {
    TogglePopup,
    Closed(window::Id),
    Acp(Event),
    Input(String),
    Send,
    Stop,
    NewConversation,
    Answer(Choice),
    HealthTick,
    AskAbout(usize),
}

pub struct AiApplet {
    core: app::Core,
    popup: Option<window::Id>,
    commands: Option<UnboundedSender<Command>>,
    status: Status,
    transcript: Vec<Entry>,
    /// toolCallId -> index of its line in the transcript.
    tools: HashMap<String, usize>,
    input: String,
    permission: Option<PermissionRequest>,
    input_id: widget::Id,
    /// Problems and warnings from the health check.
    health: Vec<Finding>,
}

impl AiApplet {
    fn command(&self, cmd: Command) {
        if let Some(tx) = &self.commands {
            let _ = tx.send(cmd);
        }
    }

    fn icon_name(&self) -> &'static str {
        match (&self.status, &self.permission) {
            (_, Some(_)) => "dialog-question-symbolic",
            (Status::Working, None) => "emblem-synchronizing-symbolic",
            (Status::Idle, None) if !self.health.is_empty() => "dialog-warning-symbolic",
            (Status::Idle, None) => "chat-symbolic",
            (Status::Connecting | Status::Disconnected(_), None) => "user-offline-symbolic",
        }
    }

    fn status_text(&self) -> String {
        match (&self.status, &self.permission) {
            (_, Some(_)) => "Waiting for your approval".into(),
            (Status::Connecting, _) => "Connecting…".into(),
            (Status::Disconnected(_), _) => "Not connected".into(),
            (Status::Idle, _) if self.health.len() == 1 => "Ready · 1 thing to look at".into(),
            (Status::Idle, _) if !self.health.is_empty() => {
                format!("Ready · {} things to look at", self.health.len())
            }
            (Status::Idle, _) => "Ready".into(),
            (Status::Working, _) => "Working…".into(),
        }
    }

    fn push_text(&mut self, chunk: &str) {
        if let Some(Entry::Agent(text)) = self.transcript.last_mut() {
            text.push_str(chunk);
        } else {
            self.transcript.push(Entry::Agent(chunk.to_string()));
        }
    }

    fn ready(&self) -> bool {
        self.status == Status::Idle && self.permission.is_none()
    }

    fn ask(&mut self, question: String) {
        self.transcript.push(Entry::You(question.clone()));
        self.status = Status::Working;
        self.command(Command::Prompt(question));
    }

    fn answer(&mut self, choice: Choice) {
        let Some(p) = self.permission.take() else { return };
        let option_id = match choice {
            Choice::Once => p.allow_once.clone(),
            Choice::Always => p.allow_always.clone().or_else(|| p.allow_once.clone()),
            Choice::Deny => p.reject_once.clone(),
        };
        self.transcript.push(Entry::Note(match choice {
            Choice::Once => format!("Allowed once: {}", p.title),
            Choice::Always if p.allow_always.is_some() => format!(
                "Always allowed: {} now runs without asking. Undo: sudo ai-approvals ask {}",
                p.title,
                acp::tool_name(&p.title)
            ),
            Choice::Always => format!("Allowed once: {}", p.title),
            Choice::Deny => format!("Denied: {}", p.title),
        }));
        self.command(Command::Answer { request_id: p.request_id, option_id });
    }

    /// The popup is closed: tell the user something waits for them.
    fn notify_waiting(&self, title: &str) {
        if self.popup.is_some() {
            return;
        }
        let summary = "The agent is waiting for your approval".to_string();
        let body = format!("{title}\nOpen the AI agent in the panel to answer.");
        // Fire and forget; a thread reaps the process. No notify-send: no notification.
        std::thread::spawn(move || {
            let _ = std::process::Command::new("notify-send")
                .args(["--app-name=AI agent", "--icon=dialog-question", "--urgency=critical"])
                .arg(summary)
                .arg(body)
                .status();
        });
    }

    fn on_event(&mut self, event: Event) {
        match event {
            Event::Ready(tx) => self.commands = Some(tx),
            Event::SessionStarted { reconnected } => {
                if reconnected {
                    self.transcript.push(Entry::Note(
                        "Connected again. The agent has started a new conversation.".into(),
                    ));
                }
                self.status = Status::Idle;
            }
            Event::Disconnected(reason) => {
                // A question in the air is lost with the connection.
                self.permission = None;
                if self.status != Status::Disconnected(reason.clone()) {
                    if matches!(self.status, Status::Working | Status::Idle) {
                        self.transcript.push(Entry::Problem(format!("Lost the agent: {reason}")));
                    }
                    self.status = Status::Disconnected(reason);
                }
            }
            Event::Text(chunk) => self.push_text(&chunk),
            Event::ToolCall { id, title } => {
                self.tools.insert(id, self.transcript.len());
                self.transcript.push(Entry::Tool { title, failed: false });
            }
            Event::ToolFailed { id } => {
                if let Some(Entry::Tool { failed, .. }) =
                    self.tools.get(&id).and_then(|&i| self.transcript.get_mut(i))
                {
                    *failed = true;
                }
            }
            Event::Permission(p) => {
                self.notify_waiting(&p.title);
                if let Some(old) = self.permission.replace(p) {
                    // Only one question at a time: refuse what was left unanswered.
                    self.command(Command::Answer {
                        request_id: old.request_id,
                        option_id: old.reject_once,
                    });
                }
            }
            Event::TurnEnded(reason) => {
                self.permission = None;
                // Not Working: the turn of a conversation already left (New conversation).
                if self.status == Status::Working {
                    if reason == "cancelled" {
                        self.transcript.push(Entry::Note("Stopped.".into()));
                    }
                    self.status = Status::Idle;
                }
            }
            Event::PromptFailed(e) => {
                self.permission = None;
                self.transcript.push(Entry::Problem(e));
                if self.status == Status::Working {
                    self.status = Status::Idle;
                }
            }
        }
    }

    fn entry_view<'a>(&self, entry: &'a Entry, space_xxs: u16) -> Element<'a, Message> {
        match entry {
            Entry::You(t) => container(text::body(t.as_str()))
                .padding([space_xxs * 2, space_xxs * 3])
                .width(Length::Fill)
                .class(theme::Container::Card)
                .into(),
            Entry::Agent(t) => text::body(t.trim()).width(Length::Fill).into(),
            Entry::Tool { title, failed } => row![
                icon::from_name(if *failed { "dialog-error-symbolic" } else { "system-run-symbolic" })
                    .size(14)
                    .symbolic(true)
                    .icon(),
                text::caption(if *failed { format!("{title} failed") } else { title.clone() }),
            ]
            .spacing(space_xxs)
            .align_y(Alignment::Center)
            .into(),
            Entry::Note(t) => text::caption(t.as_str()).width(Length::Fill).into(),
            Entry::Problem(t) => row![
                icon::from_name("dialog-warning-symbolic").size(14).symbolic(true).icon(),
                text::caption(t.as_str()).width(Length::Fill),
            ]
            .spacing(space_xxs)
            .into(),
        }
    }

    fn health_view(&self, spacing: &Spacing) -> Element<'_, Message> {
        let ready = self.ready();
        let mut list = widget::column::with_capacity(health::SHOWN + 1).spacing(spacing.space_xs);
        for (i, f) in self.health.iter().take(health::SHOWN).enumerate() {
            let name = if f.problem { "dialog-error-symbolic" } else { "dialog-warning-symbolic" };
            let mut words = column![text::body(f.title.as_str())];
            if !f.detail.is_empty() {
                words = words.push(text::caption(f.detail.as_str()));
            }
            list = list.push(
                row![
                    icon::from_name(name).size(16).symbolic(true).icon(),
                    words.width(Length::Fill),
                    button::standard("Ask").on_press_maybe(ready.then_some(Message::AskAbout(i))),
                ]
                .spacing(spacing.space_xs)
                .align_y(Alignment::Center),
            );
        }
        if self.health.len() > health::SHOWN {
            list = list.push(text::caption(format!(
                "and {} more: ai-health in a terminal",
                self.health.len() - health::SHOWN
            )));
        }
        container(list)
            .padding(spacing.space_s)
            .width(Length::Fill)
            .class(theme::Container::Card)
            .into()
    }

    fn permission_view<'a>(&self, p: &'a PermissionRequest, spacing: &Spacing) -> Element<'a, Message> {
        let mut buttons = row![button::suggested("Allow once").on_press(Message::Answer(Choice::Once))]
            .spacing(spacing.space_xs);
        if p.allow_always.is_some() {
            buttons = buttons.push(button::standard("Always allow").on_press(Message::Answer(Choice::Always)));
        }
        buttons = buttons.push(space::horizontal().width(Length::Fill));
        buttons = buttons.push(button::destructive("Deny").on_press(Message::Answer(Choice::Deny)));
        let mut card = column![
            text::caption("The agent wants to run:"),
            text::heading(p.title.as_str()),
        ]
        .spacing(spacing.space_xxs);
        if !p.arguments.is_empty() {
            card = card.push(text::monotext(p.arguments.as_str()).size(12));
        }
        card = card.push(buttons);
        container(card)
            .padding(spacing.space_s)
            .width(Length::Fill)
            .class(theme::Container::Card)
            .into()
    }
}

impl cosmic::Application for AiApplet {
    type Executor = cosmic::SingleThreadExecutor;
    type Flags = ();
    type Message = Message;
    const APP_ID: &'static str = APP_ID;

    fn core(&self) -> &app::Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut app::Core {
        &mut self.core
    }

    fn init(core: app::Core, _flags: ()) -> (Self, app::Task<Message>) {
        let applet = Self {
            core,
            popup: None,
            commands: None,
            status: Status::Connecting,
            transcript: Vec::new(),
            tools: HashMap::new(),
            input: String::new(),
            permission: None,
            input_id: widget::Id::unique(),
            health: if cfg!(feature = "demo") { Vec::new() } else { health::load() },
        };
        #[cfg(feature = "demo")]
        return demo(applet);
        #[cfg(not(feature = "demo"))]
        (applet, Task::none())
    }

    fn on_close_requested(&self, id: window::Id) -> Option<Message> {
        Some(Message::Closed(id))
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::TogglePopup => {
                if let Some(p) = self.popup.take() {
                    return cosmic::surface::surface_task(cosmic::surface::action::destroy_popup(p));
                }
                let open = cosmic::surface::surface_task(cosmic::surface::action::app_popup(
                    |_: &AiApplet| Default::default(),
                    |app: &mut AiApplet| {
                        let id = window::Id::unique();
                        app.popup = Some(id);
                        let mut settings = app.core.applet.get_popup_settings(
                            app.core.main_window_id().unwrap(),
                            id,
                            None,
                            None,
                            None,
                        );
                        // A popup opened without a click (demo) has no serial to grab with.
                        settings.grab = !cfg!(feature = "demo");
                        if cfg!(feature = "demo") {
                            settings.positioner.anchor_rect.x += 300;
                        }
                        settings.positioner.size_limits = Limits::NONE
                            .min_width(WIDTH)
                            .max_width(WIDTH)
                            .min_height(1.0)
                            .max_height(900.0);
                        settings
                    },
                    None,
                ));
                return open.chain(text_input::focus(self.input_id.clone()));
            }
            Message::Closed(id) => {
                if self.popup == Some(id) {
                    self.popup = None;
                }
            }
            Message::Acp(event) => self.on_event(event),
            Message::Input(s) => self.input = s,
            Message::Send => {
                let question = self.input.trim().to_string();
                if question.is_empty() || self.status != Status::Idle || self.permission.is_some() {
                    return Task::none();
                }
                self.input.clear();
                self.ask(question);
            }
            Message::Stop => {
                if self.permission.is_some() {
                    self.answer(Choice::Deny);
                }
                self.command(Command::Cancel);
            }
            Message::NewConversation => {
                if self.permission.is_some() {
                    self.answer(Choice::Deny);
                }
                self.transcript.clear();
                self.tools.clear();
                if matches!(self.status, Status::Idle | Status::Working) {
                    self.status = Status::Connecting;
                    self.command(Command::NewSession);
                }
            }
            Message::Answer(choice) => self.answer(choice),
            Message::HealthTick => self.health = health::load(),
            Message::AskAbout(i) => {
                if let Some(question) = self.health.get(i).map(|f| f.ask.clone()) {
                    if self.ready() && !question.is_empty() {
                        self.ask(question);
                    }
                }
            }
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Message> {
        self.core
            .applet
            .icon_button(self.icon_name())
            .on_press_down(Message::TogglePopup)
            .into()
    }

    fn view_window(&self, id: window::Id) -> Element<'_, Message> {
        if self.popup != Some(id) {
            return text("").into();
        }
        let spacing = theme::active().cosmic().spacing;
        let Spacing { space_xxs, space_xs, space_s, .. } = spacing;

        let header = row![
            column![text::heading("AI agent"), text::caption(self.status_text())],
            space::horizontal().width(Length::Fill),
            button::icon(icon::from_name("document-new-symbolic"))
                .tooltip("New conversation")
                .on_press(Message::NewConversation),
        ]
        .align_y(Alignment::Center);

        let body: Element<'_, Message> = match (&self.status, self.transcript.is_empty()) {
            (Status::Disconnected(reason), true) => column![
                text::body("The applet cannot reach the agent."),
                text::caption(reason.as_str()),
            ]
            .spacing(space_xxs)
            .into(),
            (_, true) => text::body(
                "Ask about this computer, for example \"why is the wifi slow?\". \
                 The agent asks here before it changes anything.",
            )
            .into(),
            (_, false) => container(
                widget::scrollable(
                    widget::column::with_children(
                        self.transcript.iter().map(|e| self.entry_view(e, space_xxs)).collect::<Vec<_>>(),
                    )
                    .spacing(space_xs)
                    .padding([0, space_s, 0, 0]),
                )
                .anchor_bottom()
                .height(Length::Shrink),
            )
            .max_height(TRANSCRIPT_HEIGHT)
            .into(),
        };

        let ready = self.ready();
        let field = text_input::text_input("Ask the agent…", self.input.as_str())
            .id(self.input_id.clone())
            .on_input(Message::Input)
            .on_submit(|_| Message::Send)
            .width(Length::Fill);
        let action = if self.status == Status::Working {
            button::standard("Stop").on_press(Message::Stop)
        } else {
            button::suggested("Send").on_press_maybe(ready.then_some(Message::Send))
        };
        let input = row![field, action].spacing(space_xs).align_y(Alignment::Center);

        let mut content = column![header, divider::horizontal::default()]
            .spacing(space_s)
            .padding(space_s);
        if !self.health.is_empty() {
            content = content.push(self.health_view(&spacing));
        }
        content = content.push(body);
        if let Some(p) = &self.permission {
            content = content.push(self.permission_view(p, &spacing));
        }
        content = content.push(input);

        self.core
            .applet
            .popup_container(content)
            .limits(Limits::NONE.min_width(WIDTH).max_width(WIDTH).min_height(1.0).max_height(900.0))
            .into()
    }

    fn subscription(&self) -> Subscription<Message> {
        if cfg!(feature = "demo") {
            return Subscription::none();
        }
        Subscription::batch([
            acp::subscription().map(Message::Acp),
            cosmic::iced::time::every(HEALTH_EVERY).map(|_| Message::HealthTick),
        ])
    }

    fn style(&self) -> Option<cosmic::iced::theme::Style> {
        Some(cosmic::applet::style())
    }
}

#[cfg(feature = "demo")]
fn demo(mut applet: AiApplet) -> (AiApplet, app::Task<Message>) {
    applet.status = Status::Working;
    applet.health = health::parse(
        r#"{"findings": [{"severity": "problem", "title": "cups.service has failed",
            "detail": "CUPS Scheduler", "ask": "Why has cups.service failed?"},
           {"severity": "warning", "title": "Restart to use the new kernel",
            "detail": "Running 7.3.8-ai, installed 7.3.9-ai.", "ask": "Is a restart safe?"}]}"#,
    );
    applet.transcript = vec![
        Entry::You("Varför fungerar inte skrivaren?".into()),
        Entry::Tool { title: "systemd: unit status".into(), failed: false },
        Entry::Tool { title: "systemd: journal".into(), failed: false },
        Entry::Agent("cups.service har hängt sig efter uppdateringen i natt: journalen visar \
            \"scheduler stopped responding\" klockan 03:12. En omstart brukar lösa det.".into()),
        Entry::Tool { title: "network: wifi status".into(), failed: true },
    ];
    applet.permission = Some(PermissionRequest {
        request_id: serde_json::json!(1),
        title: "actions: restart service".into(),
        arguments: r#"{"unit":"cups.service","reason":"the scheduler hangs"}"#.into(),
        allow_once: Some("once".into()),
        allow_always: Some("always".into()),
        reject_once: Some("deny".into()),
    });
    (applet, cosmic::task::message(cosmic::Action::App(Message::TogglePopup)))
}
