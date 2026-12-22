//! The launcher: what is typed, what is chosen and when it is seen.

use std::{
    collections::HashMap,
    path::PathBuf,
    sync::Arc,
    time::{Duration, Instant},
};

use cosmic::{
    Element, Task, app,
    app::CosmicFlags,
    dbus_activation::Details,
    iced::{
        self, Limits, Subscription,
        event::{self, listen_raw, wayland::LayerEvent},
        keyboard::{self, Key, Modifiers, key::Named},
        platform_specific::{
            runtime::wayland::layer_surface::SctkLayerSurfaceSettings,
            shell::commands::{
                activation::request_token,
                layer_surface::{Anchor, KeyboardInteractivity, destroy_layer_surface},
            },
        },
        runtime::platform_specific::wayland::layer_surface::IcedMargin,
        widget::scrollable::AbsoluteOffset,
        window,
    },
    surface::action::{LiveSettings, app_layer_shell},
    widget::{self, icon, text_input},
};

use crate::{
    acp,
    apps::Apps,
    calc,
    chat::{Chat, Choice, News},
    files::{self, Index},
    search::{self, Do, Icon, Item, Section, Sources},
    start,
    usage::Usage,
    view,
    windows::{self, Window},
    words::tr,
};

/// From the top of the screen, below the panel.
const TOP: i32 = 88;
/// How long the compositor has to take the window away before a copy.
const COPY_AFTER: Duration = Duration::from_millis(150);

// --- what starts it ---------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
pub enum Order {
    Open,
    AltTab,
    ShiftAltTab,
    Input(String),
    Close,
}

impl Order {
    pub fn read(words: &[String]) -> Option<Self> {
        match words.iter().map(String::as_str).collect::<Vec<_>>()[..] {
            [] => Some(Self::Open),
            ["alt-tab"] => Some(Self::AltTab),
            ["shift-alt-tab"] => Some(Self::ShiftAltTab),
            ["close"] => Some(Self::Close),
            ["input", ref text @ ..] => Some(Self::Input(text.join(" "))),
            _ => None,
        }
    }
}

/// How it is sent to the launcher that already runs.
impl std::fmt::Display for Order {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Open => f.write_str("open"),
            Self::AltTab => f.write_str("alt-tab"),
            Self::ShiftAltTab => f.write_str("shift-alt-tab"),
            Self::Input(text) => write!(f, "input {text}"),
            Self::Close => f.write_str("close"),
        }
    }
}

#[derive(Debug, Clone)]
pub struct Flags(pub Order);

impl CosmicFlags for Flags {
    type SubCommand = Order;
    type Args = Vec<String>;

    fn action(&self) -> Option<&Order> {
        (self.0 != Order::Open).then_some(&self.0)
    }
}

// --- state ------------------------------------------------------------------------

pub enum Mode {
    Search,
    /// What else can be done with this.
    More(Item),
    Chat,
    /// Alt+Tab: goes to the chosen window when Alt is let go.
    Switch,
}

pub struct Launcher {
    core: app::Core,
    surface: Option<window::Id>,
    hidden: Instant,
    pub mode: Mode,
    pub input: String,
    pub input_id: widget::Id,
    pub items: Vec<Item>,
    pub chosen: usize,
    scrolled: f32,
    pub icons: HashMap<String, icon::Handle>,
    apps: Arc<Apps>,
    windows: Vec<Window>,
    files: Arc<Index>,
    recent: Vec<PathBuf>,
    reading: bool,
    usage: Usage,
    two_gpus: bool,
    pub chat: Option<Chat>,
    pub problem: Option<String>,
    calculated: Option<calc::Answer>,
}

#[derive(Debug, Clone)]
pub enum Message {
    Input(String),
    Submit,
    /// Enter where there is no text field to press it in.
    Enter,
    Press(usize),
    More(Option<usize>),
    Move(Way),
    Digit(usize),
    Escape,
    Scrolled(f32),
    Released,
    Layer(LayerEvent, window::Id),
    Windows(Vec<Window>),
    Apps(Arc<Apps>),
    Files(Arc<Index>, Vec<PathBuf>),
    TwoGpus(bool),
    Calculated(calc::Answer),
    Go(Do, Option<String>),
    Started(Result<(), String>),
    Acp(acp::Event),
    Answer(Choice),
    /// Allowed or refused with the keys.
    AnswerKey(Choice),
    Stop,
    NewChat,
    LeaveChat,
    Link(String),
    CopyText(String),
    Minute,
}

