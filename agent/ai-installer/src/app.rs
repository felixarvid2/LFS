//! The pages: welcome, disk, user, confirm, progress, and done or failed.

use cosmic::ApplicationExt;
use cosmic::{
    Element, Task, app,
    iced::{Alignment, Length, widget::column, widget::row},
    theme,
    widget::{self, button, checkbox, container, divider, radio, space, text, text_input},
};

use crate::backend::{self, Disk, Progress, Request};
use crate::checks::{self, sv, tr};

const APP_ID: &str = "lfs.ainative.Installer";
const PAGE_WIDTH: f32 = 560.0;

#[derive(Debug, Clone, PartialEq)]
enum Page {
    Welcome,
    Disk,
    User,
    Confirm,
    Installing,
    Done,
    Failed(String),
}

#[derive(Debug, Clone)]
pub enum Message {
    Next,
    Back,
    Disks(Result<Vec<Disk>, String>),
    Reload,
    Pick(usize),
    FullName(String),
    User(String),
    Host(String),
    Zone(String),
    Password(String),
    Password2(String),
    ShowPassword,
    Understood(bool),
    Install,
    Progress(Progress),
    Reboot,
    Quit,
}

pub struct Installer {
    core: app::Core,
    page: Page,
    disks: Option<Result<Vec<Disk>, String>>,
    picked: Option<usize>,
    fullname: String,
    user: String,
    /// The user name was typed, not suggested from the full name.
    user_typed: bool,
    host: String,
    zone: String,
    password: String,
    password2: String,
    hidden: bool,
    understood: bool,
    step: (usize, usize, String),
}

impl Installer {
    fn disk(&self) -> Option<&Disk> {
        match (&self.disks, self.picked) {
            (Some(Ok(d)), Some(i)) => d.get(i).filter(|d| d.usable),
            _ => None,
        }
    }

    fn user_ok(&self) -> bool {
        checks::full_name(&self.fullname).is_ok()
            && checks::user_name(&self.user).is_ok()
            && checks::host_name(&self.host).is_ok()
            && checks::passwords(&self.password, &self.password2).is_ok()
            && !self.zone.trim().is_empty()
    }

    fn can_go_on(&self) -> bool {
        match self.page {
            Page::Welcome => true,
            Page::Disk => self.disk().is_some(),
            Page::User => self.user_ok(),
            _ => false,
        }
    }

    fn load_disks() -> app::Task<Message> {
        Task::perform(backend::disks(), |r| cosmic::Action::App(Message::Disks(r)))
    }

    fn request(&self) -> Option<Request> {
        Some(Request {
            disk: self.disk()?.path.clone(),
            user: self.user.clone(),
            fullname: self.fullname.trim().to_string(),
            hostname: self.host.clone(),
            timezone: self.zone.trim().to_string(),
            password: self.password.clone(),
        })
    }

    // --- pages -------------------------------------------------------------

