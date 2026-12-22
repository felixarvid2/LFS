//! The window's state and what happens in it. The pages are in pages.rs.

use std::{
    collections::HashMap,
    path::PathBuf,
    sync::Arc,
    time::Duration,
};

use cosmic::{
    ApplicationExt, Element, Task, app, dbus_activation,
    iced::{Event, Subscription, event, widget::scrollable, window},
    widget::{self, icon, nav_bar, segmented_button, toaster::{Toast, ToastId, Toasts}},
};
use futures::{StreamExt, channel::{mpsc, oneshot}};
use libflatpak::{gio::Cancellable, prelude::CancellableExt};

use crate::{
    ask,
    catalog::{Addon, App, Catalog},
    flathub::{self, List, Lists},
    flatpak::{self, Details, Installed, Job, Opened, Progress, State, Stopped, Update},
    pictures::Pictures,
    shelves::{Shelf, has},
    words::{sv, tr},
};

pub const APP_ID: &str = "lfs.ainative.Store";
/// Where the COSMIC desktop's own applets come from.
pub const APPLETS: &str = "cosmic";
const APPLETS_FILE: &[u8] = include_bytes!("../data/cosmic.flatpakrepo");
const HOUR: Duration = Duration::from_secs(3600);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Order {
    #[default]
    Popular,
    New,
    Name,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Page {
    Explore,
    Shelf(Shelf),
    /// All of one of Flathub's lists.
    List(List),
    /// A program's id, and the source when it is not the usual one.
    Program(String, Option<String>),
    Installed,
    Updates,
    Search(String),
    /// The programs that open a kind of file.
    Opens(String),
}

impl Page {
    pub fn title(&self) -> String {
        match self {
            Page::Explore => tr("Utforska", "Explore").into(),
            Page::Shelf(s) => s.title().into(),
            Page::List(List::Trending) => tr("På väg upp", "On the way up").into(),
            Page::List(List::Popular) => tr("Mest installerade", "Most installed").into(),
            Page::List(List::New) => tr("Nytt", "New").into(),
            Page::List(List::Updated) => tr("Nyligen uppdaterade", "Recently updated").into(),
            Page::Installed => tr("Installerade", "Installed").into(),
            Page::Updates => tr("Uppdateringar", "Updates").into(),
            Page::Search(q) => q.clone(),
            Page::Opens(m) => m.clone(),
            Page::Program(id, _) => id.clone(),
        }
    }
}

/// What the store was started with, from the command line or another program.
#[derive(Debug, Clone, Default)]
pub struct Flags(pub Option<String>);

impl app::CosmicFlags for Flags {
    type SubCommand = String;
    type Args = Vec<String>;

    fn action(&self) -> Option<&String> {
        self.0.as_ref()
    }
}

/// What an address, a file or a word on the command line stands for.
#[derive(Debug, Clone, PartialEq)]
pub enum Target {
    Page(Page),
    File(PathBuf),
}

pub fn target(word: &str) -> Option<Target> {
    let page = |p| Some(Target::Page(p));
    match word {
        "explore" => return page(Page::Explore),
        "installed" => return page(Page::Installed),
        "updates" => return page(Page::Updates),
        _ => {}
    }
    if let Some(s) = Shelf::ALL.into_iter().find(|s| s.word() == word) {
        return page(Page::Shelf(s));
    }
    if let Some(rest) = word.strip_prefix("appstream:") {
        let id = rest.trim_start_matches('/');
        // Some links have the old name of the desktop file.
        let id = id.strip_suffix(".desktop").unwrap_or(id);
        return flatpak::is_id(id).then(|| Target::Page(Page::Program(id.into(), None)));
    }
    // cosmic-files asks for a program that opens a kind of file.
    if let Some(rest) = word.strip_prefix("mime:") {
        let mime = rest.trim_start_matches('/').to_lowercase();
        return mime.contains('/').then_some(Target::Page(Page::Opens(mime)));
    }
    if let Some(q) = word.strip_prefix("search:") {
        return page(Page::Search(q.into()));
    }
    let path = match word.strip_prefix("file://") {
        Some(p) => unescape(p)?,
        None => word.to_string(),
    };
    if path.ends_with(".flatpakref") || path.ends_with(".flatpakrepo") {
        return Some(Target::File(path.into()));
    }
    flatpak::is_id(word).then(|| Target::Page(Page::Program(word.into(), None)))
}

/// "%20" in an address.
fn unescape(s: &str) -> Option<String> {
    let mut out = Vec::new();
    let mut bytes = s.bytes();
    while let Some(b) = bytes.next() {
        if b == b'%' {
            let hex = [bytes.next()?, bytes.next()?];
            out.push(u8::from_str_radix(std::str::from_utf8(&hex).ok()?, 16).ok()?);
        } else {
            out.push(b);
        }
    }
    String::from_utf8(out).ok()
}

/// What is waiting for a yes.
#[derive(Debug, Clone, PartialEq)]
pub enum Question {
    Remove { title: String, installed: Installed, has_data: bool, data: bool },
    Open(Opened),
    AddApplets,
    RemoveRepo { name: String, title: String, user: bool },
    /// Close the window while something is being installed.
    Close,
}

/// A change on its way, or waiting for its turn.
#[derive(Debug, Clone)]
pub struct Work {
    pub number: u64,
    pub job: Job,
    /// The program it is about.
    pub id: String,
    pub title: String,
    pub progress: Option<Progress>,
    pub cancel: Cancellable,
    pub cancelled: bool,
}

/// Everything read from the disk about programs and sources.
#[derive(Debug, Clone)]
pub struct Loaded {
    state: Result<State, String>,
    catalog: Option<Arc<Catalog>>,
    /// Only the installed ones were read.
    part: bool,
}

#[derive(Debug, Clone)]
pub enum Message {
    Loaded(Box<Loaded>),
    Refreshed(Result<bool, String>),
    Lists(Result<Arc<Lists>, String>),
    Updates(Result<Vec<Update>, String>),
    Unused(Result<(usize, u64), String>),
    Details(String, Result<Details, String>),
    Picture,
    Scale(f32),
    Hour,

    Go(Page),
    Back,
    Search(String),
    Scrolled(f32),
    Order(Order),
    Part(Option<usize>),
    Hero(usize),
    More,
    MoreNews,
    Shots(f32),
    Shot(Option<usize>),
    Sources(bool),

    Install(String, String),
    InstallAddon(Box<Addon>, String),
    AskRemove(String),
    RemoveData(bool),
    RemoveAddon(String, String),
    Launch(String),
    Ended(Result<(), String>),
    Update(Vec<String>),
    CheckUpdates,
    Nvidia(String),
    Clean,
    Cancel(u64),
    Progress(u64, Progress),
    Done(u64, Result<(), Stopped>),

    Ask(String),
    Browse(String),
    AskApplets,
    AskRemoveRepo(String, String, bool),
    Opened(Result<Opened, String>),
    Yes,
    No,
    CloseToast(ToastId),
    CloseWindow,
    Nothing,
}

pub struct Store {
    core: app::Core,
    nav: nav_bar::Model,
    pub page: Page,
    /// Where we have been, and how far down.
    back: Vec<(Page, f32)>,
    pub search: String,

    pub catalog: Option<Arc<Catalog>>,
    pub state: State,
    pub lists: Arc<Lists>,
    /// What is on the disk has been read.
    pub loaded: bool,
    /// The catalogues are being fetched.
    pub refreshing: bool,
    pub problem: Option<String>,
    pub updates: Option<Result<Vec<Update>, String>>,
    pub checking: bool,
    pub unused: (usize, u64),
    /// What the sources say, by the program's ref.
    pub details: HashMap<String, Option<Result<Details, String>>>,
    pub pictures: Pictures,

    /// The programs on a page with a grid, in order.
    pub ids: Vec<String>,
    /// The rows on the first page.
    pub rows: [(List, Vec<String>); 4],
    pub picks: Vec<String>,
    pub hero: usize,
    pub order: Order,
    pub part: Option<usize>,
    pub more: bool,
    pub more_news: bool,
    pub shot: Option<usize>,

    pub work: Vec<Work>,
    number: u64,
    pub question: Option<Question>,
    pub toasts: Toasts<Message>,
    sources: bool,
    closing: bool,

    pub scroll: f32,
    /// Every other step of scrolling: see `style`.
    odd: bool,
    pub window: (f32, f32),
    pub scale: f32,
}

/// Something that may take long, on a thread of its own.
fn apart<T: Send + 'static>(
    f: impl FnOnce() -> T + Send + 'static,
    then: impl FnOnce(T) -> Message + Send + 'static,
) -> app::Task<Message> {
    let (tx, rx) = oneshot::channel();
    // The tests are about what the store decides: they fetch and start nothing.
    if cfg!(test) {
        return Task::none();
    }
    std::thread::spawn(move || {
        let _ = tx.send(f());
    });
    Task::perform(rx, move |r| cosmic::Action::App(r.map_or(Message::Nothing, then)))
}