#[derive(Debug, Clone, Copy)]
pub enum Way {
    Down,
    Up,
    Left,
    Right,
}

impl Launcher {
    fn visible(&self) -> bool {
        self.surface.is_some()
    }

    fn refresh(&mut self) {
        let sources = Sources {
            apps: &self.apps,
            windows: &self.windows,
            files: &self.files,
            recent: &self.recent,
            usage: &self.usage,
            chat: self.chat.as_ref().map(|c| (c.question.as_str(), c.permission.is_some())),
            calculated: self.calculated.as_ref(),
        };
        self.items = match &self.mode {
            Mode::Search => search::search(&self.input, &sources),
            Mode::More(item) => search::more(item, self.two_gpus),
            Mode::Switch => search::windows(&sources),
            Mode::Chat => Vec::new(),
        };
        self.chosen = self.chosen.min(self.items.len().saturating_sub(1));
        self.load_icons();
    }

    /// Looks the pictures up once, not each time something is drawn.
    fn load_icons(&mut self) {
        let mut wanted: Vec<&str> = self.items.iter().filter_map(|i| match &i.icon {
            Icon::Full(name) => Some(name.as_str()),
            _ => None,
        }).collect();
        if let Mode::More(Item { icon: Icon::Full(name), .. }) = &self.mode {
            wanted.push(name);
        }
        for name in wanted {
            if self.icons.contains_key(name) {
                continue;
            }
            let handle = if name.contains('/') && std::path::Path::new(name).exists() {
                icon::from_path(name.into())
            } else {
                let instead = vec!["application-x-executable".into(), "text-x-generic".into()];
                icon::from_name(name).prefer_svg(true).size(64).fallback(Some(icon::IconFallback::Names(instead))).handle()
            };
            self.icons.insert(name.to_string(), handle);
        }
    }

    /// Another list from its beginning.
    fn show_list(&mut self, mode: Mode) -> app::Task<Message> {
        self.mode = mode;
        self.chosen = 0;
        self.scrolled = 0.0;
        self.refresh();
        scroll_to(0.0)
    }

    /// Back to the search, ready to type.
    fn search_again(&mut self) -> app::Task<Message> {
        let list = self.show_list(Mode::Search);
        Task::batch([list, text_input::focus(self.input_id.clone())])
    }

    fn open(&mut self) -> app::Task<Message> {
        let read = self.read_again();
        if self.visible() {
            return read;
        }
        self.problem = None;
        let id = window::Id::unique();
        self.surface = Some(id);
        let surface = cosmic::surface::surface_task(app_layer_shell(
            |_: &Self| LiveSettings::default(),
            move |_: &mut Self| SctkLayerSurfaceSettings {
                id,
                keyboard_interactivity: KeyboardInteractivity::Exclusive,
                anchor: Anchor::TOP,
                margin: IcedMargin { top: TOP, ..Default::default() },
                namespace: "launcher".into(),
                size: None,
                size_limits: Limits::NONE.min_width(1.0).min_height(1.0).max_width(view::WIDTH),
                exclusive_zone: 0,
                ..Default::default()
            },
            None,
        ));
        Task::batch([read, surface.chain(text_input::focus(self.input_id.clone()))])
    }

    fn open_search(&mut self, input: String) -> app::Task<Message> {
        if self.chat.as_ref().is_some_and(Chat::is_left) {
            self.chat = None;
        }
        // What the agent said or asked meanwhile comes first, but only once:
        // after that it is a line in the list.
        let news = input.is_empty() && self.chat.as_ref().is_some_and(|c| c.unseen);
        self.input = input;
        let list = self.show_list(if news { Mode::Chat } else { Mode::Search });
        if news && let Some(chat) = &mut self.chat {
            chat.unseen = false;
        }
        Task::batch([list, self.open(), self.calculate(), text_input::move_cursor_to_end(self.input_id.clone())])
    }

