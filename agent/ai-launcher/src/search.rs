//! What is shown for what was typed: programs, windows, settings, files, sums
//! and the agent, in sections with the best one first.

use std::{path::PathBuf, sync::Arc};

use crate::{
    apps::{App, Apps},
    calc,
    files::{self, Index},
    rank::{Found, words},
    usage::Usage,
    windows::Window,
    words::tr,
};

/// What Enter does.
#[derive(Debug, Clone)]
pub enum Do {
    Start { app: Arc<App>, action: Option<String>, other_gpu: bool },
    Window(u64),
    CloseWindow(u64),
    /// A file, a folder or a web address, with the program that is set for it.
    Open(String),
    Copy(String),
    Ask(String),
    AskInTerminal(String),
    /// Back to the conversation that is open.
    Chat,
    InTerminal(String),
    Power(Power),
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Power {
    Lock,
    LogOut,
    Suspend,
    Restart,
    ShutDown,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Icon {
    /// A program's or a file's own picture, by name or path.
    Full(String),
    /// A one-tone picture, drawn on a tile.
    Tile(&'static str),
    /// The agent.
    Agent,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Section {
    Sum,
    Often,
    Windows,
    Apps,
    Settings,
    Files,
    Recent,
    System,
    Agent,
    More,
}

impl Section {
    pub fn title(self) -> &'static str {
        match self {
            Self::Sum => tr("Räkna", "Sum"),
            Self::Often => tr("Ofta använda", "Often used"),
            Self::Windows => tr("Öppna fönster", "Open windows"),
            Self::Apps => tr("Program", "Programs"),
            Self::Settings => tr("Inställningar", "Settings"),
            Self::Files => tr("Filer", "Files"),
            Self::Recent => tr("Senaste filer", "Recent files"),
            Self::System => tr("Datorn", "Computer"),
            Self::Agent => tr("Agenten", "Agent"),
            Self::More => tr("Mer", "More"),
        }
    }
}

#[derive(Debug, Clone)]
pub struct Item {
    pub act: Do,
    pub title: String,
    pub about: String,
    pub icon: Icon,
    pub section: Section,
    pub score: u32,
}

impl Item {
    fn new(act: Do, title: impl Into<String>, about: impl Into<String>, icon: Icon, section: Section) -> Self {
        Self { act, title: title.into(), about: about.into(), icon, section, score: 0 }
    }

    fn scored(mut self, score: u32) -> Self {
        self.score = score;
        self
    }
}

pub struct Sources<'a> {
    pub apps: &'a Apps,
    pub windows: &'a [Window],
    pub files: &'a Index,
    pub recent: &'a [PathBuf],
    pub usage: &'a Usage,
    /// The question of a conversation that can be gone on with, and whether
    /// the agent waits for an approval in it.
    pub chat: Option<(&'a str, bool)>,
    /// What ai-calc has answered, maybe to something typed before this.
    pub calculated: Option<&'a calc::Answer>,
}

// --- one of each ------------------------------------------------------------------

fn app(a: &Arc<App>) -> Item {
    let section = if a.page.is_some() { Section::Settings } else { Section::Apps };
    let act = Do::Start { app: a.clone(), action: None, other_gpu: false };
    Item::new(act, &a.name, &a.about, Icon::Full(a.icon.clone()), section)
}

fn window(w: &Window, apps: &Apps) -> Item {
    let (name, icon) = apps.of_window(&w.app_id);
    let title = if w.title.is_empty() { name.clone() } else { w.title.clone() };
    Item::new(Do::Window(w.id), title, name, Icon::Full(icon), Section::Windows)
}

fn file(path: &std::path::Path, dir: bool) -> Option<Item> {
    let name = path.file_name()?.to_string_lossy().into_owned();
    let act = Do::Open(path.to_str()?.to_string());
    Some(Item::new(act, name, files::place(path), Icon::Full(files::icon(path, dir).into()), Section::Files))
}

pub fn ask(question: &str) -> Item {
    let act = Do::Ask(question.to_string());
    Item::new(act, tr("Fråga agenten", "Ask the agent"), question, Icon::Agent, Section::Agent)
}

fn powers() -> [(Power, &'static str, &'static str, &'static str, &'static [&'static str]); 5] {
    [
        (Power::Lock, tr("Lås skärmen", "Lock the screen"), "", "system-lock-screen-symbolic", &["lås", "lock"]),
        (Power::LogOut, tr("Logga ut", "Log out"), tr("Frågar först", "Asks first"), "system-log-out-symbolic",
         &["logga ut", "log out", "logout"]),
        (Power::Suspend, tr("Vila", "Suspend"), tr("Datorn sover tills du väcker den", "The computer sleeps until you wake it"),
         "system-suspend-symbolic", &["vila", "viloläge", "sov", "suspend", "sleep"]),
        (Power::Restart, tr("Starta om", "Restart"), tr("Frågar först", "Asks first"), "system-reboot-symbolic",
         &["starta om", "omstart", "restart", "reboot"]),
        (Power::ShutDown, tr("Stäng av", "Shut down"), tr("Frågar först", "Asks first"), "system-shutdown-symbolic",
         &["stäng av", "avstängning", "shut down", "shutdown", "power off"]),
    ]
}

// --- what was typed ---------------------------------------------------------------

/// "ai why is …": the rest is a question, whatever it looks like.
fn after_ai(query: &str) -> Option<&str> {
    let (head, rest) = query.trim_start().split_once(char::is_whitespace)?;
    head.eq_ignore_ascii_case("ai").then(|| rest.trim())
}

/// It is asked and not searched for.
fn is_question(query: &str, words: &[String]) -> bool {
    const BEGIN: [&str; 32] = [
        "varfor", "hur", "vad", "vilken", "vilket", "vilka", "nar", "var", "vem", "kan", "ar", "har", "finns",
        "forklara", "hjalp", "visa", "installera", "why", "how", "what", "which", "when", "where", "who", "can", "is",
        "does", "do", "explain", "help", "show", "install",
    ];
    query.trim_end().ends_with('?') && words.len() > 1
        || words.len() >= 3 && BEGIN.contains(&words[0].as_str())
        || words.len() >= 6
}

fn address(query: &str) -> Option<String> {
    const ENDS: [&str; 18] = ["se", "com", "org", "net", "io", "dev", "nu", "eu", "no", "dk", "fi", "de", "uk", "app",
                              "info", "tv", "me", "wiki"];
    let q = query.trim();
    if q.contains(char::is_whitespace) {
        return None;
    }
    if q.starts_with("https://") || q.starts_with("http://") {
        return (q.len() > 10).then(|| q.to_string());
    }
    let host = q.split(['/', '?', '#']).next()?;
    let (name, end) = host.rsplit_once('.')?;
    let fine = !name.is_empty()
        && !name.starts_with('.')
        && name.chars().all(|c| c.is_alphanumeric() || c == '-' || c == '.')
        && ENDS.contains(&end.to_ascii_lowercase().as_str());
    fine.then(|| format!("https://{q}"))
}

fn web(query: &str) -> String {
    let mut url = String::from("https://duckduckgo.com/?q=");
    for b in query.trim().bytes() {
        match b {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'-' | b'_' | b'.' => url.push(b as char),
            b' ' => url.push('+'),
            _ => url.push_str(&format!("%{b:02X}")),
        }
    }
    url
}

/// `t:make` or `:make`, as COSMIC's launcher has it.
fn command(query: &str) -> Option<&str> {
    let q = query.trim_start();
    let rest = q.strip_prefix("t:").or_else(|| q.strip_prefix(':'))?.trim();
    (!rest.is_empty()).then_some(rest)
}

// --- the list ---------------------------------------------------------------------

/// The best of a section: not what fits far worse than something else in it.
fn best(mut items: Vec<Item>, most: usize) -> Vec<Item> {
    items.sort_by(|a, b| b.score.cmp(&a.score).then_with(|| a.title.len().cmp(&b.title.len())));
    let top = items.first().map_or(0, |i| i.score);
    items.retain(|i| i.score * 2 >= top);
    items.truncate(most);
    items
}

pub fn search(query: &str, s: &Sources) -> Vec<Item> {
    if query.trim().is_empty() {
        return start(s);
    }
    if let Some(question) = after_ai(query) {
        return if question.is_empty() { Vec::new() } else { vec![ask(question)] };
    }
    if let Some(run) = command(query) {
        let title = tr("Kör i terminalen", "Run in a terminal");
        return vec![Item::new(Do::InTerminal(run.into()), title, run, Icon::Tile("utilities-terminal-symbolic"), Section::More)];
    }
    let words = words(query);
    let mut sections: Vec<Vec<Item>> = Vec::new();

    if let Some(sum) = calc::answer(query) {
        let about = tr("Enter kopierar svaret", "Enter copies the answer");
        let item = Item::new(Do::Copy(sum.clone()), calc::grouped(&sum), about, Icon::Tile("accessories-calculator-symbolic"), Section::Sum);
        sections.push(vec![item.scored(200)]);
    } else if let Some(a) = s.calculated.filter(|a| a.query == query) {
        let item = Item::new(Do::Copy(a.plain.clone()), &a.text, &a.about, Icon::Tile("accessories-calculator-symbolic"), Section::Sum);
        sections.push(vec![item.scored(200)]);
    }
    if let Some(url) = address(query) {
        let item = Item::new(Do::Open(url.clone()), query.trim(), tr("Öppna webbsidan", "Open the web page"),
                             Icon::Tile("web-browser-symbolic"), Section::More);
        sections.push(vec![item.scored(180)]);
    }

    let (mut programs, mut pages) = (Vec::new(), Vec::new());
    for a in &s.apps.list {
        let Some(score) = a.found.score(&words) else { continue };
        let item = app(a).scored(score + s.usage.boost(&a.id));
        if a.page.is_some() { pages.push(item) } else { programs.push(item) }
    }
    // The program before the page with the same name.
    pages.iter_mut().for_each(|p| p.score = p.score * 95 / 100);
    sections.push(best(programs, 5));
    sections.push(best(pages, 4));

    let windows = s.windows.iter().filter_map(|w| {
        let item = window(w, s.apps);
        let found = Found { name: crate::rank::fold(&item.title), also: vec![crate::rank::fold(&item.about)], about: String::new() };
        // Just before the program itself: it is open already.
        let program = crate::rank::part(&words.join(" "), &found.also[0]);
        let score = found.score(&words)?.max(program.unwrap_or(0));
        Some(item.scored(score + 26))
    });
    sections.push(best(windows.collect(), 4));

    let found = s.files.search(&words, s.recent, 5);
    let found = found.into_iter().filter_map(|f| Some(file(&f.path, f.dir)?.scored(f.score))).collect();
    sections.push(best(found, 5));

    let power = powers().into_iter().filter_map(|(power, title, about, icon, names)| {
        let also = names.iter().map(|n| crate::rank::fold(n)).collect();
        let found = Found { name: crate::rank::fold(title), also, about: String::new() };
        let score = found.score(&words).filter(|s| *s >= 50)?;
        Some(Item::new(Do::Power(power), title, about, Icon::Tile(icon), Section::System).scored(score))
    });
    sections.push(best(power.collect(), 3));

    let asked = is_question(query, &words);
    sections.push(vec![ask(query.trim()).scored(if asked { 190 } else { 1 })]);

    sections.retain(|s| !s.is_empty());
    // Stable: equals stay in the order above.
    sections.sort_by_key(|s| std::cmp::Reverse(s[0].score));
    let mut items: Vec<Item> = sections.into_iter().flatten().collect();
    if address(query).is_none() {
        items.push(Item::new(Do::Open(web(query)), tr("Sök på webben", "Search the web"), query.trim(),
                             Icon::Tile("web-browser-symbolic"), Section::More));
    }
    items
}

/// How many programs are shown as tiles before anything is typed.
pub const TILES: usize = 7;

/// Before anything is typed.
fn start(s: &Sources) -> Vec<Item> {
    // For someone who has not opened anything yet.
    // Of those on one line only the first that is installed.
    const FIRST: [&[&str]; 8] = [
        &["org.mozilla.firefox", "firefox"],
        &["io.github.felixarvid2.Stowfold", "com.system76.CosmicFiles"],
        &["lfs.ainative.Terminal", "com.system76.CosmicTerm"],
        &["com.system76.CosmicSettings"],
        &["lfs.ainative.Store"],
        &["kladd", "com.system76.CosmicEdit"],
        &["lfs.ainative.Monitor"],
        &["com.system76.CosmicEdit"],
    ];
    let first = FIRST.iter().filter_map(|ids| ids.iter().copied().find(|id| s.apps.get(id).is_some()));
    let mut tiles: Vec<Item> = Vec::new();
    for id in s.usage.often().into_iter().chain(first) {
        let Some(a) = s.apps.get(id).filter(|a| a.page.is_none()) else { continue };
        if tiles.len() < TILES && !tiles.iter().any(|t| matches!(&t.act, Do::Start { app, .. } if app.id == a.id)) {
            tiles.push(Item { section: Section::Often, ..app(a) });
        }
    }
    if let Some((question, waits)) = s.chat {
        let title = if waits {
            tr("Agenten väntar på ditt svar", "The agent is waiting for your answer")
        } else {
            tr("Fortsätt samtalet", "Go on with the conversation")
        };
        tiles.push(Item::new(Do::Chat, title, question, Icon::Agent, Section::Agent));
    }
    // The one that is in use needs no switching to.
    tiles.extend(s.windows.iter().filter(|w| !w.active).take(4).map(|w| window(w, s.apps)));
    tiles.extend(s.recent.iter().take(3).filter_map(|p| file(p, false)).map(|i| Item { section: Section::Recent, ..i }));
    tiles
}

/// All windows, for Alt+Tab.
pub fn windows(s: &Sources) -> Vec<Item> {
    s.windows.iter().map(|w| window(w, s.apps)).collect()
}

/// What else can be done with something: shown with Tab or the right button.
pub fn more(item: &Item, two_gpus: bool) -> Vec<Item> {
    let one = |act: Do, title: &str, icon: &'static str| Item::new(act, title, "", Icon::Tile(icon), Section::More);
    let mut all = Vec::new();
    match &item.act {
        Do::Start { app, .. } => {
            all.push(Item { section: Section::More, title: tr("Öppna", "Open").into(), about: String::new(), ..item.clone() });
            for (id, name) in &app.actions {
                let act = Do::Start { app: app.clone(), action: Some(id.clone()), other_gpu: false };
                all.push(one(act, name, "go-next-symbolic"));
            }
            if two_gpus && app.page.is_none() {
                let other = !app.entry.prefers_non_default_gpu();
                let title = if other {
                    tr("Kör på det diskreta grafikkortet", "Run on the discrete graphics card")
                } else {
                    tr("Kör på det inbyggda grafikkortet", "Run on the integrated graphics card")
                };
                all.push(one(Do::Start { app: app.clone(), action: None, other_gpu: true }, title, "video-display-symbolic"));
            }
        }
        Do::Window(id) => {
            all.push(Item { section: Section::More, title: tr("Visa", "Show").into(), ..item.clone() });
            all.push(one(Do::CloseWindow(*id), tr("Stäng fönstret", "Close the window"), "window-close-symbolic"));
        }
        Do::Open(what) => {
            all.push(Item { section: Section::More, title: tr("Öppna", "Open").into(), ..item.clone() });
            if let Some(folder) = std::path::Path::new(what).parent().and_then(|p| p.to_str()).filter(|_| what.starts_with('/')) {
                all.push(one(Do::Open(folder.into()), tr("Öppna mappen den ligger i", "Open the folder it is in"), "folder-open-symbolic"));
                all.push(one(Do::Copy(what.clone()), tr("Kopiera sökvägen", "Copy the path"), "edit-copy-symbolic"));
            } else {
                all.push(one(Do::Copy(what.clone()), tr("Kopiera adressen", "Copy the address"), "edit-copy-symbolic"));
            }
        }
        Do::Ask(question) => {
            all.push(Item { section: Section::More, ..item.clone() });
            all.push(one(Do::AskInTerminal(question.clone()), tr("Fråga i en terminal", "Ask in a terminal"), "utilities-terminal-symbolic"));
        }
        _ => {}
    }
    all
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::apps::tests::apps;

    fn all() -> Apps {
        apps(&[
            ("firefox", "Name=Firefox\nExec=firefox %u\nComment[sv]=Surfa på webben\nActions=private;\n[Desktop Action private]\nName=Private\nExec=firefox --private-window"),
            ("com.system76.CosmicFiles", "Name=Files\nName[sv]=Filer\nExec=cosmic-files %U"),
            ("writer", "Name=LibreOffice Writer\nExec=libreoffice --writer %U"),
            ("s.Sound", "Name=Sound\nName[sv]=Ljud\nExec=cosmic-settings sound\nNoDisplay=true"),
            ("s.Power", "Name=Power\nName[sv]=Ström och batteri\nExec=cosmic-settings power\nNoDisplay=true"),
        ])
    }

    fn windows() -> Vec<Window> {
        let w = |id, app_id: &str, title: &str, active| Window { id, app_id: app_id.into(), title: title.into(), active };
        vec![w(1, "writer", "Brev.odt", true), w(2, "firefox", "Nyheter — Firefox", false)]
    }

    fn find(query: &str, windows: &[Window], usage: &Usage) -> Vec<Item> {
        let (apps, files) = (all(), Index::default());
        search(query, &Sources { apps: &apps, windows, files: &files, recent: &[], usage, chat: None, calculated: None })
    }

    fn titles(items: &[Item]) -> Vec<&str> {
        items.iter().map(|i| i.title.as_str()).collect()
    }

    #[test]
    fn programs_first_and_the_agent_last() {
        let items = find("fire", &[], &Usage::default());
        assert_eq!(items[0].title, "Firefox");
        assert!(matches!(items[items.len() - 2].act, Do::Ask(_)));
        assert!(matches!(&items[items.len() - 1].act, Do::Open(u) if u.starts_with("https://duckduckgo.com/?q=fire")));
        assert_eq!(find("ljud", &[], &Usage::default())[0].section, Section::Settings);
        assert_eq!(find("volym", &[], &Usage::default())[0].title, "Ljud");
    }

    #[test]
    fn an_open_window_before_its_program() {
        let items = find("firefox", &windows(), &Usage::default());
        assert!(matches!(items[0].act, Do::Window(2)), "{:?}", titles(&items));
        assert_eq!(items[1].title, "Firefox");
        assert!(matches!(find("brev", &windows(), &Usage::default())[0].act, Do::Window(1)));
    }

    #[test]
    fn what_is_used_often_rises() {
        let mut usage = Usage::default();
        assert_eq!(find("fi", &[], &usage)[0].title, "Filer");
        for _ in 0..5 {
            usage.add("firefox");
        }
        assert_eq!(find("fi", &[], &usage)[0].title, "Firefox");
        // But not above something that fits much better.
        assert_eq!(find("filer", &[], &usage)[0].title, "Filer");
        let start = find("", &windows(), &usage);
        assert_eq!(titles(&start), ["Firefox", "Filer", "Nyheter — Firefox"]);
    }

    #[test]
    fn questions_go_to_the_agent() {
        for q in ["varför låter fläkten hela tiden", "är datorn varm?", "how do i print"] {
            assert!(matches!(&find(q, &[], &Usage::default())[0].act, Do::Ask(a) if a == q), "{q}");
        }
        let only = find("ai firefox", &[], &Usage::default());
        assert!(only.len() == 1 && matches!(&only[0].act, Do::Ask(q) if q == "firefox"));
        assert!(find("ai ", &[], &Usage::default()).is_empty());
        // "ai" alone and "air" are ordinary searches.
        assert!(find("aim", &[], &Usage::default()).len() == 2);
    }

    #[test]
    fn sums_pages_and_commands() {
        assert!(matches!(&find("2+2", &[], &Usage::default())[0].act, Do::Copy(a) if a == "4"));
        assert!(matches!(&find("svt.se/nyheter", &[], &Usage::default())[0].act, Do::Open(u) if u == "https://svt.se/nyheter"));
        for not in ["rapport.pdf", "main.rs", ".se", "a b.se", "http://", "hej"] {
            assert_eq!(address(not), None, "{not}");
        }
        assert_eq!(web("å & b"), "https://duckduckgo.com/?q=%C3%A5+%26+b");
        assert!(matches!(&find("t: htop", &[], &Usage::default())[0].act, Do::InTerminal(c) if c == "htop"));
    }

    #[test]
    fn the_computer() {
        for (q, power) in [("starta om", Power::Restart), ("stang av", Power::ShutDown), ("lås", Power::Lock),
                           ("reboot", Power::Restart), ("logga ut", Power::LogOut)] {
            let items = find(q, &[], &Usage::default());
            assert!(matches!(items[0].act, Do::Power(p) if p == power), "{q}: {:?}", titles(&items));
        }
    }

    #[test]
    fn more_to_do() {
        let items = find("firefox", &windows(), &Usage::default());
        assert_eq!(more(&items[1], false).len(), 2);
        assert_eq!(more(&items[1], true).len(), 3);
        assert!(matches!(more(&items[0], true)[1].act, Do::CloseWindow(2)));
        let f = file(std::path::Path::new("/a/b.pdf"), false).unwrap();
        assert!(matches!(&more(&f, false)[1].act, Do::Open(d) if d == "/a"));
        assert!(more(&find("lås", &[], &Usage::default())[0], true).is_empty());
    }
}