    fn welcome(&self) -> Element<'_, Message> {
        column![
            text::title3(tr("Installera AI-native LFS", "Install AI-native LFS")),
            text::body(tr(
                "Det här är systemet från USB-minnet. Du kan prova det först: allt fungerar, \
                 men det du gör sparas bara på minnet.",
                "This is the system on the USB stick. You can try it first: everything works, \
                 but what you do is only kept on the stick.",
            )),
            text::body(tr(
                "Installationen raderar en disk i datorn och lägger systemet där, med \
                 snapshots, swap för viloläge och AI-agenten. Det tar 10–20 minuter.",
                "Installing erases a disk in the computer and puts the system there, with \
                 snapshots, swap for hibernation and the AI agent. It takes 10–20 minutes.",
            )),
            text::caption(tr(
                "Ha laddaren i. Spara först det du vill behålla från disken.",
                "Keep the charger in. Save what you want to keep from the disk first.",
            )),
        ]
        .spacing(16)
        .into()
    }

    fn disk_page(&self) -> Element<'_, Message> {
        let mut list = column![
            text::title3(tr("Välj disk", "Choose the disk")),
            text::body(tr("Allt på disken du väljer raderas.", "Everything on the disk you choose is erased.")),
        ]
        .spacing(12);
        match &self.disks {
            None => list = list.push(text::body(tr("Läser diskarna…", "Reading the disks…"))),
            Some(Err(e)) => {
                list = list
                    .push(text::body(tr("Diskarna kunde inte läsas:", "The disks could not be read:")))
                    .push(text::caption(e.as_str()))
                    .push(button::standard(tr("Försök igen", "Try again")).on_press(Message::Reload));
            }
            Some(Ok(disks)) if disks.is_empty() => {
                list = list.push(text::body(tr("Ingen disk hittades.", "No disk was found.")));
            }
            Some(Ok(disks)) => {
                for (i, d) in disks.iter().enumerate() {
                    list = list.push(disk_card(i, d, self.picked));
                }
            }
        }
        list.into()
    }

    fn user_page(&self) -> Element<'_, Message> {
        let field = |label: &'static str, input: Element<'static, Message>, check: Result<(), &'static str>, show: bool| {
            let mut c = column![text::body(label), input].spacing(4);
            if let (Err(why), true) = (check, show) {
                c = c.push(text::caption(why).class(theme::Text::Accent));
            }
            c
        };
        let full = text_input::text_input("Felix Arvid", self.fullname.clone()).on_input(Message::FullName);
        let user = text_input::text_input("felix", self.user.clone()).on_input(Message::User);
        let host = text_input::text_input("legion", self.host.clone()).on_input(Message::Host);
        let zone = text_input::text_input("Europe/Stockholm", self.zone.clone()).on_input(Message::Zone);
        let pw = text_input::secure_input("", self.password.clone(), Some(Message::ShowPassword), self.hidden)
            .on_input(Message::Password);
        let pw2 = text_input::secure_input("", self.password2.clone(), None, self.hidden)
            .on_input(Message::Password2);
        column![
            text::title3(tr("Du och datorn", "You and the computer")),
            field(tr("Ditt namn", "Your name"), full.into(), checks::full_name(&self.fullname), true),
            field(tr("Användarnamn", "User name"), user.into(), checks::user_name(&self.user),
                  !self.user.is_empty()),
            field(tr("Lösenord (också för sudo)", "Password (also for sudo)"), pw.into(),
                  Ok(()), false),
            field(tr("Lösenordet igen", "The password again"), pw2.into(),
                  checks::passwords(&self.password, &self.password2), !self.password2.is_empty()),
            field(tr("Datorns namn", "Computer name"), host.into(), checks::host_name(&self.host), true),
            field(tr("Tidszon", "Time zone"), zone.into(), Ok(()), false),
        ]
        .spacing(12)
        .into()
    }

    fn confirm(&self) -> Element<'_, Message> {
        let Some(d) = self.disk() else { return text::body("?").into() };
        let mut what = column![text::heading(format!("{}  {}", disk_name(d), checks::size(d.size))),
                               text::caption(d.path.as_str())]
            .spacing(4);
        if d.partitions.is_empty() {
            what = what.push(text::caption(tr("Inga partitioner.", "No partitions.")));
        }
        for p in &d.partitions {
            let name = if p.label.is_empty() { p.fstype.clone() } else { format!("{} ({})", p.label, p.fstype) };
            what = what.push(text::body(format!("{}  {}  {}", p.path, checks::size(p.size), name)));
        }
        let warn = if sv() {
            format!("Allt på {} raderas: {} partitioner med allt som finns på dem. Det går inte att ångra.",
                    d.path, d.partitions.len())
        } else {
            format!("Everything on {} is erased: {} partitions and all that is on them. It cannot be undone.",
                    d.path, d.partitions.len())
        };
        let who = if sv() {
            format!("Användaren {} på datorn {}, tidszon {}.", self.user, self.host, self.zone.trim())
        } else {
            format!("User {} on the computer {}, time zone {}.", self.user, self.host, self.zone.trim())
        };
        column![
            text::title3(tr("Radera och installera?", "Erase and install?")),
            container(what).padding(12).width(Length::Fill).class(theme::Container::Card),
            text::body(warn),
            text::body(who),
            checkbox(self.understood)
                .label(tr("Jag förstår att allt på disken raderas", "I understand that everything on the disk is erased"))
                .on_toggle(Message::Understood),
        ]
        .spacing(16)
        .into()
    }

    fn installing(&self) -> Element<'_, Message> {
        let (done, total, ref message) = self.step;
        let part = if total == 0 { 0.0 } else { done as f32 / total as f32 };
        column![
            text::title3(tr("Installerar…", "Installing…")),
            widget::determinate_linear(part).width(Length::Fill),
            text::body(message.as_str()),
            text::caption(tr(
                "Stäng inte av datorn och ta inte ut USB-minnet.",
                "Do not turn the computer off or take out the USB stick.",
            )),
        ]
        .spacing(16)
        .into()
    }

    fn done(&self) -> Element<'_, Message> {
        let next = if sv() {
            format!("Ta ut USB-minnet och starta om. Logga sedan in som {}.", self.user)
        } else {
            format!("Take out the USB stick and restart. Then log in as {}.", self.user)
        };
        column![
            text::title3(tr("Klart", "Done")),
            text::body(next),
            text::body(tr(
                "AI-agenten behöver en API-nyckel: kör sudo ai-set-key i en terminal och \
                 sedan sudo systemctl enable --now ai-goose (docs/agent.md).",
                "The AI agent needs an API key: run sudo ai-set-key in a terminal and then \
                 sudo systemctl enable --now ai-goose (docs/agent.md).",
            )),
        ]
        .spacing(16)
        .into()
    }

    fn failed<'a>(&self, why: &'a str) -> Element<'a, Message> {
        column![
            text::title3(tr("Installationen misslyckades", "The installation failed")),
            text::body(why),
            text::caption(tr(
                "Disken kan vara delvis raderad. Systemet på USB-minnet är orört, och du kan \
                 försöka igen. Frågar du AI-agenten här, visa den felet ovan.",
                "The disk may be partly erased. The system on the USB stick is untouched, and \
                 you can try again. If you ask the AI agent here, show it the error above.",
            )),
        ]
        .spacing(16)
        .into()
    }

    fn buttons(&self) -> Element<'_, Message> {
        let back = button::standard(tr("Tillbaka", "Back"));
        let (left, right): (Option<Element<'_, Message>>, Element<'_, Message>) = match &self.page {
            Page::Welcome => (
                Some(button::standard(tr("Prova först", "Try first")).on_press(Message::Quit).into()),
                button::suggested(tr("Installera", "Install")).on_press(Message::Next).into(),
            ),
            Page::Disk | Page::User => (
                Some(back.on_press(Message::Back).into()),
                button::suggested(tr("Nästa", "Next"))
                    .on_press_maybe(self.can_go_on().then_some(Message::Next))
                    .into(),
            ),
            Page::Confirm => (
                Some(back.on_press(Message::Back).into()),
                button::destructive(tr("Radera och installera", "Erase and install"))
                    .on_press_maybe(self.understood.then_some(Message::Install))
                    .into(),
            ),
            Page::Installing => (None, space::horizontal().width(0).into()),
            Page::Done => (
                Some(button::standard(tr("Stäng", "Close")).on_press(Message::Quit).into()),
                button::suggested(tr("Starta om nu", "Restart now")).on_press(Message::Reboot).into(),
            ),
            Page::Failed(_) => (
                Some(button::standard(tr("Stäng", "Close")).on_press(Message::Quit).into()),
                button::standard(tr("Försök igen", "Try again")).on_press(Message::Back).into(),
            ),
        };
        let mut r = row![].spacing(8).align_y(Alignment::Center);
        if let Some(l) = left {
            r = r.push(l);
        }
        r.push(space::horizontal().width(Length::Fill)).push(right).into()
    }
}

