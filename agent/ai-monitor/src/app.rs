//! The window's state and what happens in it. The pages are in pages.rs.

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};

use cosmic::{
    ApplicationExt, Element, Task, app,
    iced::{Subscription, widget::scrollable},
    widget::{self, icon, nav_bar, segmented_button},
};

use crate::{
    gpu_mode::{self, Failure, Mode},
    graph::{self, History},
    health::{self, DiskHealth, Report},
    procs::{self, Group, Kind, Menu},
    sample::{Sampler, Snapshot},
    services::{self, Action, Service, State},
    words::{memory, percent, sv, tr},
};

pub const APP_ID: &str = "lfs.ainative.Monitor";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Page {
    Overview,
    Health,
    Programs,
    Services,
    Cpu,
    Memory,
    Gpu,
    Disk,
    Network,
    Heat,
}

impl Page {
    pub const ALL: [Page; 10] = [
        Page::Overview, Page::Health, Page::Programs, Page::Services, Page::Cpu,
        Page::Memory, Page::Gpu, Page::Disk, Page::Network, Page::Heat,
    ];

    /// On the command line.
    pub fn word(self) -> &'static str {
        match self {
            Page::Overview => "overview",
            Page::Health => "health",
            Page::Programs => "programs",
            Page::Services => "services",
            Page::Cpu => "cpu",
            Page::Memory => "memory",
            Page::Gpu => "gpu",
            Page::Disk => "disk",
            Page::Network => "network",
            Page::Heat => "heat",
        }
    }

    pub fn title(self) -> &'static str {
        match self {
            Page::Overview => tr("Översikt", "Overview"),
            Page::Health => tr("Hälsa", "Health"),
            Page::Programs => tr("Program", "Programs"),
            Page::Services => tr("Tjänster", "Services"),
            Page::Cpu => tr("Processor", "Processor"),
            Page::Memory => tr("Minne", "Memory"),
            Page::Gpu => tr("Grafik", "Graphics"),
            Page::Disk => tr("Disk", "Disk"),
            Page::Network => tr("Nätverk", "Network"),
            Page::Heat => tr("Värme och batteri", "Heat and battery"),
        }
    }

    /// The icons come with the program: the icon theme has none for a
    /// processor, memory or a graphics card.
    pub fn icon(self) -> icon::Icon {
        let svg: &'static [u8] = match self {
            Page::Overview => include_bytes!("../data/icons/overview.svg"),
            Page::Health => include_bytes!("../data/icons/health.svg"),
            Page::Programs => include_bytes!("../data/icons/programs.svg"),
            Page::Services => include_bytes!("../data/icons/services.svg"),
            Page::Cpu => include_bytes!("../data/icons/cpu.svg"),
            Page::Memory => include_bytes!("../data/icons/memory.svg"),
            Page::Gpu => include_bytes!("../data/icons/gpu.svg"),
            Page::Disk => include_bytes!("../data/icons/disk.svg"),
            Page::Network => include_bytes!("../data/icons/network.svg"),
            Page::Heat => include_bytes!("../data/icons/heat.svg"),
        };
        let mut handle = icon::from_svg_bytes(svg);
        handle.symbolic = true;
        icon::icon(handle).size(16)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Column {
    Name,
    Number,
    Cpu,
    Memory,
    Disk,
}

/// A line in the list of programs or processes.
#[derive(Debug, Clone)]
pub struct Row {
    /// Stays the same while the program or process lives.
    pub key: String,
    pub icon: Option<String>,
    pub title: String,
    pub note: String,
    /// The pid, or how many processes the program has.
    pub number: u32,
    pub cpu: f32,
    pub mem: u64,
    pub disk: Option<f64>,
}

/// What is waiting for a yes.
#[derive(Debug, Clone)]
pub enum Question {
    End { title: String, members: Vec<(u32, u64)>, force: bool, session: bool },
    Service { name: String, user: bool, action: Action },
    Graphics(Mode),
    Restart,
}