    /// Units, currencies and the like, which ai-calc knows.
    fn calculate(&self) -> app::Task<Message> {
        if cfg!(test) || !calc::is_for_ai_calc(&self.input) {
            return Task::none();
        }
        Task::future(calc::ask(self.input.clone())).and_then_done(Message::Calculated)
    }

    fn hide(&mut self) -> app::Task<Message> {
        self.hidden = Instant::now();
        self.input.clear();
        self.mode = Mode::Search;
        self.items.clear();
        // Programs may have been updated until next time, and their pictures with them.
        self.icons.clear();
        match self.surface.take() {
            Some(id) => destroy_layer_surface(id),
            None => Task::none(),
        }
    }

    /// Programs each time it opens (a few milliseconds), files when they are old.
    fn read_again(&mut self) -> app::Task<Message> {
        if cfg!(test) {
            return Task::none();
        }
        let apps = apart(|| Arc::new(Apps::load()), Message::Apps);
        if self.reading {
            return apps;
        }
        self.reading = true;
        let index = self.files.clone();
        let files = apart(
            move || {
                let index = if index.is_old() { Arc::new(Index::read(&files::home())) } else { index };
                (index, files::recent())
            },
            |(index, recent)| Message::Files(index, recent),
        );
        Task::batch([apps, files])
    }

    fn step(&mut self, way: Way) -> app::Task<Message> {
        let many = self.items.len();
        if many == 0 {
            return Task::none();
        }
        let tiles = self.items.iter().take_while(|i| i.section == Section::Often).count();
        let now = self.chosen;
        self.chosen = match (way, &self.mode) {
            (Way::Down | Way::Right, Mode::Switch) => (now + 1) % many,
            (Way::Up | Way::Left, Mode::Switch) => (now + many - 1) % many,
            // The tiles lie beside each other: down leaves them.
            (Way::Down, _) if now < tiles => tiles % many,
            (Way::Up, _) if now < tiles => many - 1,
            (Way::Up, _) if tiles > 0 && now == tiles => 0,
            (Way::Right, _) if now < tiles => (now + 1) % tiles,
            (Way::Left, _) if now < tiles => (now + tiles - 1) % tiles,
            (Way::Down, _) => (now + 1) % many,
            (Way::Up, _) => (now + many - 1) % many,
            (Way::Left | Way::Right, _) => now,
        };
        if matches!(self.mode, Mode::Switch) {
            return Task::none();
        }
        let (top, bottom) = view::place(&self.items, self.chosen);
        let to = if top < self.scrolled {
            top
        } else if bottom > self.scrolled + view::LIST {
            bottom - view::LIST
        } else {
            return Task::none();
        };
        self.scrolled = to;
        scroll_to(to)
    }

    /// Enter or a click: with a token, so that what is started may take the focus.
    fn go(&mut self, i: usize) -> app::Task<Message> {
        let Some(item) = self.items.get(i) else {
            return if matches!(self.mode, Mode::Switch) { self.hide() } else { Task::none() };
        };
        let act = item.act.clone();
        match &act {
            Do::Ask(question) => return self.ask(question.clone()),
            Do::Chat => {
                self.input.clear();
                return self.show_list(Mode::Chat);
            }
            Do::Window(id) => {
                // First away with the launcher: it holds the keyboard.
                let id = *id;
                return self.hide().chain(Task::perform(async move { windows::show(id) }, |()| {
                    cosmic::Action::App(Message::Started(Ok(())))
                }));
            }
            Do::CloseWindow(id) => {
                // It may ask whether to save, and that has to be seen.
                windows::close(*id);
                return self.hide();
            }
            Do::Copy(text) => {
                // First away with the launcher: libcosmic lets go of its
                // clipboard when the window goes. An offer of what is copied
                // that is under way just then is lost, and the next one
                // breaks the connection ("not a valid new object id").
                let text = text.clone();
                return self.hide().chain(Task::perform(
                    async move {
                        tokio::time::sleep(COPY_AFTER).await;
                        windows::copy(text);
                    },
                    |()| cosmic::Action::App(Message::Started(Ok(()))),
                ));
            }
            Do::Start { app, action: None, .. } => self.usage.add(&app.id),
            _ => {}
        }
        request_token(Some(<Self as cosmic::Application>::APP_ID.to_string()), self.surface)
            .map(move |token| cosmic::Action::App(Message::Go(act.clone(), token)))
    }