/// ai-install's steps (STEPS in installer.py) in the session's language.
fn step_text(step: &str) -> Option<&'static str> {
    Some(match step {
        "check" => tr("Kontrollerar disken", "Checking the disk"),
        "partition" => tr("Raderar disken och gör partitioner", "Erasing the disk and making partitions"),
        "format" => tr("Gör filsystemen", "Making the file systems"),
        "copy" => tr("Kopierar systemet (det tar en stund)", "Copying the system (this takes a while)"),
        "subvolumes" => tr("Gör /var/log och /var/cache, kopierar Flatpak-program",
                           "Creating /var/log and /var/cache, copying Flatpak programs"),
        "clean" => tr("Tar bort det som bara hör till USB-minnet", "Removing what only belongs to the USB stick"),
        "configure" => tr("Skriver fstab, datorns namn och tidszon", "Writing fstab, computer name and time zone"),
        "user" => tr("Skapar din användare", "Creating your user"),
        "bootloader" => tr("Installerar GRUB", "Installing GRUB"),
        "finish" => tr("Skriver allt till disken", "Writing everything to the disk"),
        _ => return None,
    })
}

/// Why ai-install will not use a disk (disks() in installer.py).
fn why_not(why: &str) -> String {
    if !sv() {
        return why.to_string();
    }
    match why {
        "the running system is on it" => "systemet körs från den".into(),
        "read-only" => "skrivskyddad".into(),
        "something on it is mounted" => "något på den är monterat".into(),
        w => match w.strip_prefix("smaller than ") {
            Some(size) => format!("mindre än {size}"),
            None => w.to_string(),
        },
    }
}