/// The session's language, as the catalogue writes it.
fn languages() -> Vec<&'static str> {
    if sv() { vec!["sv", "sv_SE"] } else { vec![] }
}

fn load() -> Loaded {
    let state = flatpak::state();
    let origins = state.as_ref().map(State::origins).unwrap_or_default();
    let catalog = (!origins.is_empty()).then(|| Arc::new(Catalog::load(&origins, &languages())));
    Loaded { state, catalog, part: false }
}

impl Store {
    /// The width of the page, without the menu beside it.
    pub fn width(&self) -> f32 {
        let menu = if self.core.nav_bar_active() && !self.core.is_condensed() { 288.0 } else { 0.0 };
        self.window.0 - menu
    }

    fn nav_id(&self, page: &Page) -> Option<nav_bar::Id> {
        self.nav.iter().find(|id| self.nav.data::<Page>(*id) == Some(page))
    }

    fn scroll_to(&self, y: f32) -> app::Task<Message> {
        scrollable::scroll_to(
            widget::Id::new(crate::pages::PAGE),
            scrollable::AbsoluteOffset { x: None, y: Some(y) },
        )
    }

    fn go(&mut self, page: Page) -> app::Task<Message> {
        if page == self.page {
            self.scroll = 0.0;
            return self.scroll_to(0.0);
        }
        let old = std::mem::replace(&mut self.page, page);
        // Every letter of a search is not a place to come back to.
        if !(matches!(old, Page::Search(_)) && matches!(self.page, Page::Search(_))) {
            self.back.push((old, self.scroll));
        }
        self.show(0.0)
    }