    fn ask(&mut self, question: String) -> app::Task<Message> {
        self.input.clear();
        match &mut self.chat {
            Some(chat) if chat.may_ask() => chat.ask(question),
            // It is still answering something else. That is left for this.
            _ => {
                if let Some(old) = &mut self.chat {
                    old.stop();
                }
                self.chat = Some(Chat::new(question));
            }
        }
        let list = self.show_list(Mode::Chat);
        Task::batch([list, text_input::focus(self.input_id.clone())])
    }

    fn on_order(&mut self, order: Order) -> app::Task<Message> {
        match order {
            // The panel's button takes the focus from the launcher just before.
            Order::Open if self.visible() => self.hide(),
            Order::Open if self.hidden.elapsed() < Duration::from_millis(150) => Task::none(),
            Order::Open => self.open_search(String::new()),
            Order::Input(text) => self.open_search(text),
            Order::Close => self.hide(),
            Order::AltTab | Order::ShiftAltTab => {
                let way = if order == Order::AltTab { Way::Down } else { Way::Up };
                if self.visible() && matches!(self.mode, Mode::Switch) {
                    return self.step(way);
                }
                let list = self.show_list(Mode::Switch);
                // The first is the window that is in use, if there is one.
                if way_back(way) || self.windows.first().is_some_and(|w| w.active) {
                    let _ = self.step(way);
                }
                Task::batch([list, self.open()])
            }
        }
    }

    fn tell(&mut self, news: News) {
        if self.visible() && matches!(self.mode, Mode::Chat) {
            return;
        }
        if let Some(chat) = &mut self.chat {
            chat.unseen = true;
        }
        let open = tr("Öppna startprogrammet (Super) för att läsa.", "Open the launcher (Super) to read it.");
        match news {
            News::Asks(title) => start::notify(
                tr("Agenten väntar på ditt godkännande", "The agent is waiting for your approval"),
                &format!("{title}\n{}", tr("Öppna startprogrammet (Super) för att svara.", "Open the launcher (Super) to answer.")),
            ),
            News::Answered => start::notify(tr("Agenten har svarat", "The agent has answered"), open),
            News::Failed => start::notify(tr("Agenten kunde inte svara", "The agent could not answer"), open),
        }
    }
}

fn way_back(way: Way) -> bool {
    matches!(way, Way::Up)
}

fn scroll_to(y: f32) -> app::Task<Message> {
    iced::widget::operation::scroll_to(view::list_id(), AbsoluteOffset { x: None, y: Some(y) })
}

/// Work in a thread of its own.
fn apart<T: Send + 'static>(work: impl FnOnce() -> T + Send + 'static, done: fn(T) -> Message) -> app::Task<Message> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    std::thread::spawn(move || tx.send(work()));
    Task::future(rx).and_then_done(done)
}

/// Nothing if the thread died.
trait Done<T> {
    fn and_then_done(self, done: fn(T) -> Message) -> app::Task<Message>;
}

impl<T: Send + 'static, E: Send + 'static> Done<T> for Task<Result<T, E>> {
    fn and_then_done(self, done: fn(T) -> Message) -> app::Task<Message> {
        self.then(move |r| match r {
            Ok(value) => cosmic::task::message(cosmic::Action::App(done(value))),
            Err(_) => Task::none(),
        })
    }
}

fn perform(work: impl Future<Output = Result<(), String>> + Send + 'static) -> app::Task<Message> {
    Task::perform(work, |r| cosmic::Action::App(Message::Started(r)))
}

impl cosmic::Application for Launcher {
    type Executor = cosmic::executor::Default;
    type Flags = Flags;
    type Message = Message;
    const APP_ID: &'static str = "lfs.ainative.Launcher";

    fn core(&self) -> &app::Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut app::Core {
        &mut self.core
    }