/// Everything read at one point in time.
#[derive(Debug, Clone)]
pub struct Reading {
    snap: Snapshot,
    groups: Vec<Group>,
    report: Option<Report>,
    disk_health: Vec<DiskHealth>,
}

#[derive(Debug, Clone)]
pub enum Message {
    Tick,
    Read(Box<Reading>),
    Go(Page),
    Search(String),
    View(segmented_button::Entity),
    Sort(Column),
    Pick(String),
    Scrolled(f32, f32),
    End(bool),
    Yes,
    No,
    Ended(Result<(), String>),
    Ask(String),
    Scope(segmented_button::Entity),
    ShowOff(bool),
    Services(bool, Result<Vec<Service>, String>),
    PickService(String),
    ShowService(String, bool),
    Act(Action),
    Acted(Result<(), String>),
    OpenLog,
    Log(String, Result<String, String>),
    CloseLog,
    CheckHealth,
    CloseNotice,
    Graphics(Option<gpu_mode::Status>),
    PickGraphics(Mode),
    Chosen(Result<(), Failure>),
    Restart,
}

#[derive(Default)]
pub struct Histories {
    pub cpu: History,
    pub mem: History,
    pub swap: History,
    pub read: History,
    pub write: History,
    pub rx: History,
    pub tx: History,
    pub gpus: HashMap<String, History>,
}

impl Histories {
    fn add(&mut self, s: &Snapshot) {
        let sum = |v: f64| s.rates.then_some(v as f32);
        graph::push(&mut self.cpu, s.rates.then_some(s.cpu.total));
        graph::push(&mut self.mem, Some(s.mem.used_percent()));
        graph::push(&mut self.swap, Some(s.mem.swap_percent()));
        graph::push(&mut self.read, sum(s.disks.iter().map(|d| d.read).sum()));
        graph::push(&mut self.write, sum(s.disks.iter().map(|d| d.write).sum()));
        // A VPN's or container's traffic also passes a real card.
        graph::push(&mut self.rx, sum(real(s).map(|n| n.rx).sum()));
        graph::push(&mut self.tx, sum(real(s).map(|n| n.tx).sum()));
        for g in &s.gpus {
            graph::push(self.gpus.entry(g.slot.clone()).or_default(), g.usage);
        }
    }
}

/// The network cards, without the virtual ones.
pub fn real(s: &Snapshot) -> impl Iterator<Item = &crate::sample::Net> {
    s.nets.iter().filter(|n| n.kind != crate::sample::NetKind::Virtual)
}

pub struct Monitor {
    core: app::Core,
    nav: nav_bar::Model,
    pub page: Page,
    sampler: Arc<Mutex<Sampler>>,
    menu: Arc<Menu>,
    /// A reading is on its way.
    reading: bool,
    ticks: u32,
    pub snap: Option<Snapshot>,
    pub groups: Vec<Group>,
    pub report: Option<Report>,
    pub disk_health: Vec<DiskHealth>,
    pub hist: Histories,

    /// Programs or processes.
    pub view: segmented_button::SingleSelectModel,
    pub search: String,
    pub sort: (Column, bool),
    pub rows: Vec<Row>,
    pub picked: Option<String>,
    /// Where the list is scrolled to, and its visible height.
    pub scroll: (f32, f32),

    /// The system's services or the user's own.
    pub scope: segmented_button::SingleSelectModel,
    pub show_off: bool,
    pub services: Option<Result<Vec<Service>, String>>,
    pub service: Option<String>,
    /// systemctl is working, or waiting for the password.
    pub acting: bool,
    pub log: Option<(String, Option<Result<String, String>>)>,

    /// The graphics mode, where there is one to choose.
    pub graphics: Option<gpu_mode::Status>,

    /// The window's width.
    window: f32,
    pub question: Option<Question>,
    pub notice: Option<String>,
}

fn choice(first: &'static str, second: &'static str) -> segmented_button::SingleSelectModel {
    segmented_button::Model::builder()
        .insert(|b| b.text(first).data(false).activate())
        .insert(|b| b.text(second).data(true))
        .build()
}