    /// To where we were, or to the first page when another program opened this one.
    pub fn can_go_back(&self) -> bool {
        !self.back.is_empty() || matches!(self.page, Page::Program(..) | Page::List(_) | Page::Search(_) | Page::Opens(_))
    }

    /// The page has changed: collect what is on it.
    fn show(&mut self, scroll: f32) -> app::Task<Message> {
        match self.nav_id(&self.page.clone()) {
            Some(id) => self.nav.activate(id),
            // A program or a search belongs nowhere in the menu. (The model's
            // own `deactivate` does nothing in this libcosmic.)
            None => {
                let active = self.nav.active();
                segmented_button::Selectable::deactivate(&mut self.nav, active);
            }
        }
        if !matches!(self.page, Page::Search(_)) {
            self.search.clear();
        }
        self.order = if self.page == Page::Shelf(Shelf::Applets) { Order::Name } else { Order::default() };
        self.part = None;
        self.more = false;
        self.more_news = false;
        self.shot = None;
        self.scroll = scroll;
        self.collect();
        let load = match self.page {
            Page::Program(..) => self.ask_details(),
            Page::Installed => apart(flatpak::unused, Message::Unused),
            Page::Updates if self.updates.is_none() => self.check(),
            _ => Task::none(),
        };
        Task::batch([self.scroll_to(scroll), load])
    }

    /// The programs on this page, in the chosen order.
    fn collect(&mut self) {
        self.ids.clear();
        let Some(c) = self.catalog.clone() else { return };
        let lists = self.lists.clone();
        self.ids = match &self.page {
            Page::Search(q) => c.search(q, |id| lists.installs(id)),
            Page::Opens(mime) => {
                let mut ids = c.opens(mime);
                ids.sort_by_key(|id| std::cmp::Reverse(lists.installs(id)));
                ids
            }
            Page::List(l) => self.known(&c, *l, usize::MAX),
            Page::Shelf(s) => {
                let part = self.part.and_then(|p| s.parts().get(p)).map(|p| p.1);
                let mut apps: Vec<&App> =
                    c.unique().filter(|a| s.holds(a) && part.is_none_or(|p| has(a, p))).collect();
                let by_name = |a: &&App| a.name.to_lowercase();
                match self.order {
                    Order::Name => apps.sort_by_cached_key(by_name),
                    Order::Popular => {
                        apps.sort_by_cached_key(|a| (std::cmp::Reverse(lists.installs(&a.id)), by_name(a)));
                    }
                    Order::New => apps.sort_by_cached_key(|a| {
                        let added = lists.numbers.get(&a.id).map(|n| n.added);
                        (std::cmp::Reverse(added.or(a.updated()).unwrap_or(0)), by_name(a))
                    }),
                }
                apps.into_iter().map(|a| a.id.clone()).collect()
            }
            _ => Vec::new(),
        };
    }

    /// Those on a list that the catalogue has, and that are not applets.
    fn known(&self, c: &Catalog, list: List, count: usize) -> Vec<String> {
        let mut ids = self.lists.top(list);
        ids.retain(|id| c.get(id).is_some_and(|a| !a.applet));
        ids.truncate(count);
        ids
    }

    /// The first page: the week's picks and the lists.
    fn arrange(&mut self) {
        let Some(c) = self.catalog.clone() else { return };
        self.picks = self.lists.picks.iter().filter(|id| c.get(id).is_some()).take(6).cloned().collect();
        for i in 0..self.rows.len() {
            self.rows[i].1 = self.known(&c, self.rows[i].0, 9);
        }
        self.hero = 0;
        self.collect();
    }

    pub fn app(&self, id: &str, remote: Option<&str>) -> Option<&App> {
        let c = self.catalog.as_ref()?;
        match remote {
            Some(r) => c.from(id, r).or_else(|| c.get(id)),
            None => c.get(id),
        }
    }

    fn ask_details(&mut self) -> app::Task<Message> {
        let Page::Program(id, remote) = &self.page else { return Task::none() };
        let Some(a) = self.app(id, remote.as_deref()) else { return Task::none() };
        let (remote, full_ref) = (a.remote.clone(), a.full_ref.clone());
        if matches!(self.details.get(&full_ref), Some(None | Some(Ok(_)))) {
            return Task::none();
        }
        self.details.insert(full_ref.clone(), None);
        let key = full_ref.clone();
        apart(move || flatpak::details(&remote, &full_ref), |r| Message::Details(key, r))
    }

    fn check(&mut self) -> app::Task<Message> {
        if self.checking {
            return Task::none();
        }
        self.checking = true;
        apart(flatpak::updates, Message::Updates)
    }

    fn refresh(&mut self, all: bool) -> app::Task<Message> {
        if self.refreshing {
            return Task::none();
        }
        self.refreshing = true;
        let lists = if flathub::fresh() && !all {
            Task::none()
        } else {
            apart(|| flathub::update().map(Arc::new), Message::Lists)
        };
        Task::batch([lists, apart(move || flatpak::refresh(all), Message::Refreshed)])
    }

    /// The menu says how many updates there are.
    fn count_updates(&mut self) {
        let n = match &self.updates {
            Some(Ok(all)) => all.len(),
            _ => 0,
        };
        let title = Page::Updates.title();
        if let Some(id) = self.nav_id(&Page::Updates) {
            self.nav.text_set(id, if n > 0 { format!("{title} ({n})") } else { title });
        }
    }