    fn init(mut core: app::Core, _: Flags) -> (Self, app::Task<Message>) {
        core.set_app_type(cosmic::core::AppType::System);
        core.set_keyboard_nav(false);
        let mut launcher = Self {
            core,
            surface: None,
            // Long enough ago for the first key press.
            hidden: Instant::now().checked_sub(Duration::from_secs(1)).unwrap_or_else(Instant::now),
            mode: Mode::Search,
            input: String::new(),
            input_id: widget::Id::unique(),
            items: Vec::new(),
            chosen: 0,
            scrolled: 0.0,
            icons: HashMap::new(),
            apps: Arc::default(),
            windows: Vec::new(),
            files: Arc::default(),
            recent: Vec::new(),
            reading: false,
            usage: Usage::load(),
            two_gpus: false,
            chat: None,
            problem: None,
            calculated: None,
        };
        let read = launcher.read_again();
        let gpus = Task::perform(start::gpus(), |g| cosmic::Action::App(Message::TwoGpus(g.len() > 1)));
        (launcher, if cfg!(test) { read } else { Task::batch([read, gpus]) })
    }

    fn dbus_activation(&mut self, msg: cosmic::dbus_activation::Message) -> app::Task<Message> {
        match msg.msg {
            Details::Activate => self.on_order(Order::Open),
            Details::ActivateAction { action, .. } => {
                let words: Vec<String> = match action.split_once(' ') {
                    Some((head, tail)) => vec![head.into(), tail.into()],
                    None => vec![action],
                };
                Order::read(&words).map_or_else(Task::none, |order| self.on_order(order))
            }
            Details::Open { .. } => Task::none(),
        }
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::Input(text) => {
                self.input = text;
                self.problem = None;
                if matches!(self.mode, Mode::Search) {
                    return Task::batch([self.show_list(Mode::Search), self.calculate()]);
                }
            }
            Message::Submit => match self.mode {
                Mode::Search => return self.go(self.chosen),
                Mode::Chat => {
                    let question = self.input.trim().to_string();
                    if !question.is_empty() && self.chat.as_ref().is_some_and(Chat::may_ask) {
                        return self.ask(question);
                    }
                }
                Mode::More(_) | Mode::Switch => {}
            },
            Message::Enter if matches!(self.mode, Mode::More(_) | Mode::Switch) => return self.go(self.chosen),
            Message::Press(i) => return self.go(i),
            Message::Digit(i) if !matches!(self.mode, Mode::Switch) && i < self.items.len() => return self.go(i),
            Message::More(at) => match self.mode {
                Mode::Search => {
                    let Some(item) = self.items.get(at.unwrap_or(self.chosen)).cloned() else { return Task::none() };
                    if !search::more(&item, self.two_gpus).is_empty() {
                        return self.show_list(Mode::More(item));
                    }
                }
                Mode::More(_) if at.is_none() => return self.search_again(),
                _ => {}
            },
            Message::Move(way) => {
                // Left and right belong to the text once there is some.
                if self.input.is_empty() || matches!(way, Way::Down | Way::Up) {
                    return self.step(way);
                }
            }
            Message::Escape => match self.mode {
                // The field lets go of the keyboard at Esc.
                Mode::More(_) => return self.search_again(),
                Mode::Search if !self.input.is_empty() => {
                    self.input.clear();
                    self.problem = None;
                    return self.search_again();
                }
                _ => return self.hide(),
            },
            Message::Scrolled(y) => self.scrolled = y,
            Message::Released => {
                if matches!(self.mode, Mode::Switch) && self.visible() {
                    return self.go(self.chosen);
                }
            }
            Message::Layer(LayerEvent::Unfocused, id) if self.surface == Some(id) => return self.hide(),
            Message::Layer(LayerEvent::Done, id) if self.surface == Some(id) => {
                self.surface = None;
                return self.hide();
            }
            Message::Windows(windows) => {
                self.windows = windows;
                if self.visible() && matches!(self.mode, Mode::Search | Mode::Switch) {
                    self.refresh();
                }
            }
            Message::Apps(apps) => {
                self.apps = apps;
                if self.visible() && !matches!(self.mode, Mode::More(_)) {
                    self.refresh();
                }
            }
            Message::Files(files, recent) => {
                self.reading = false;
                self.files = files;
                self.recent = recent;
                if self.visible() && matches!(self.mode, Mode::Search) {
                    self.refresh();
                }
            }
            Message::TwoGpus(two) => self.two_gpus = two,
            Message::Calculated(answer) => {
                // It comes first in the list, but what has been chosen meanwhile stays chosen.
                if answer.query == self.input && self.calculated.as_ref() != Some(&answer) {
                    self.calculated = Some(answer);
                    if self.visible() && matches!(self.mode, Mode::Search) {
                        if self.chosen > 0 {
                            self.chosen += 1;
                        }
                        self.refresh();
                    }
                }
            }
            Message::Go(act, token) => {
                let work = match act {
                    Do::Start { app, action, other_gpu } => {
                        perform(start::program(app.entry.clone(), self.apps.locales.clone(), action, other_gpu, token))
                    }
                    Do::Open(what) => perform(start::open(what, token)),
                    Do::AskInTerminal(question) => perform(start::ask_in_terminal(question, token)),
                    Do::InTerminal(run) => perform(start::in_terminal(run, token)),
                    Do::Power(what) => perform(start::power(what)),
                    Do::Window(_) | Do::CloseWindow(_) | Do::Copy(_) | Do::Ask(_) | Do::Chat => Task::none(),
                };
                return self.hide().chain(work);
            }
            Message::Started(Err(e)) => {
                eprintln!("ai-launcher: {e}");
                start::notify(tr("Det gick inte att öppna", "It could not be opened"), &e);
            }
            Message::Acp(event) => {
                if let Some(news) = self.chat.as_mut().and_then(|c| c.on_event(event)) {
                    self.tell(news);
                }
            }
            Message::Answer(choice) => {
                if let Some(chat) = &mut self.chat {
                    chat.answer(choice);
                }
            }
            // Only when the question is seen.
            Message::AnswerKey(choice) if matches!(self.mode, Mode::Chat) => return self.update(Message::Answer(choice)),
            Message::Stop => {
                if let Some(chat) = &mut self.chat {
                    chat.stop();
                }
            }
            Message::NewChat => {
                if let Some(chat) = &mut self.chat {
                    chat.stop();
                }
                self.chat = None;
                self.input.clear();
                let list = self.show_list(Mode::Search);
                return Task::batch([list, text_input::focus(self.input_id.clone())]);
            }
            Message::LeaveChat => {
                self.input.clear();
                let list = self.show_list(Mode::Search);
                return Task::batch([list, text_input::focus(self.input_id.clone())]);
            }
            // The agent's words may hold anything: only pages, never files or programs.
            Message::Link(url) if url.starts_with("https://") || url.starts_with("http://") => {
                return self.update(Message::Go(Do::Open(url), None));
            }
            Message::CopyText(text) => windows::copy(text),
            Message::Minute => {
                if !self.visible() && self.chat.as_ref().is_some_and(Chat::is_left) {
                    self.chat = None;
                }
            }
            Message::Enter | Message::Digit(_) | Message::Layer(..) | Message::Started(Ok(())) | Message::AnswerKey(_)
            | Message::Link(_) => {}
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Message> {
        widget::space::horizontal().into()
    }

    fn view_window(&self, id: window::Id) -> Element<'_, Message> {
        if self.surface != Some(id) {
            return widget::space::horizontal().width(1.0).height(1.0).into();
        }
        view::launcher(self)
    }