fn chosen(model: &segmented_button::SingleSelectModel) -> bool {
    model.active_data::<bool>().copied().unwrap_or(false)
}

impl Monitor {
    /// The width of the page, without the menu beside it.
    pub fn width(&self) -> f32 {
        let menu = if self.core.nav_bar_active() && !self.core.is_condensed() { 288.0 } else { 0.0 };
        self.window - menu
    }

    pub fn single(&self) -> bool {
        chosen(&self.view)
    }

    pub fn user_scope(&self) -> bool {
        chosen(&self.scope)
    }

    fn read(&mut self) -> app::Task<Message> {
        if self.reading {
            return Task::none();
        }
        self.reading = true;
        let (sampler, menu) = (self.sampler.clone(), self.menu.clone());
        let gpu = self.page == Page::Gpu;
        let work = async move {
            tokio::task::spawn_blocking(move || {
                let snap = sampler.lock().unwrap_or_else(|e| e.into_inner()).sample(gpu);
                let groups = procs::groups(&snap.procs, &menu);
                Reading { snap, groups, report: health::load(), disk_health: health::disks() }
            })
            .await
        };
        Task::perform(work, |r| match r {
            Ok(r) => cosmic::Action::App(Message::Read(Box::new(r))),
            Err(_) => cosmic::Action::App(Message::Tick),
        })
    }

    fn load_services(&self) -> app::Task<Message> {
        let user = self.user_scope();
        Task::perform(services::list(user), move |r| cosmic::Action::App(Message::Services(user, r)))
    }

    fn go(&mut self, page: Page) -> app::Task<Message> {
        self.page = page;
        let id = self.nav.iter().find(|id| self.nav.data::<Page>(*id) == Some(&page));
        if let Some(id) = id {
            self.nav.activate(id);
        }
        // Every page starts at the top.
        self.scroll.0 = 0.0;
        let top = scrollable::scroll_to(
            widget::Id::new(crate::pages::PAGE),
            scrollable::AbsoluteOffset { x: Some(0.0), y: Some(0.0) },
        );
        self.log = None;
        self.notice = None;
        let load = match page {
            Page::Services => self.load_services(),
            // The NVIDIA card is only measured on its page: do it now.
            Page::Gpu => Task::batch([self.read(), load_graphics()]),
            _ => Task::none(),
        };
        Task::batch([top, load])
    }

    /// The list of programs or processes as it is searched and sorted.
    pub fn list(&mut self) {
        let Some(snap) = &self.snap else { return };
        let wanted = self.search.trim().to_lowercase();
        let hit = |words: [&str; 3]| wanted.is_empty() || words.iter().any(|w| w.to_lowercase().contains(&wanted));
        let mut rows: Vec<Row> = if self.single() {
            snap.procs
                .iter()
                // The kernel's own threads: only the busy ones, or on search.
                .filter(|p| !p.kernel || p.cpu >= 0.5 || !wanted.is_empty())
                .filter(|p| hit([&p.name, &p.user, &p.pid.to_string()]))
                .map(|p| Row {
                    key: format!("{}:{}", p.pid, p.start),
                    icon: None,
                    title: p.name.clone(),
                    note: p.user.clone(),
                    number: p.pid,
                    cpu: p.cpu,
                    mem: p.mem,
                    disk: p.disk,
                })
                .collect()
        } else {
            self.groups
                .iter()
                .filter(|g| hit([&g.title, &g.key, g.kind.label()]))
                .map(|g| Row {
                    key: g.key.clone(),
                    icon: g.icon.clone(),
                    title: g.title.clone(),
                    note: g.kind.label().to_string(),
                    number: g.members.len() as u32,
                    cpu: g.cpu,
                    mem: g.mem,
                    disk: g.disk,
                })
                .collect()
        };
        let (column, down) = self.sort;
        rows.sort_by(|a, b| {
            let order = match column {
                Column::Name => a.title.to_lowercase().cmp(&b.title.to_lowercase()),
                Column::Number => a.number.cmp(&b.number),
                Column::Cpu => a.cpu.total_cmp(&b.cpu),
                Column::Memory => a.mem.cmp(&b.mem),
                Column::Disk => a.disk.unwrap_or(-1.0).total_cmp(&b.disk.unwrap_or(-1.0)),
            };
            let order = if down { order.reverse() } else { order };
            // The same order every time for equal values, so that the idle
            // ones do not jump about.
            order.then_with(|| b.mem.cmp(&a.mem)).then_with(|| a.key.cmp(&b.key))
        });
        self.rows = rows;
    }