    // --- changes ------------------------------------------------------------------

    pub fn working(&self, id: &str) -> Option<&Work> {
        self.work.iter().find(|w| w.id == id)
    }

    /// One at a time: Flatpak would otherwise fetch the same runtime twice.
    fn start(&mut self, job: Job, id: &str, title: String) -> app::Task<Message> {
        if self.work.iter().any(|w| w.job == job) {
            return Task::none();
        }
        self.number += 1;
        self.work.push(Work {
            number: self.number,
            job,
            id: id.to_string(),
            title,
            progress: None,
            cancel: Cancellable::new(),
            cancelled: false,
        });
        if self.work.len() == 1 { self.run_first() } else { Task::none() }
    }

    fn run_first(&mut self) -> app::Task<Message> {
        let Some(w) = self.work.first_mut() else { return Task::none() };
        w.progress = Some(Progress { part: 0.0, line: tr("Förbereder", "Preparing").into() });
        let (number, job, cancel) = (w.number, w.job.clone(), w.cancel.clone());
        let (tx, rx) = mpsc::unbounded();
        std::thread::spawn(move || {
            let progress = tx.clone();
            let r = flatpak::run(&job, &cancel, move |p| {
                let _ = progress.unbounded_send(Message::Progress(number, p));
            });
            let _ = tx.unbounded_send(Message::Done(number, r));
        });
        Task::stream(rx.map(cosmic::Action::App))
    }

    fn done(&mut self, number: u64, r: Result<(), Stopped>) -> app::Task<Message> {
        let Some(i) = self.work.iter().position(|w| w.number == number) else { return Task::none() };
        let w = self.work.remove(i);
        if self.closing && self.work.is_empty() {
            return cosmic::iced::exit();
        }
        let toast = match &r {
            Ok(()) => Some(match &w.job {
                Job::Install { full_ref, .. } if full_ref.starts_with("app/") => {
                    let id = w.id.clone();
                    let toast = Toast::new(said(&w.title, "är installerat", "is installed"));
                    // An applet is put on the panel in the settings, not started.
                    if self.app(&id, None).is_some_and(|a| a.applet) {
                        toast
                    } else {
                        toast.action(tr("Öppna", "Open").into(), move |_| Message::Launch(id.clone()))
                    }
                }
                Job::Install { .. } | Job::InstallFile(_) => Toast::new(said(&w.title, "är installerat", "is installed")),
                Job::Remove { .. } => Toast::new(said(&w.title, "är avinstallerat", "is uninstalled")),
                Job::Update(refs) if refs.len() == 1 => Toast::new(said(&w.title, "är uppdaterat", "is updated")),
                Job::Update(_) => Toast::new(tr("Allt är uppdaterat", "Everything is updated")),
                Job::Clean => Toast::new(tr("Oanvända delar är borttagna", "Unused parts are removed")),
                Job::AddRepo { .. } => Toast::new(said(&w.title, "är tillagd som källa", "is added as a source")),
                Job::RemoveRepo { .. } => Toast::new(said(&w.title, "är borttagen", "is removed")),
            }),
            Err(Stopped::Cancelled) => None,
            Err(Stopped::Failed(e)) => Some(Toast::new(format!("{}: {e}", w.title)).duration(Duration::from_secs(20))),
        };
        let toast = toast.map_or_else(Task::none, |t| self.toasts.push(t).map(cosmic::Action::App));
        // The catalogue is only read again when the sources have changed.
        let sources = matches!(w.job, Job::AddRepo { .. } | Job::RemoveRepo { .. } | Job::InstallFile(_));
        let reload = if sources {
            apart(load, |l| Message::Loaded(Box::new(l)))
        } else {
            apart(flatpak::state, |s| Message::Loaded(Box::new(Loaded { state: s, catalog: None, part: true })))
        };
        // What was found before the change is no longer right.
        let check = if matches!(w.job, Job::Update(_) | Job::Remove { .. }) && self.updates.is_some() {
            self.checking = false;
            self.check()
        } else {
            Task::none()
        };
        let unused = if self.page == Page::Installed { apart(flatpak::unused, Message::Unused) } else { Task::none() };
        Task::batch([toast, reload, check, unused, self.run_first()])
    }

    fn open(&mut self, target: Target) -> app::Task<Message> {
        match target {
            Target::Page(p) => {
                if let Page::Search(q) = &p {
                    self.search = q.clone();
                }
                self.go(p)
            }
            Target::File(path) => apart(move || flatpak::read_file(&path), Message::Opened),
        }
    }

    fn complain(&mut self, r: Result<(), String>) -> app::Task<Message> {
        match r {
            Ok(()) => Task::none(),
            Err(e) => self.toasts.push(Toast::new(e)).map(cosmic::Action::App),
        }
    }