    fn style(&self) -> Option<iced::theme::Style> {
        // Only the panel itself is drawn, with its round corners.
        let theme = cosmic::theme::active();
        let ink = theme.cosmic().on_bg_color().into();
        Some(iced::theme::Style { background_color: iced::Color::TRANSPARENT, text_color: ink, icon_color: ink })
    }

    fn subscription(&self) -> Subscription<Message> {
        let mut all = vec![windows::subscription().map(Message::Windows), listen_raw(on_input)];
        if let Some(chat) = &self.chat {
            if chat.connected() {
                all.push(acp::subscription().map(Message::Acp));
            }
            all.push(iced::time::every(Duration::from_secs(60)).map(|_| Message::Minute));
        }
        Subscription::batch(all)
    }
}

fn free(m: Modifiers) -> bool {
    !m.alt() && !m.logo() && !m.control()
}

fn on_input(event: iced::Event, _: event::Status, _: window::Id) -> Option<Message> {
    use iced::event::{PlatformSpecific, wayland};
    match event {
        iced::Event::PlatformSpecific(PlatformSpecific::Wayland(wayland::Event::Layer(e, _, id))) => {
            Some(Message::Layer(e, id))
        }
        iced::Event::Keyboard(keyboard::Event::KeyReleased { key: Key::Named(Named::Alt | Named::Super | Named::Control), .. }) => {
            Some(Message::Released)
        }
        iced::Event::Keyboard(keyboard::Event::ModifiersChanged(m)) if free(m) => Some(Message::Released),
        iced::Event::Keyboard(keyboard::Event::KeyPressed { key, modifiers, .. }) => on_key(&key, modifiers),
        _ => None,
    }
}