    /// The picked line's name, its processes, and whether the user may end them.
    pub fn target(&self) -> Option<(String, Vec<(u32, u64)>, bool)> {
        let key = self.picked.as_deref()?;
        let me = rustix::process::geteuid().as_raw();
        if self.single() {
            let p = self.process()?;
            Some((p.name.clone(), vec![(p.pid, p.start)], p.uid == me && !p.kernel))
        } else {
            let g = self.groups.iter().find(|g| g.key == key)?;
            Some((g.title.clone(), g.members.clone(), g.uid == Some(me)))
        }
    }

    pub fn process(&self) -> Option<&procs::Proc> {
        let (pid, start) = self.picked.as_deref()?.split_once(':')?;
        let (pid, start) = (pid.parse::<u32>().ok()?, start.parse::<u64>().ok()?);
        self.snap.as_ref()?.procs.iter().find(|p| p.pid == pid && p.start == start)
    }

    /// Would ending these take the login session with it?
    fn takes_session(&self, members: &[(u32, u64)]) -> bool {
        self.snap.iter().flat_map(|s| &s.procs).any(|p| {
            members.contains(&(p.pid, p.start)) && procs::ends_session(&p.name)
        })
    }

    /// The question to the agent about the picked program.
    pub fn about(&self) -> Option<String> {
        let row = self.rows.iter().find(|r| Some(&r.key) == self.picked.as_ref())?;
        // Never the command line: it can hold passwords.
        Some(if sv() {
            format!("Vad är {}, och är det normalt att det använder {} av processorn och {} minne?",
                    row.title, percent(row.cpu), memory(row.mem))
        } else {
            format!("What is {}, and is it normal that it uses {} of the processor and {} of memory?",
                    row.title, percent(row.cpu), memory(row.mem))
        })
    }

    pub fn picked_service(&self) -> Option<&Service> {
        let name = self.service.as_ref()?;
        self.services.as_ref()?.as_ref().ok()?.iter().find(|s| s.name == *name)
    }

    /// The health page's place in the menu says how much there is to see.
    fn count_findings(&mut self) {
        let n = self.report.as_ref().map_or(0, |r| r.urgent().count());
        let text = match n {
            0 => Page::Health.title().to_string(),
            n => format!("{} ({n})", Page::Health.title()),
        };
        let id = self.nav.iter().find(|id| self.nav.data::<Page>(*id) == Some(&Page::Health));
        if let Some(id) = id {
            self.nav.text_set(id, text);
        }
    }
}

fn load_graphics() -> app::Task<Message> {
    Task::perform(gpu_mode::read(), |s| cosmic::Action::App(Message::Graphics(s)))
}

pub fn about_service(s: &Service, user: bool) -> String {
    let whose = if user { tr("användartjänsten", "the user service") } else { tr("tjänsten", "the service") };
    match (s.state == State::Failed, sv()) {
        (true, true) => format!("Varför har {whose} {} misslyckats, och hur lagar jag den?", s.name),
        (true, false) => format!("Why has {whose} {} failed, and how do I fix it?", s.name),
        (false, true) => format!("Vad gör {whose} {}, och är allt som det ska med den?", s.name),
        (false, false) => format!("What does {whose} {} do, and is everything all right with it?", s.name),
    }
}