fn disk_name(d: &Disk) -> String {
    if d.model.is_empty() { d.path.clone() } else { d.model.clone() }
}

fn disk_card(i: usize, d: &Disk, picked: Option<usize>) -> Element<'_, Message> {
    let kind = match d.transport.as_str() {
        "nvme" => tr("intern NVMe-disk", "internal NVMe disk"),
        "usb" => tr("USB", "USB"),
        "sata" => tr("intern SATA-disk", "internal SATA disk"),
        _ => "",
    };
    let parts = d
        .partitions
        .iter()
        .map(|p| if p.label.is_empty() { p.fstype.clone() } else { p.label.clone() })
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(", ");
    let mut detail = format!("{}  {}", d.path, kind);
    if !parts.is_empty() {
        detail = format!("{detail}  ·  {parts}");
    }
    let label = column![
        text::body(format!("{}  {}", disk_name(d), checks::size(d.size))),
        text::caption(detail),
    ]
    .spacing(2);
    let body: Element<'_, Message> = if d.usable {
        radio(label, i, picked, Message::Pick).into()
    } else {
        let why = why_not(d.why_not.as_deref().unwrap_or_default());
        let why = if sv() { format!("Går inte: {why}") } else { format!("Not possible: {why}") };
        column![label, text::caption(why)].spacing(2).padding([0, 0, 0, 28]).into()
    };
    container(body).padding(12).width(Length::Fill).class(theme::Container::Card).into()
}

impl cosmic::Application for Installer {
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