    fn yes(&mut self) -> app::Task<Message> {
        match self.question.take() {
            Some(Question::Remove { title, installed, data, .. }) => {
                let data = data.then(|| installed.id.clone());
                let id = installed.id.clone();
                self.start(Job::Remove { full_ref: installed.full_ref, user: installed.user, data }, &id, title)
            }
            Some(Question::Open(Opened::Program { id, title, data, .. })) => {
                self.start(Job::InstallFile(data), &id, title)
            }
            Some(Question::Open(Opened::Repo { name, title, data, .. })) => {
                self.start(Job::AddRepo { name, file: data }, "", title)
            }
            Some(Question::AddApplets) => self.start(
                Job::AddRepo { name: APPLETS.into(), file: APPLETS_FILE.to_vec() },
                "",
                tr("COSMIC:s källa", "COSMIC's source").into(),
            ),
            Some(Question::RemoveRepo { name, title, user }) => {
                self.start(Job::RemoveRepo { name, user }, "", title)
            }
            Some(Question::Close) => {
                self.closing = true;
                // Those that wait are never begun.
                self.work.truncate(1);
                match self.work.first_mut() {
                    Some(w) => {
                        w.cancelled = true;
                        w.cancel.cancel();
                        Task::none()
                    }
                    None => cosmic::iced::exit(),
                }
            }
            None => Task::none(),
        }
    }

    /// The applets have a source of their own, which may be missing.
    pub fn lacks_applets(&self) -> bool {
        self.catalog.as_ref().is_some_and(|c| !c.unique().any(|a| a.applet))
    }
}

fn said(name: &str, sv_text: &'static str, en_text: &'static str) -> String {
    format!("{name} {}", tr(sv_text, en_text))
}

pub fn symbol(svg: &'static [u8], size: u16) -> icon::Icon {
    let mut handle = icon::from_svg_bytes(svg);
    handle.symbolic = true;
    icon::icon(handle).size(size)
}

impl cosmic::Application for Store {
    type Executor = cosmic::SingleThreadExecutor;
    type Flags = Flags;
    type Message = Message;
    const APP_ID: &'static str = APP_ID;

    fn core(&self) -> &app::Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut app::Core {
        &mut self.core
    }

    fn init(mut core: app::Core, flags: Flags) -> (Self, app::Task<Message>) {
        core.window.context_is_overlay = true;
        let mut nav = nav_bar::Model::default();
        nav.insert()
            .text(Page::Explore.title())
            .icon(symbol(include_bytes!("../data/icons/explore.svg"), 16))
            .data(Page::Explore);
        for (i, s) in Shelf::ALL.into_iter().enumerate() {
            let item = nav.insert().text(s.title()).icon(symbol(s.icon(), 16)).data(Page::Shelf(s));
            if i == 0 {
                item.divider_above(true);
            }
        }
        nav.insert()
            .text(Page::Installed.title())
            .icon(symbol(include_bytes!("../data/icons/installed.svg"), 16))
            .data(Page::Installed)
            .divider_above(true);
        nav.insert()
            .text(Page::Updates.title())
            .icon(symbol(include_bytes!("../data/icons/updates.svg"), 16))
            .data(Page::Updates);
        let pictures = Pictures::start();
        let (tx, news) = mpsc::unbounded();
        pictures.tell(tx);
        let mut app = Self {
            core,
            nav,
            page: Page::Explore,
            back: Vec::new(),
            search: String::new(),
            catalog: None,
            state: State::default(),
            lists: Arc::new(flathub::saved()),
            loaded: false,
            refreshing: false,
            problem: None,
            updates: None,
            checking: false,
            unused: (0, 0),
            details: HashMap::new(),
            pictures,
            ids: Vec::new(),
            rows: [List::Trending, List::Popular, List::New, List::Updated].map(|l| (l, Vec::new())),
            picks: Vec::new(),
            hero: 0,
            order: Order::default(),
            part: None,
            more: false,
            more_news: false,
            shot: None,
            work: Vec::new(),
            number: 0,
            question: None,
            toasts: Toasts::new(Message::CloseToast),
            sources: false,
            closing: false,
            scroll: 0.0,
            odd: false,
            window: crate::SIZE,
            scale: 1.0,
        };
        let id = app.core.main_window_id();
        let title = match id {
            Some(id) => app.set_window_title(tr("Programbutiken", "App Store").into(), id),
            None => Task::none(),
        };
        let scale = match id {
            Some(id) => window::scale_factor(id).map(|s| cosmic::Action::App(Message::Scale(s))),
            None => Task::none(),
        };
        // Many that come at once are drawn once.
        let news = Task::stream(news.ready_chunks(64).map(|_| cosmic::Action::App(Message::Picture)));
        let show = app.show(0.0);
        let open = match flags.0.as_deref().and_then(target) {
            Some(t) => app.open(t),
            None => Task::none(),
        };
        app.back.clear();
        let load = apart(load, |l| Message::Loaded(Box::new(l)));
        (app, Task::batch([title, scale, news, show, open, load]))
    }

    fn nav_model(&self) -> Option<&nav_bar::Model> {
        Some(&self.nav)
    }

    fn on_nav_select(&mut self, id: nav_bar::Id) -> app::Task<Message> {
        match self.nav.data::<Page>(id).cloned() {
            Some(page) => {
                // The menu begins again: nothing to go back to.
                let go = self.go(page);
                self.back.clear();
                go
            }
            None => Task::none(),
        }
    }

    fn on_window_resize(&mut self, _id: window::Id, width: f32, height: f32) {
        self.window = (width, height);
    }