impl cosmic::Application for Monitor {
    type Executor = cosmic::SingleThreadExecutor;
    type Flags = Page;
    type Message = Message;
    const APP_ID: &'static str = APP_ID;

    fn core(&self) -> &app::Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut app::Core {
        &mut self.core
    }

    fn init(core: app::Core, page: Page) -> (Self, app::Task<Message>) {
        let mut nav = nav_bar::Model::default();
        for p in Page::ALL {
            nav.insert().text(p.title()).icon(p.icon()).data(p);
        }
        let mut app = Self {
            core,
            nav,
            page,
            sampler: Arc::new(Mutex::new(Sampler::from_env())),
            menu: Arc::new(Menu::load(sv())),
            reading: false,
            ticks: 0,
            snap: None,
            groups: Vec::new(),
            report: None,
            disk_health: Vec::new(),
            hist: Histories::default(),
            view: choice(tr("Program", "Programs"), tr("Processer", "Processes")),
            search: String::new(),
            sort: (Column::Cpu, true),
            rows: Vec::new(),
            picked: None,
            scroll: (0.0, 1200.0),
            scope: choice(tr("Systemets", "System"), tr("Dina egna", "Your own")),
            show_off: false,
            services: None,
            service: None,
            acting: false,
            log: None,
            graphics: None,
            window: crate::SIZE.0,
            question: None,
            notice: None,
        };
        let title = match app.core.main_window_id() {
            Some(id) => app.set_window_title(tr("Systempanel", "System Panel").into(), id),
            None => Task::none(),
        };
        let go = app.go(page);
        let read = app.read();
        (app, Task::batch([title, go, read]))
    }

    fn nav_model(&self) -> Option<&nav_bar::Model> {
        Some(&self.nav)
    }

    fn on_nav_select(&mut self, id: nav_bar::Id) -> app::Task<Message> {
        match self.nav.data::<Page>(id).copied() {
            Some(page) => self.go(page),
            None => Task::none(),
        }
    }

    fn on_window_resize(&mut self, _id: cosmic::iced::window::Id, width: f32, _height: f32) {
        self.window = width;
    }

    fn on_escape(&mut self) -> app::Task<Message> {
        if self.question.is_some() {
            self.question = None;
        } else if self.log.is_some() {
            self.log = None;
            self.core.window.show_context = false;
        } else {
            self.picked = None;
            self.service = None;
        }
        Task::none()
    }

    fn on_search(&mut self) -> app::Task<Message> {
        let go = if self.page == Page::Programs { Task::none() } else { self.go(Page::Programs) };
        Task::batch([go, widget::text_input::focus(widget::Id::new(crate::pages::SEARCH))])
    }