fn on_key(key: &Key, m: Modifiers) -> Option<Message> {
    match key {
        Key::Named(Named::ArrowDown) => Some(Message::Move(Way::Down)),
        Key::Named(Named::ArrowUp) => Some(Message::Move(Way::Up)),
        Key::Named(Named::ArrowLeft) => Some(Message::Move(Way::Left)),
        Key::Named(Named::ArrowRight) => Some(Message::Move(Way::Right)),
        Key::Named(Named::Escape) => Some(Message::Escape),
        Key::Named(Named::Enter) => Some(Message::Enter),
        // With Alt or Super it is the window switcher's, which the compositor sends.
        Key::Named(Named::Tab) if free(m) => Some(Message::More(None)),
        Key::Character(c) if m.control() && !m.alt() => match c.as_str() {
            "n" | "j" => Some(Message::Move(Way::Down)),
            "p" | "k" => Some(Message::Move(Way::Up)),
            "y" => Some(Message::AnswerKey(Choice::Once)),
            "d" => Some(Message::AnswerKey(Choice::Deny)),
            d => d.parse().ok().filter(|d| (1..=9).contains(d)).map(|d: usize| Message::Digit(d - 1)),
        },
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn launcher() -> Launcher {
        cosmic::Application::init(app::Core::default(), Flags(Order::Open)).0
    }

    fn window(id: u64, active: bool) -> Window {
        Window { id, app_id: format!("app{id}"), title: format!("Fönster {id}"), active }
    }

    fn update(l: &mut Launcher, m: Message) {
        let _ = cosmic::Application::update(l, m);
    }

    #[test]
    fn orders() {
        let read = |t: &str| Order::read(&t.split(' ').filter(|w| !w.is_empty()).map(str::to_string).collect::<Vec<_>>());
        for t in ["alt-tab", "shift-alt-tab", "close", "input ai varför"] {
            assert_eq!(read(t).unwrap().to_string(), t);
        }
        assert_eq!(read(""), Some(Order::Open));
        assert_eq!(read("--help"), None);
    }

    #[test]
    fn alt_tab_begins_with_the_window_before() {
        let mut l = launcher();
        update(&mut l, Message::Windows(vec![window(1, true), window(2, false), window(3, false)]));
        let _ = l.on_order(Order::AltTab);
        assert_eq!(l.chosen, 1);
        let _ = l.on_order(Order::AltTab);
        assert_eq!(l.chosen, 2);
        let _ = l.on_order(Order::AltTab);
        assert_eq!(l.chosen, 0);
        // Alt is let go: the window is shown and the launcher is gone.
        update(&mut l, Message::Released);
        assert!(!l.visible());
        let _ = l.on_order(Order::ShiftAltTab);
        assert_eq!(l.chosen, 2);
        update(&mut l, Message::Escape);
        // No window is in use: the first is the one to go to.
        update(&mut l, Message::Windows(vec![window(1, false), window(2, false)]));
        let _ = l.on_order(Order::AltTab);
        assert_eq!(l.chosen, 0);
    }

    #[test]
    fn letting_go_of_a_key_does_not_start_anything_in_a_search() {
        let mut l = launcher();
        update(&mut l, Message::Windows(vec![window(1, true), window(2, false)]));
        let _ = l.on_order(Order::Open);
        update(&mut l, Message::Released);
        assert!(l.visible());
    }

    #[test]
    fn escape_goes_back_one_step() {
        let mut l = launcher();
        update(&mut l, Message::Windows(vec![window(1, false)]));
        let _ = l.on_order(Order::Input("fönster".into()));
        assert!(matches!(l.items[0].act, Do::Window(1)));
        update(&mut l, Message::More(None));
        assert!(matches!(l.mode, Mode::More(_)));
        update(&mut l, Message::Escape);
        assert!(matches!(l.mode, Mode::Search) && l.input == "fönster");
        update(&mut l, Message::Escape);
        assert!(l.visible() && l.input.is_empty());
        update(&mut l, Message::Escape);
        assert!(!l.visible());
    }

    #[test]
    fn the_conversation_stays_when_the_launcher_closes() {
        let mut l = launcher();
        let _ = l.on_order(Order::Input("ai varför låter fläkten".into()));
        update(&mut l, Message::Submit);
        assert!(matches!(l.mode, Mode::Chat) && l.input.is_empty());
        // Enter in an empty field asks nothing and allows nothing.
        update(&mut l, Message::Submit);
        update(&mut l, Message::Enter);
        assert_eq!(l.chat.as_ref().unwrap().entries.len(), 1);
        update(&mut l, Message::Escape);
        assert!(!l.visible() && l.chat.is_some());
        let sources_have_it = |l: &Launcher| l.items.iter().any(|i| matches!(i.act, Do::Chat));
        l.hidden -= Duration::from_secs(1);
        let _ = l.on_order(Order::Open);
        assert!(sources_have_it(&l));
        // What it says while closed is shown at once next time.
        update(&mut l, Message::Escape);
        l.chat.as_mut().unwrap().unseen = true;
        l.hidden -= Duration::from_secs(1);
        let _ = l.on_order(Order::Open);
        assert!(matches!(l.mode, Mode::Chat));
    }

    #[test]
    fn keys_for_approval_need_the_question_on_the_screen() {
        let mut l = launcher();
        let _ = l.on_order(Order::Input("ai x".into()));
        update(&mut l, Message::Submit);
        l.chat.as_mut().unwrap().permission = Some(acp::PermissionRequest {
            request_id: serde_json::json!(1), title: "x".into(), arguments: String::new(),
            allow_once: Some("a".into()), allow_always: None, reject_once: Some("r".into()),
        });
        l.mode = Mode::Search;
        update(&mut l, Message::AnswerKey(Choice::Once));
        assert!(l.chat.as_ref().unwrap().permission.is_some());
        l.mode = Mode::Chat;
        update(&mut l, Message::AnswerKey(Choice::Once));
        assert!(l.chat.as_ref().unwrap().permission.is_none());
    }

    #[test]
    fn only_web_links_are_opened() {
        let mut l = launcher();
        let _ = l.on_order(Order::Open);
        update(&mut l, Message::Link("file:///usr/bin/x".into()));
        assert!(l.visible());
    }

    #[test]
    fn units_come_first_when_they_are_calculated() {
        let answer = |query: &str| calc::Answer { query: query.into(), text: "50 km".into(), plain: "50".into(), about: String::new() };
        let mut l = launcher();
        let _ = l.on_order(Order::Input("5 mil i km".into()));
        let before = l.items.len();
        // The answer to something typed before is not for this.
        update(&mut l, Message::Calculated(answer("5 mil i k")));
        assert_eq!(l.items.len(), before);
        update(&mut l, Message::Move(Way::Down));
        let chosen = l.items[l.chosen].title.clone();
        update(&mut l, Message::Calculated(answer("5 mil i km")));
        assert_eq!(l.items[0].title, "50 km");
        assert!(matches!(&l.items[0].act, Do::Copy(a) if a == "50"));
        assert_eq!(l.items[l.chosen].title, chosen);
        update(&mut l, Message::Input("5 mil i kma".into()));
        assert!(!l.items.iter().any(|i| i.title == "50 km"));
    }
}