    fn on_escape(&mut self) -> app::Task<Message> {
        if self.question.is_some() {
            self.question = None;
        } else if self.shot.is_some() {
            self.shot = None;
        } else if self.sources {
            self.sources = false;
            self.core.window.show_context = false;
        } else {
            return self.update(Message::Back);
        }
        Task::none()
    }

    fn on_search(&mut self) -> app::Task<Message> {
        widget::text_input::focus(widget::Id::new(crate::pages::SEARCH))
    }

    /// The window's own cross.
    fn on_app_exit(&mut self) -> Option<Message> {
        Some(Message::CloseWindow)
    }

    fn dbus_activation(&mut self, msg: dbus_activation::Message) -> app::Task<Message> {
        let focus = self.core.main_window_id().map_or_else(Task::none, window::gain_focus);
        let open = match msg.msg {
            dbus_activation::Details::ActivateAction { action, .. } => target(&action),
            dbus_activation::Details::Open { url } => url.first().and_then(|u| target(u.as_str())),
            dbus_activation::Details::Activate => None,
        };
        let open = open.map_or_else(Task::none, |t| self.open(t));
        Task::batch([focus, open])
    }

    /// The usual style, but every other step of scrolling the background is
    /// another colour that looks the same. The library then draws the window
    /// once. Otherwise it draws every small piece that has moved by itself,
    /// each with a mask as large as the window: a second a step in 2560×1600.
    fn style(&self) -> Option<cosmic::iced::theme::Style> {
        if !self.odd {
            return None;
        }
        let t = cosmic::theme::active();
        let mut style = cosmic::style::iced::application::style(&t);
        if !self.core.window.is_maximized || t.cosmic().frosted_maximized_apps {
            style.background_color = cosmic::iced::Color::TRANSPARENT;
        }
        // Never past 1: that is no colour, and the library would stop there.
        let b = &mut style.background_color.b;
        *b += if *b > 0.5 { -0.0001 } else { 0.0001 };
        Some(style)
    }