    fn subscription(&self) -> Subscription<Message> {
        cosmic::iced::time::every(Duration::from_secs(graph::EVERY)).map(|_| Message::Tick)
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::Tick => {
                self.ticks = self.ticks.wrapping_add(1);
                // A service's state changes seldom, and systemctl is a program to start.
                let services = self.page == Page::Services && self.ticks % 3 == 0 && !self.acting;
                let list = if services { self.load_services() } else { Task::none() };
                return Task::batch([self.read(), list]);
            }
            Message::Read(r) => {
                self.reading = false;
                self.hist.add(&r.snap);
                self.snap = Some(r.snap);
                self.groups = r.groups;
                self.report = r.report;
                self.disk_health = r.disk_health;
                self.count_findings();
                self.list();
                #[cfg(feature = "demo")]
                if self.ticks == 2 {
                    return demo(self);
                }
            }
            Message::Go(page) => return self.go(page),
            Message::Search(s) => {
                self.search = s;
                self.list();
            }
            Message::View(id) => {
                self.view.activate(id);
                self.picked = None;
                self.list();
            }
            Message::Sort(column) => {
                // Numbers from the top, names from A; again turns it round.
                self.sort = match self.sort {
                    (c, down) if c == column => (c, !down),
                    _ => (column, !matches!(column, Column::Name | Column::Number)),
                };
                self.list();
            }
            Message::Pick(key) => {
                self.picked = (self.picked.as_ref() != Some(&key)).then_some(key);
            }
            Message::Scrolled(at, height) => self.scroll = (at, height),
            Message::End(force) => {
                if let Some((title, members, true)) = self.target() {
                    let session = self.takes_session(&members);
                    self.question = Some(Question::End { title, members, force, session });
                }
            }
            Message::No => self.question = None,
            Message::Yes => match self.question.take() {
                Some(Question::End { members, force, .. }) => {
                    let done = procs::end(&members, force);
                    return self.update(Message::Ended(done));
                }
                Some(Question::Service { name, user, action }) => {
                    self.acting = true;
                    return Task::perform(services::act(name, user, action), |r| {
                        cosmic::Action::App(Message::Acted(r))
                    });
                }
                Some(Question::Graphics(mode)) => {
                    self.acting = true;
                    return Task::perform(gpu_mode::choose(mode), |r| cosmic::Action::App(Message::Chosen(r)));
                }
                Some(Question::Restart) => {
                    self.acting = true;
                    return Task::perform(services::restart_computer(), |r| cosmic::Action::App(Message::Acted(r)));
                }
                None => {}
            },
            Message::Ended(r) => {
                self.notice = r.err().map(|e| format!("{} {e}", tr("Kunde inte avsluta", "Could not end")));
            }
            Message::Ask(question) => self.notice = health::ask(&question).err(),
            Message::Scope(id) => {
                self.scope.activate(id);
                self.services = None;
                self.service = None;
                self.scroll.0 = 0.0;
                return self.load_services();
            }
            Message::ShowOff(on) => self.show_off = on,
            // An answer for the scope that was shown before is thrown away.
            Message::Services(user, r) if user == self.user_scope() => self.services = Some(r),
            Message::Services(..) => {}
            Message::PickService(name) => {
                self.service = (self.service.as_ref() != Some(&name)).then_some(name);
            }
            Message::ShowService(name, user) => {
                self.scope.activate_position(u16::from(user));
                self.services = None;
                self.service = Some(name);
                return self.go(Page::Services);
            }
            Message::Act(action) => {
                if let Some(name) = self.picked_service().map(|s| s.name.clone()) {
                    self.question = Some(Question::Service { name, user: self.user_scope(), action });
                    if action == Action::Start {
                        // Nothing is lost by starting: no question.
                        return self.update(Message::Yes);
                    }
                }
            }
            Message::Acted(r) => {
                self.acting = false;
                self.notice = r.err();
                return Task::batch([self.load_services(), self.read()]);
            }
            Message::OpenLog => {
                if let Some(name) = self.service.clone() {
                    self.log = Some((name.clone(), None));
                    self.core.window.show_context = true;
                    return Task::perform(services::log(name.clone(), self.user_scope()), move |r| {
                        cosmic::Action::App(Message::Log(name.clone(), r))
                    });
                }
            }
            Message::Log(name, r) => {
                if let Some((shown, text)) = &mut self.log
                    && *shown == name
                {
                    *text = Some(r);
                }
            }
            Message::CloseLog => {
                self.log = None;
                self.core.window.show_context = false;
            }
            Message::CheckHealth => {
                self.acting = true;
                let check = services::act("ai-health.service".into(), false, Action::Start);
                return Task::perform(check, |r| cosmic::Action::App(Message::Acted(r)));
            }
            Message::CloseNotice => self.notice = None,
            Message::Graphics(s) => self.graphics = s,
            Message::PickGraphics(mode) => {
                if self.graphics.as_ref().is_some_and(|g| g.chosen != mode) && !self.acting {
                    self.question = Some(Question::Graphics(mode));
                }
            }
            Message::Chosen(r) => {
                self.acting = false;
                self.notice = match r {
                    Err(Failure::Because(e)) => Some(format!("{} {e}", tr("Grafikläget byttes inte.", "The graphics mode was not changed."))),
                    _ => None,
                };
                return load_graphics();
            }
            Message::Restart => self.question = Some(Question::Restart),
        }
        Task::none()
    }

    fn dialog(&self) -> Option<Element<'_, Message>> {
        self.question.as_ref().map(crate::pages::question)
    }

    fn context_drawer(&self) -> Option<app::context_drawer::ContextDrawer<'_, Message>> {
        let (name, text) = self.log.as_ref()?;
        Some(
            app::context_drawer::context_drawer(crate::pages::log(text.as_ref()), Message::CloseLog)
                .title(name.as_str()),
        )
    }

    fn view(&self) -> Element<'_, Message> {
        crate::pages::view(self)
    }
}