    fn init(mut core: app::Core, _flags: ()) -> (Self, app::Task<Message>) {
        core.window.show_maximize = false;
        #[allow(unused_mut)]
        let mut app = Self {
            core,
            page: Page::Welcome,
            disks: None,
            picked: None,
            fullname: String::new(),
            user: String::new(),
            user_typed: false,
            host: "ai-lfs".into(),
            zone: "Europe/Stockholm".into(),
            password: String::new(),
            password2: String::new(),
            hidden: true,
            understood: false,
            step: (0, 1, String::new()),
        };
        #[cfg(feature = "demo")]
        demo(&mut app);
        let title = match app.core.main_window_id() {
            Some(id) => app.set_window_title(tr("Installera AI-native LFS", "Install AI-native LFS").into(), id),
            None => Task::none(),
        };
        (app, Task::batch([title, Self::load_disks()]))
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::Next if self.can_go_on() => {
                self.page = match self.page {
                    Page::Welcome => Page::Disk,
                    Page::Disk => Page::User,
                    _ => Page::Confirm,
                };
                self.understood = false;
            }
            Message::Next => {}
            Message::Back => {
                self.page = match self.page {
                    Page::Disk => Page::Welcome,
                    Page::User => Page::Disk,
                    Page::Confirm | Page::Failed(_) => Page::User,
                    ref p => p.clone(),
                };
                if self.page == Page::Disk {
                    return Self::load_disks();
                }
            }
            Message::Disks(r) => {
                let picked = self.disk().map(|d| d.path.clone());
                // Keep the choice if the disk is still there; pick the only usable one.
                self.picked = match &r {
                    Ok(ds) => picked
                        .and_then(|p| ds.iter().position(|d| d.path == p && d.usable))
                        .or_else(|| {
                            let usable: Vec<_> = ds.iter().enumerate().filter(|(_, d)| d.usable).collect();
                            (usable.len() == 1).then(|| usable[0].0)
                        }),
                    Err(_) => None,
                };
                self.disks = Some(r);
            }
            Message::Reload => {
                self.disks = None;
                return Self::load_disks();
            }
            Message::Pick(i) => self.picked = Some(i),
            Message::FullName(s) => {
                if !self.user_typed {
                    self.user = checks::suggest_user(&s);
                }
                self.fullname = s;
            }
            Message::User(s) => {
                self.user_typed = !s.is_empty();
                self.user = s;
            }
            Message::Host(s) => self.host = s,
            Message::Zone(s) => self.zone = s,
            Message::Password(s) => self.password = s,
            Message::Password2(s) => self.password2 = s,
            Message::ShowPassword => self.hidden = !self.hidden,
            Message::Understood(b) => self.understood = b,
            Message::Install => {
                if let (true, Some(req)) = (self.understood && self.user_ok(), self.request()) {
                    self.page = Page::Installing;
                    self.step = (0, 1, tr("Startar…", "Starting…").into());
                    return Task::run(backend::install(req), |p| cosmic::Action::App(Message::Progress(p)));
                }
            }
            Message::Progress(p) => match p {
                Progress::Step { step, done, total, message } => {
                    self.step = (done, total, step_text(&step).map_or(message, str::to_string))
                }
                Progress::Done => {
                    self.password.clear();
                    self.password2.clear();
                    self.page = Page::Done;
                }
                Progress::Failed(why) => self.page = Page::Failed(why),
            },
            Message::Reboot => {
                let _ = std::process::Command::new("systemctl").arg("reboot").spawn();
            }
            Message::Quit => std::process::exit(0),
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Message> {
        let page = match &self.page {
            Page::Welcome => self.welcome(),
            Page::Disk => self.disk_page(),
            Page::User => self.user_page(),
            Page::Confirm => self.confirm(),
            Page::Installing => self.installing(),
            Page::Done => self.done(),
            Page::Failed(why) => self.failed(why),
        };
        let content = column![
            widget::scrollable(container(page).padding([0, 12, 0, 0])).height(Length::Fill),
            divider::horizontal::default(),
            self.buttons(),
        ]
        .spacing(16)
        .padding(24)
        .max_width(PAGE_WIDTH);
        container(content).center_x(Length::Fill).height(Length::Fill).into()
    }
}

/// Only for screenshots in a test compositor: AI_INSTALLER_DEMO names the page
/// to start on, with the fields filled in. Never in the package.
#[cfg(feature = "demo")]
fn demo(app: &mut Installer) {
    let page = std::env::var("AI_INSTALLER_DEMO").unwrap_or_default();
    app.fullname = "Felix Arvid".into();
    app.user = "felix".into();
    app.host = "legion".into();
    app.password = "hemligt".into();
    app.password2 = "hemligt".into();
    app.picked = Some(0);
    app.page = match page.as_str() {
        "disk" => Page::Disk,
        "user" => Page::User,
        "confirm" => Page::Confirm,
        "installing" => {
            app.step = (3, 10, step_text("copy").unwrap_or_default().into());
            Page::Installing
        }
        "done" => Page::Done,
        "failed" => Page::Failed("formatting btrfs: ERROR: /dev/nvme0n1p3 is mounted".into()),
        _ => Page::Welcome,
    };
}