    fn subscription(&self) -> Subscription<Message> {
        Subscription::batch([
            event::listen_with(|e, _, _| match e {
                Event::Window(window::Event::Rescaled(s)) => Some(Message::Scale(s)),
                Event::Window(window::Event::CloseRequested) => Some(Message::CloseWindow),
                _ => None,
            }),
            cosmic::iced::time::every(HOUR).map(|_| Message::Hour),
        ])
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::Loaded(l) => {
                match l.state {
                    Ok(s) => self.state = s,
                    Err(e) => self.problem = Some(e),
                }
                if l.part {
                    return Task::none();
                }
                let first = !std::mem::replace(&mut self.loaded, true);
                self.catalog = l.catalog;
                self.arrange();
                let scroll = self.scroll_to(self.scroll);
                let details = self.ask_details();
                if first {
                    // The page is there at once, and what is newer comes after.
                    let (refresh, check) = (self.refresh(false), self.check());
                    return Task::batch([scroll, details, refresh, check]);
                }
                return Task::batch([scroll, details]);
            }
            Message::Refreshed(r) => {
                self.refreshing = false;
                self.problem = None;
                match r {
                    Ok(true) => return apart(load, |l| Message::Loaded(Box::new(l))),
                    Ok(false) => {}
                    Err(e) => self.problem = Some(e),
                }
            }
            Message::Lists(Ok(l)) => {
                self.lists = l;
                self.arrange();
            }
            // Not worth a word: the ones from last time are shown.
            Message::Lists(Err(e)) => eprintln!("ai-store: Flathub: {e}"),
            Message::Updates(r) => {
                self.checking = false;
                self.updates = Some(r);
                self.count_updates();
            }
            Message::Unused(r) => self.unused = r.unwrap_or_default(),
            Message::Details(full_ref, r) => {
                self.details.insert(full_ref, Some(r));
            }
            Message::Picture | Message::Nothing => {}
            Message::Scale(s) => self.scale = s,
            Message::Hour => return Task::batch([self.refresh(false), self.check()]),

            Message::Go(page) => return self.go(page),
            Message::Back => {
                let first = self.can_go_back().then_some((Page::Explore, 0.0));
                if let Some((page, scroll)) = self.back.pop().or(first) {
                    self.page = page;
                    if let Page::Search(q) = &self.page {
                        self.search = q.clone();
                    }
                    return self.show(scroll);
                }
            }
            Message::Search(s) => {
                self.search = s.clone();
                if !s.trim().is_empty() {
                    return self.go(Page::Search(s));
                }
                if matches!(self.page, Page::Search(_)) {
                    return self.update(Message::Back);
                }
            }
            Message::Scrolled(y) => {
                self.scroll = y;
                self.odd = !self.odd;
            }
            Message::Order(o) => {
                self.order = o;
                self.collect();
                self.scroll = 0.0;
                return self.scroll_to(0.0);
            }
            Message::Part(p) => {
                self.part = p;
                self.collect();
                self.scroll = 0.0;
                return self.scroll_to(0.0);
            }
            Message::Hero(i) => self.hero = i,
            Message::More => self.more = !self.more,
            Message::MoreNews => self.more_news = !self.more_news,
            Message::Shots(by) => {
                return scrollable::scroll_by(
                    widget::Id::new(crate::pages::SHOTS),
                    scrollable::AbsoluteOffset { x: by, y: 0.0 },
                );
            }
            Message::Shot(i) => self.shot = i,
            Message::Sources(on) => {
                self.sources = on;
                self.core.window.show_context = on;
            }

            Message::Install(id, remote) => {
                let Some(a) = self.app(&id, Some(&remote)) else { return Task::none() };
                let job = Job::Install { remote: a.remote.clone(), full_ref: a.full_ref.clone() };
                let title = a.name.clone();
                return self.start(job, &id, title);
            }
            Message::InstallAddon(a, id) => {
                return self.start(Job::Install { remote: a.remote, full_ref: a.full_ref }, &id, a.name);
            }
            Message::RemoveAddon(full_ref, title) => {
                if let Some(i) = self.state.has(&full_ref) {
                    let job = Job::Remove { full_ref, user: i.user, data: None };
                    return self.start(job, "", title);
                }
            }
            Message::AskRemove(id) => {
                if let Some(i) = self.state.program(&id).cloned() {
                    let title = self.app(&id, None).map_or_else(|| i.name.clone(), |a| a.name.clone());
                    self.question =
                        Some(Question::Remove { title, has_data: flatpak::has_data(&id), installed: i, data: false });
                }
            }
            Message::RemoveData(on) => {
                if let Some(Question::Remove { data, .. }) = &mut self.question {
                    *data = on;
                }
            }
            Message::Launch(id) => {
                if let Some(i) = self.state.program(&id).cloned() {
                    return apart(move || flatpak::launch(&i), Message::Ended);
                }
            }
            Message::Ended(r) => return self.complain(r),
            Message::Update(refs) => {
                let Some(Ok(all)) = &self.updates else { return Task::none() };
                let chosen: Vec<&Update> =
                    all.iter().filter(|u| refs.is_empty() || refs.contains(&u.full_ref)).collect();
                let Some(first) = chosen.first() else { return Task::none() };
                let (id, title) = match chosen.len() {
                    1 => (first.id.clone(), first.name.clone()),
                    _ => (String::new(), tr("Uppdaterar allt", "Updating everything").to_string()),
                };
                let job = Job::Update(chosen.iter().map(|u| (u.full_ref.clone(), u.user)).collect());
                return self.start(job, &id, title);
            }
            Message::CheckUpdates => {
                let (refresh, check) = (self.refresh(true), self.check());
                return Task::batch([refresh, check]);
            }
            Message::Nvidia(version) => {
                let job = Job::Install { remote: "flathub".into(), full_ref: flatpak::nvidia_ref(&version) };
                return self.start(job, "", format!("NVIDIA {version}"));
            }
            Message::Clean => {
                return self.start(Job::Clean, "", tr("Tar bort oanvända delar", "Removing unused parts").into());
            }
            Message::Cancel(number) => {
                let running = self.work.first().is_some_and(|w| w.number == number);
                if let Some(w) = self.work.iter_mut().find(|w| w.number == number) {
                    w.cancelled = true;
                    w.cancel.cancel();
                }
                if !running {
                    self.work.retain(|w| w.number != number);
                }
            }
            Message::Progress(number, p) => {
                if let Some(w) = self.work.iter_mut().find(|w| w.number == number) {
                    w.progress = Some(p);
                }
            }
            Message::Done(number, r) => return self.done(number, r),

            Message::Ask(q) => {
                let r = ask::ask(&q);
                return self.complain(r);
            }
            // Only the web: the address comes from the catalogue.
            Message::Browse(url) if url.starts_with("https://") || url.starts_with("http://") => {
                let r = ask::browse(&url);
                return self.complain(r);
            }
            Message::Browse(_) => {}
            Message::AskApplets => self.question = Some(Question::AddApplets),
            Message::AskRemoveRepo(name, title, user) => {
                self.question = Some(Question::RemoveRepo { name, title, user });
            }
            Message::Opened(Ok(o)) => match o {
                // One that the catalogue has is shown on its own page, with all that is known of it.
                Opened::Program { ref id, ref url, .. }
                    if url.contains("dl.flathub.org") && self.app(id, Some("flathub")).is_some() =>
                {
                    return self.go(Page::Program(id.clone(), None));
                }
                o => self.question = Some(Question::Open(o)),
            },
            Message::Opened(Err(e)) => return self.complain(Err(e)),
            Message::Yes => return self.yes(),
            Message::No => self.question = None,
            Message::CloseToast(id) => self.toasts.remove(id),
            Message::CloseWindow => {
                if self.work.is_empty() {
                    return cosmic::iced::exit();
                }
                self.question = Some(Question::Close);
            }
        }
        Task::none()
    }

    fn header_start(&self) -> Vec<Element<'_, Message>> {
        crate::pages::header_start(self)
    }

    fn header_center(&self) -> Vec<Element<'_, Message>> {
        vec![crate::pages::search_field(self)]
    }

    fn header_end(&self) -> Vec<Element<'_, Message>> {
        crate::pages::header_end()
    }

    fn footer(&self) -> Option<Element<'_, Message>> {
        crate::pages::footer(self)
    }

    fn dialog(&self) -> Option<Element<'_, Message>> {
        self.question.as_ref().map(crate::pages::question)
    }

    fn context_drawer(&self) -> Option<app::context_drawer::ContextDrawer<'_, Message>> {
        self.sources.then(|| {
            app::context_drawer::context_drawer(crate::pages::sources(self), Message::Sources(false))
                .title(tr("Källor", "Sources"))
        })
    }

    fn view(&self) -> Element<'_, Message> {
        crate::pages::view(self)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::catalog;
    use cosmic::Application;

    fn store() -> Store {
        let (mut s, _) = Store::init(app::Core::default(), Flags::default());
        let i = |id: &str, app| Installed { id: id.into(), full_ref: format!("app/{id}/x86_64/stable"), app, name: id.into(), ..Default::default() };
        let state = State { installed: vec![i("org.gimp.GIMP", true), i("org.x.Locale", false)], ..Default::default() };
        s.lists = Arc::new(flathub::tests::lists());
        let _ = s.update(Message::Loaded(Box::new(Loaded { state: Ok(state), catalog: Some(Arc::new(catalog::tests::catalog())), part: false })));
        s
    }

    #[test]
    fn what_words_stand_for() {
        let program = |id: &str| Some(Target::Page(Page::Program(id.into(), None)));
        assert_eq!(target("appstream://org.gimp.GIMP"), program("org.gimp.GIMP"));
        assert_eq!(target("appstream:org.gimp.GIMP.desktop"), program("org.gimp.GIMP"));
        assert_eq!(target("org.gimp.GIMP"), program("org.gimp.GIMP"));
        assert_eq!(target("mime:///image/PNG"), Some(Target::Page(Page::Opens("image/png".into()))));
        assert_eq!(target("updates"), Some(Target::Page(Page::Updates)));
        assert_eq!(target("play"), Some(Target::Page(Page::Shelf(Shelf::Play))));
        assert_eq!(target("file:///tmp/a%20b.flatpakref"), Some(Target::File("/tmp/a b.flatpakref".into())));
        for bad in ["", "appstream://../../etc", "mime:", "file:///etc/passwd", "file:///%zz.flatpakref", "--help"] {
            assert_eq!(target(bad), None, "{bad}");
        }
    }

    #[test]
    fn back_to_where_we_were() {
        let mut s = store();
        assert!(!s.can_go_back());
        let _ = s.update(Message::Scrolled(300.0));
        let _ = s.update(Message::Go(Page::Shelf(Shelf::Create)));
        assert_eq!(s.scroll, 0.0);
        let _ = s.update(Message::Search("p".into()));
        let _ = s.update(Message::Search("pa".into()));
        assert!(!s.ids.is_empty());
        let _ = s.update(Message::Go(Page::Program(s.ids[0].clone(), None)));
        assert!(s.search.is_empty());
        let _ = s.update(Message::Back);
        assert_eq!((&s.page, s.search.as_str()), (&Page::Search("pa".into()), "pa"));
        // The letters are one step, and an empty search goes back as well.
        let _ = s.update(Message::Search(String::new()));
        assert_eq!(s.page, Page::Shelf(Shelf::Create));
        let _ = s.update(Message::Back);
        assert_eq!((&s.page, s.scroll), (&Page::Explore, 300.0));
        assert!(!s.can_go_back());
    }

    #[test]
    fn removing_asks_first_and_keeps_the_files() {
        let mut s = store();
        let _ = s.update(Message::AskRemove("org.x.Locale".into()));
        assert!(s.question.is_none());
        let _ = s.update(Message::AskRemove("org.gimp.GIMP".into()));
        assert!(matches!(&s.question, Some(Question::Remove { data: false, .. })));
        assert!(s.work.is_empty());
        let _ = s.update(Message::No);
        assert!(s.question.is_none() && s.work.is_empty());
    }

    #[test]
    fn one_change_at_a_time() {
        let mut s = store();
        // Nothing runs for real: the first is put there by hand.
        let work = |n: u64| Work {
            number: n, job: Job::Clean, id: format!("a.b{n}"), title: String::new(), progress: None,
            cancel: Cancellable::new(), cancelled: false,
        };
        s.work = vec![work(1), work(2)];
        // The same once more is not put in the queue.
        let _ = s.start(Job::Clean, "", String::new());
        assert_eq!(s.work.len(), 2);
        // One that waits goes at once, one that runs says itself when it has stopped.
        let _ = s.update(Message::Cancel(2));
        assert_eq!(s.work.len(), 1);
        let _ = s.update(Message::Cancel(1));
        assert!(s.work[0].cancelled && s.work[0].cancel.is_cancelled());
        let _ = s.update(Message::CloseWindow);
        assert_eq!(s.question, Some(Question::Close));
        let _ = s.update(Message::No);
        let _ = s.update(Message::Done(1, Err(Stopped::Cancelled)));
        assert!(s.work.is_empty());
    }

    #[test]
    fn a_file_from_flathub_is_a_page_and_another_is_a_question() {
        let mut s = store();
        let id = s.catalog.as_ref().unwrap().apps.iter().find(|a| a.remote == "flathub").unwrap().id.clone();
        let open = |url: &str| Opened::Program { id: id.clone(), title: "T".into(), url: url.into(), data: vec![] };
        let _ = s.update(Message::Opened(Ok(open("https://dl.flathub.org/repo/"))));
        assert_eq!(s.page, Page::Program(id.clone(), None));
        assert!(s.question.is_none());
        let _ = s.update(Message::Opened(Ok(open("https://example.org/repo/"))));
        assert!(matches!(s.question, Some(Question::Open(_))));
    }
}