/// The service behind a group of processes, if it is one: (name, the user's own).
pub fn service_of(group: &Group) -> Option<(String, bool)> {
    let (scope, name) = group.key.split_once(':')?;
    (group.kind == Kind::Service).then(|| (name.to_string(), scope == "user"))
}

/// Only for screenshots in a test compositor: AI_MONITOR_DEMO picks a line
/// or opens a dialog, which needs a pointer. Never in the package.
#[cfg(feature = "demo")]
fn demo(app: &mut Monitor) -> app::Task<Message> {
    use cosmic::Application;
    match std::env::var("AI_MONITOR_DEMO").unwrap_or_default().as_str() {
        "pick" => {
            app.picked = app.rows.first().map(|r| r.key.clone());
        }
        "processes" => {
            app.view.activate_position(1);
            app.list();
            app.picked = app.rows.first().map(|r| r.key.clone());
        }
        "end" => {
            let me = rustix::process::geteuid().as_raw();
            app.picked = app.groups.iter().find(|g| g.uid == Some(me)).map(|g| g.key.clone());
            return app.update(Message::End(false));
        }
        "service" => app.service = app.services.as_ref().and_then(|s| Some(s.as_ref().ok()?.first()?.name.clone())),
        "log" => {
            app.service = app.services.as_ref().and_then(|s| Some(s.as_ref().ok()?.first()?.name.clone()));
            return app.update(Message::OpenLog);
        }
        _ => {}
    }
    Task::none()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::procs::{Proc, Unit};
    use cosmic::Application;

    fn app() -> Monitor {
        let (mut app, _) = Monitor::init(app::Core::default(), Page::Programs);
        let me = rustix::process::geteuid().as_raw();
        let p = |pid, name: &str, uid, cpu, mem, kernel| Proc {
            pid, start: 7, name: name.into(), user: format!("u{uid}"), uid, cpu, mem, kernel,
            unit: if name.starts_with("fire") { Unit::App("firefox".into()) } else { Unit::None },
            ..Default::default()
        };
        let snap = Snapshot {
            procs: vec![
                p(10, "firefox", me, 3.0, 500, false), p(11, "fire-tab", me, 4.0, 300, false),
                p(12, "cosmic-comp", me, 5.0, 100, false), p(13, "other", me + 1, 0.0, 900, false),
                p(2, "kswapd0", 0, 0.0, 0, true),
            ],
            ..Default::default()
        };
        let groups = procs::groups(&snap.procs, &Menu::default());
        let _ = app.update(Message::Read(Box::new(Reading { snap, groups, report: None, disk_health: vec![] })));
        app
    }

    fn titles(app: &Monitor) -> Vec<&str> {
        app.rows.iter().map(|r| r.title.as_str()).collect()
    }

    #[test]
    fn sorting_and_searching() {
        let mut a = app();
        assert_eq!(titles(&a), ["firefox", "cosmic-comp", "other"]);
        let _ = a.update(Message::Sort(Column::Memory));
        assert_eq!(titles(&a), ["other", "firefox", "cosmic-comp"]);
        let _ = a.update(Message::Sort(Column::Name));
        assert_eq!(titles(&a), ["cosmic-comp", "firefox", "other"]);
        let _ = a.update(Message::Sort(Column::Name));
        assert_eq!(titles(&a), ["other", "firefox", "cosmic-comp"]);
        let _ = a.update(Message::Search(" FIRE".into()));
        assert_eq!(titles(&a), ["firefox"]);
    }

    #[test]
    fn processes_one_by_one() {
        let mut a = app();
        let id = a.view.iter().nth(1).unwrap();
        let _ = a.update(Message::View(id));
        // The idle kernel thread only shows on search.
        assert_eq!(a.rows.len(), 4);
        let _ = a.update(Message::Search("kswap".into()));
        assert_eq!(titles(&a), ["kswapd0"]);
        let _ = a.update(Message::Pick("2:7".into()));
        assert!(!a.target().unwrap().2);
        let _ = a.update(Message::Search("12".into()));
        assert_eq!(titles(&a), ["cosmic-comp"]);
    }

    #[test]
    fn asks_before_ending_and_warns_about_the_session() {
        let mut a = app();
        let me = rustix::process::geteuid().as_raw();
        let _ = a.update(Message::Pick("app:firefox".into()));
        let _ = a.update(Message::End(false));
        match a.question.take() {
            Some(Question::End { members, session, .. }) => {
                assert_eq!(members, [(10, 7), (11, 7)]);
                assert!(!session);
            }
            q => panic!("{q:?}"),
        }
        let _ = a.update(Message::Pick(format!("session:{me}:cosmic-comp")));
        let _ = a.update(Message::End(true));
        assert!(matches!(a.question.take(), Some(Question::End { session: true, force: true, .. })));
        // Another user's: no question, as it cannot be done.
        let _ = a.update(Message::Pick(format!("session:{}:other", me + 1)));
        let _ = a.update(Message::End(false));
        assert!(a.question.is_none());
    }

    #[test]
    fn a_graphics_mode_is_asked_about_first() {
        let mut a = app();
        // Not installed: nothing to choose.
        let _ = a.update(Message::PickGraphics(Mode::Amd));
        assert!(a.question.is_none());
        let status = |chosen| gpu_mode::Status {
            chosen, running: Mode::Hybrid, problem: None, refused: vec![], off: None,
        };
        let _ = a.update(Message::Graphics(Some(status(Mode::Hybrid))));
        let _ = a.update(Message::PickGraphics(Mode::Hybrid));
        assert!(a.question.is_none());
        let _ = a.update(Message::PickGraphics(Mode::Amd));
        assert!(matches!(a.question, Some(Question::Graphics(Mode::Amd))));
        let _ = a.update(Message::Yes);
        assert!(a.acting && a.question.is_none());
        // A closed password dialog is no error.
        let _ = a.update(Message::Chosen(Err(Failure::Dismissed)));
        assert!(!a.acting && a.notice.is_none());
        let _ = a.update(Message::Chosen(Err(Failure::Because("x".into()))));
        assert!(a.notice.is_some());
        let _ = a.update(Message::Graphics(Some(status(Mode::Amd))));
        assert!(a.graphics.as_ref().unwrap().restart());
        // The restart is asked about as well.
        let _ = a.update(Message::Restart);
        assert!(matches!(a.question, Some(Question::Restart)) && !a.acting);
    }

    #[test]
    fn starting_needs_no_question_and_stopping_does() {
        let mut a = app();
        let s = Service { name: "cups.service".into(), description: String::new(), state: State::Active, sub: String::new() };
        let _ = a.update(Message::Services(false, Ok(vec![s])));
        let _ = a.update(Message::PickService("cups.service".into()));
        let _ = a.update(Message::Act(Action::Stop));
        assert!(a.question.is_some() && !a.acting);
        let _ = a.update(Message::No);
        let _ = a.update(Message::Act(Action::Start));
        assert!(a.question.is_none() && a.acting);
        // A late answer for the other scope does not replace the list.
        let _ = a.update(Message::Services(true, Ok(vec![])));
        assert!(a.picked_service().is_some());
    }
}
