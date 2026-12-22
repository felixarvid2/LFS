//! The running processes, and which program each belongs to. systemd puts
//! every program it starts in a control group of its own, so a browser with
//! forty processes is one program here, with the sum of what they use.

use std::{
    collections::HashMap,
    fs,
    path::{Path, PathBuf},
};

use rustix::process::{Pid, PidfdFlags, Signal, pidfd_open, pidfd_send_signal};

use crate::sample::read;
use crate::words::tr;

/// PF_KTHREAD in the flags of /proc/PID/stat.
const KERNEL_THREAD: u64 = 0x0020_0000;

#[derive(Debug, Clone, Default)]
pub struct Proc {
    pub pid: u32,
    /// Start time in clock ticks: with the pid it names one process for good.
    pub start: u64,
    pub name: String,
    pub user: String,
    pub uid: u32,
    /// Percent of the whole processor.
    pub cpu: f32,
    /// Memory only this process uses.
    pub mem: u64,
    /// Read and written per second; only known for your own processes.
    pub disk: Option<f64>,
    pub kernel: bool,
    pub unit: Unit,
    /// Has the NVIDIA card open, which keeps it awake.
    pub nvidia: bool,
}

/// What a control group says about its processes.
#[derive(Debug, Clone, Default, PartialEq, Eq, Hash)]
pub enum Unit {
    /// A program started from the menu; the id of its .desktop file.
    App(String),
    /// A systemd service, of the system or (true) of the user.
    Service(String, bool),
    Container(String),
    /// Part of a login session, not in a group of its own.
    #[default]
    None,
}

struct Before {
    start: u64,
    comm: String,
    ticks: u64,
    io: Option<u64>,
    uid: u32,
}

pub struct Table {
    dir: PathBuf,
    before: HashMap<u32, Before>,
    users: HashMap<u32, String>,
    page: u64,
    ticks: f64,
}

struct Stat {
    comm: String,
    flags: u64,
    ticks: u64,
    start: u64,
}

impl Table {
    pub fn new(dir: PathBuf) -> Self {
        Self {
            dir,
            before: HashMap::new(),
            users: HashMap::new(),
            page: rustix::param::page_size() as u64,
            ticks: rustix::param::clock_ticks_per_second() as f64,
        }
    }

    pub fn read(&mut self, seconds: Option<f64>, cores: usize, nvidia: bool) -> Vec<Proc> {
        let mut out = Vec::new();
        let mut now = HashMap::new();
        for entry in fs::read_dir(&self.dir).into_iter().flatten().flatten() {
            let Some(pid) = entry.file_name().to_str().and_then(|s| s.parse::<u32>().ok()) else { continue };
            // A process can end between the reads: then it is left out.
            if let Some((p, b)) = self.one(pid, &entry.path(), seconds, cores, nvidia) {
                now.insert(pid, b);
                out.push(p);
            }
        }
        self.before = now;
        out.sort_by_key(|p| p.pid);
        out
    }

    fn one(
        &mut self, pid: u32, dir: &Path, seconds: Option<f64>, cores: usize, nvidia: bool,
    ) -> Option<(Proc, Before)> {
        let stat = parse_stat(&read(dir.join("stat"))?)?;
        let before = self.before.get(&pid).filter(|b| b.start == stat.start);
        // The owner is read again when the program changes (sudo, login).
        let uid = match before.filter(|b| b.comm == stat.comm) {
            Some(b) => b.uid,
            None => parse_uid(&read(dir.join("status"))?)?,
        };
        let kernel = stat.flags & KERNEL_THREAD != 0;
        let io = read(dir.join("io")).map(|t| parse_io(&t));
        let cpu = match (before, seconds) {
            (Some(b), Some(s)) => {
                stat.ticks.saturating_sub(b.ticks) as f64 / self.ticks / s / cores as f64 * 100.0
            }
            _ => 0.0,
        };
        let disk = io.map(|io| match (before.and_then(|b| b.io), seconds) {
            (Some(io0), Some(s)) => io.saturating_sub(io0) as f64 / s,
            _ => 0.0,
        });
        let mem = read(dir.join("statm"))
            .and_then(|t| {
                let mut f = t.split(' ').skip(1).map(|w| w.parse::<u64>().unwrap_or(0));
                Some(f.next()?.saturating_sub(f.next()?) * self.page)
            })
            .unwrap_or(0);
        let user = self.user(uid);
        let p = Proc {
            pid,
            start: stat.start,
            name: if kernel { stat.comm.clone() } else { full_name(&stat.comm, dir) },
            user,
            uid,
            cpu: (cpu as f32).min(100.0),
            mem,
            disk,
            kernel,
            unit: if kernel { Unit::None } else { read(dir.join("cgroup")).map(|t| parse_cgroup(&t)).unwrap_or_default() },
            nvidia: nvidia && !kernel && holds_nvidia(dir),
        };
        Some((p, Before { start: stat.start, comm: stat.comm, ticks: stat.ticks, io, uid }))
    }

    fn user(&mut self, uid: u32) -> String {
        if self.users.is_empty() {
            for line in fs::read_to_string("/etc/passwd").unwrap_or_default().lines() {
                let mut f = line.split(':');
                if let (Some(name), Some(id)) = (f.next(), f.nth(1).and_then(|u| u.parse().ok())) {
                    self.users.entry(id).or_insert_with(|| name.to_string());
                }
            }
        }
        self.users.entry(uid).or_insert_with(|| uid.to_string()).clone()
    }
}

/// The kernel cuts the name at 15 characters: take the rest from the command.
fn full_name(comm: &str, dir: &Path) -> String {
    if comm.len() == 15
        && let Ok(cmd) = fs::read(dir.join("cmdline"))
    {
        let first = String::from_utf8_lossy(cmd.split(|b| *b == 0).next().unwrap_or(&[])).into_owned();
        let base = first.rsplit('/').next().unwrap_or("");
        if base.starts_with(comm) && !base.contains(' ') {
            return base.to_string();
        }
    }
    comm.to_string()
}

fn holds_nvidia(dir: &Path) -> bool {
    fs::read_dir(dir.join("fd")).into_iter().flatten().flatten().any(|f| {
        fs::read_link(f.path()).is_ok_and(|to| {
            // nvidia0 is the card; nvidiactl and the others do not keep it awake.
            to.to_str()
                .and_then(|t| t.strip_prefix("/dev/nvidia"))
                .is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
        })
    })
}

fn parse_stat(text: &str) -> Option<Stat> {
    // The name is in parentheses and may itself hold spaces and parentheses.
    let (open, close) = (text.find('(')?, text.rfind(')')?);
    let f: Vec<&str> = text.get(close + 1..)?.split_whitespace().collect();
    let num = |i: usize| f.get(i).and_then(|w| w.parse::<u64>().ok());
    Some(Stat {
        comm: text.get(open + 1..close)?.to_string(),
        // proc_pid_stat(5) counts from 1, and f starts at field 3.
        flags: num(9 - 3)?,
        ticks: num(14 - 3)? + num(15 - 3)?,
        start: num(22 - 3)?,
    })
}

fn parse_uid(status: &str) -> Option<u32> {
    // Real, effective, saved, file system: the effective one decides.
    status.lines().find_map(|l| l.strip_prefix("Uid:"))?.split_whitespace().nth(1)?.parse().ok()
}

fn parse_io(text: &str) -> u64 {
    text.lines()
        .filter_map(|l| l.strip_prefix("read_bytes: ").or_else(|| l.strip_prefix("write_bytes: ")))
        .filter_map(|v| v.trim().parse::<u64>().ok())
        .sum()
}

/// The unit of a line like
/// 0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-org.gnome.Maps@1f2e.service
fn parse_cgroup(text: &str) -> Unit {
    let path = text.lines().find_map(|l| l.strip_prefix("0::")).unwrap_or("");
    let mut parts: Vec<&str> = path.split('/').collect();
    if let Some(c) = parts.iter().find_map(|p| p.strip_prefix("libpod-")) {
        let id = c.trim_end_matches(".scope");
        // libpod-conmon-ID.scope is podman's own helper for the container.
        let id = id.strip_prefix("conmon-").unwrap_or(id);
        return Unit::Container(id.chars().take(12).collect());
    }
    let user = parts.iter().position(|p| p.starts_with("user@") && p.ends_with(".service"));
    if let Some(i) = user {
        parts.drain(..=i);
    }
    // The outermost unit: a service may have groups of its own below it.
    let Some(unit) = parts.iter().find(|p| p.ends_with(".service") || p.ends_with(".scope")) else {
        return Unit::None;
    };
    if user.is_some()
        && let Some(id) = app_id(unit)
    {
        return Unit::App(id);
    }
    if unit.ends_with(".service") { Unit::Service(unescape(unit), user.is_some()) } else { Unit::None }
}

/// The .desktop id in the name of a program's unit, which is
/// app[-LAUNCHER]-ID-RANDOM.scope or app[-LAUNCHER]-ID[@RANDOM].service
/// (systemd's DESKTOP_ENVIRONMENTS document); a - in the id is written \x2d.
fn app_id(unit: &str) -> Option<String> {
    let rest = unit.strip_prefix("app-")?;
    let id = if let Some(s) = rest.strip_suffix(".scope") {
        s.rsplit_once('-').map_or(s, |(a, _)| a)
    } else {
        let s = rest.strip_suffix(".service")?;
        s.split_once('@').map_or(s, |(a, _)| a)
    };
    let id = id.rsplit('-').next().unwrap_or(id);
    (!id.is_empty()).then(|| unescape(id))
}

fn unescape(text: &str) -> String {
    let mut out = Vec::new();
    let mut rest = text.as_bytes();
    while let Some((&b, tail)) = rest.split_first() {
        let hex = (b == b'\\' && tail.first() == Some(&b'x'))
            .then(|| tail.get(1..3).and_then(|h| u8::from_str_radix(std::str::from_utf8(h).ok()?, 16).ok()))
            .flatten();
        out.push(hex.unwrap_or(b));
        rest = if hex.is_some() { &tail[3..] } else { tail };
    }
    String::from_utf8_lossy(&out).into_owned()
}

// --- programs -----------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    App,
    Service,
    Container,
    /// The desktop itself and what was started without a group of its own.
    Session,
}

impl Kind {
    pub fn label(self) -> &'static str {
        match self {
            Kind::App => tr("Program", "Program"),
            Kind::Service => tr("Tjänst", "Service"),
            Kind::Container => tr("Container", "Container"),
            Kind::Session => tr("Sessionen", "Session"),
        }
    }
}

#[derive(Debug, Clone)]
pub struct Group {
    /// Stays the same from one sample to the next.
    pub key: String,
    pub kind: Kind,
    pub title: String,
    pub icon: Option<String>,
    pub cpu: f32,
    pub mem: u64,
    pub disk: Option<f64>,
    /// (pid, start time)
    pub members: Vec<(u32, u64)>,
    /// All of it belongs to this user.
    pub uid: Option<u32>,
}

/// The processes as programs. Kernel threads belong to none.
pub fn groups(procs: &[Proc], menu: &Menu) -> Vec<Group> {
    let mut at: HashMap<String, usize> = HashMap::new();
    let mut out: Vec<Group> = Vec::new();
    for p in procs.iter().filter(|p| !p.kernel) {
        let (key, kind) = match &p.unit {
            Unit::App(id) => (format!("app:{id}"), Kind::App),
            Unit::Service(name, user) => (format!("{}:{name}", if *user { "user" } else { "system" }), Kind::Service),
            Unit::Container(id) => (format!("container:{id}"), Kind::Container),
            Unit::None => (format!("session:{}:{}", p.uid, p.name), Kind::Session),
        };
        let i = *at.entry(key.clone()).or_insert_with(|| {
            let entry = match &p.unit {
                Unit::App(id) => menu.by_unit(id),
                Unit::None => menu.by_program(&p.name),
                _ => None,
            };
            let title = match (&p.unit, entry) {
                (_, Some(e)) => e.name.clone(),
                (Unit::App(id), None) => id.clone(),
                (Unit::Service(name, _), None) => name.trim_end_matches(".service").to_string(),
                (Unit::Container(id), None) => format!("{} {id}", tr("Container", "Container")),
                (Unit::None, None) => p.name.clone(),
            };
            out.push(Group {
                key,
                kind,
                title,
                icon: entry.and_then(|e| e.icon.clone()),
                cpu: 0.0,
                mem: 0,
                disk: None,
                members: Vec::new(),
                uid: Some(p.uid),
            });
            out.len() - 1
        });
        let g = &mut out[i];
        g.cpu += p.cpu;
        g.mem += p.mem;
        if let Some(d) = p.disk {
            g.disk = Some(g.disk.unwrap_or(0.0) + d);
        }
        if g.uid != Some(p.uid) {
            g.uid = None;
        }
        g.members.push((p.pid, p.start));
    }
    out
}

/// Names and icons from the .desktop files.
#[derive(Debug, Default)]
pub struct Menu {
    entries: HashMap<String, MenuEntry>,
    programs: HashMap<String, String>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MenuEntry {
    pub name: String,
    pub icon: Option<String>,
}

impl Menu {
    pub fn load(swedish: bool) -> Self {
        let home = std::env::var("HOME").unwrap_or_default();
        let user = std::env::var("XDG_DATA_HOME").unwrap_or_else(|_| format!("{home}/.local/share"));
        let system = std::env::var("XDG_DATA_DIRS").unwrap_or_default();
        let system = if system.is_empty() { "/usr/local/share:/usr/share".into() } else { system };
        let mut menu = Self::default();
        for dir in std::iter::once(user.as_str()).chain(system.split(':')) {
            for f in fs::read_dir(Path::new(dir).join("applications")).into_iter().flatten().flatten() {
                let name = f.file_name().to_string_lossy().into_owned();
                if let (Some(id), Ok(text)) = (name.strip_suffix(".desktop"), fs::read_to_string(f.path())) {
                    menu.add(id, &text, swedish);
                }
            }
        }
        menu
    }

    /// The first directory wins, as in the menu itself.
    fn add(&mut self, id: &str, text: &str, swedish: bool) {
        if self.entries.contains_key(id) {
            return;
        }
        let mut section = false;
        let (mut name, mut local, mut icon, mut exec, mut hidden) = (None, None, None, None, false);
        for line in text.lines() {
            if line.starts_with('[') {
                section = line == "[Desktop Entry]";
            }
            let Some((key, value)) = line.split_once('=').filter(|_| section) else { continue };
            let value = value.trim();
            match key.trim() {
                "Name" => name = Some(value.to_string()),
                "Name[sv]" if swedish => local = Some(value.to_string()),
                "Icon" => icon = Some(value.to_string()).filter(|v| !v.is_empty()),
                "Exec" => exec = Some(value.to_string()),
                "NoDisplay" | "Hidden" => hidden |= value == "true",
                _ => {}
            }
        }
        let Some(name) = local.or(name) else { return };
        if let Some(first) = exec.as_deref().and_then(|e| e.split_whitespace().next()).filter(|_| !hidden) {
            let base = first.trim_matches('"').rsplit('/').next().unwrap_or("").to_string();
            // "flatpak run ..." and "env X=1 ..." say nothing about the program.
            if !["flatpak", "env", "sh", "bash", "python3", ""].contains(&base.as_str()) {
                self.programs.entry(base).or_insert_with(|| id.to_string());
            }
        }
        self.entries.insert(id.to_string(), MenuEntry { name, icon });
    }

    fn by_id(&self, id: &str) -> Option<&MenuEntry> {
        self.entries.get(id)
    }

    /// The id in a unit's name. COSMIC writes _ for every -, and the
    /// command's name when it does not know the id (cosmic-launch's
    /// systemd.rs).
    fn by_unit(&self, id: &str) -> Option<&MenuEntry> {
        let dashed = id.replace('_', "-");
        self.by_id(id)
            .or_else(|| self.by_id(&dashed))
            .or_else(|| self.by_program(id))
            .or_else(|| self.by_program(&dashed))
    }

    fn by_program(&self, program: &str) -> Option<&MenuEntry> {
        self.by_id(self.programs.get(program)?)
    }
}

// --- ending -------------------------------------------------------------------

/// Programs that take the whole desktop with them.
const ENDS_SESSION: [&str; 12] = [
    "cosmic-comp", "cosmic-session", "start-cosmic", "cosmic-greeter", "cosmic-panel", "greetd",
    "systemd", "dbus-daemon", "dbus-broker", "dbus-broker-launch", "Xwayland", "login",
];

pub fn ends_session(name: &str) -> bool {
    ENDS_SESSION.contains(&name)
}

/// Ask processes to end, or (`force`) end them at once. A process that
/// ended by itself is no error; a pid that has been taken over by another
/// process since is left alone.
pub fn end(members: &[(u32, u64)], force: bool) -> Result<(), String> {
    let signal = if force { Signal::KILL } else { Signal::TERM };
    let mut failed = None;
    for &(pid, start) in members {
        let Some(id) = i32::try_from(pid).ok().and_then(Pid::from_raw) else { continue };
        // The descriptor holds on to this process and no other: check that
        // it is the right one after opening it.
        let Ok(fd) = pidfd_open(id, PidfdFlags::empty()) else { continue };
        let same = read(format!("/proc/{pid}/stat"))
            .and_then(|t| parse_stat(&t))
            .is_some_and(|s| s.start == start);
        if same
            && let Err(e) = pidfd_send_signal(&fd, signal)
            && e != rustix::io::Errno::SRCH
        {
            failed = Some(format!("{pid}: {e}"));
        }
    }
    failed.map_or(Ok(()), Err)
}

/// The command line, for the details of one process.
pub fn command(pid: u32) -> String {
    let raw = fs::read(format!("/proc/{pid}/cmdline")).unwrap_or_default();
    String::from_utf8_lossy(&raw).trim_end_matches('\0').replace('\0', " ")
}

/// How long a process has run, from its start time.
pub fn age(start: u64, uptime: u64) -> u64 {
    uptime.saturating_sub(start / rustix::param::clock_ticks_per_second())
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stat_with_parentheses_in_the_name() {
        let s = parse_stat("42 (tmux: (1) x) S 1 42 42 0 -1 4194560 1 2 3 4 70 30 0 0 20 0 1 0 12345 0 0").unwrap();
        assert_eq!((s.comm.as_str(), s.ticks, s.start), ("tmux: (1) x", 100, 12345));
        assert_eq!(s.flags & KERNEL_THREAD, 0);
        assert!(parse_stat("42 (x) S 1").is_none());
        assert!(parse_stat("").is_none());
    }

    #[test]
    fn control_groups() {
        let u = |p: &str| parse_cgroup(&format!("0::{p}\n"));
        let user = "/user.slice/user-1000.slice/user@1000.service";
        let app = |s: &str| Unit::App(s.into());
        assert_eq!(u(&format!("{user}/app.slice/app-com.system76.CosmicFiles@1f2e.service")), app("com.system76.CosmicFiles"));
        assert_eq!(u(&format!("{user}/app.slice/app-gnome-org.gnome.Maps-8123.scope")), app("org.gnome.Maps"));
        assert_eq!(u(&format!("{user}/app.slice/app-flatpak-org.mozilla.firefox-99.scope")), app("org.mozilla.firefox"));
        assert_eq!(u(&format!("{user}/app.slice/app-my\\x2deditor-7.scope")), app("my-editor"));
        assert_eq!(u(&format!("{user}/session.slice/pipewire.service")), Unit::Service("pipewire.service".into(), true));
        assert_eq!(u(&format!("{user}/user.slice/libpod-0123456789abcdef.scope/container")), Unit::Container("0123456789ab".into()));
        assert_eq!(u(&format!("{user}/init.scope")), Unit::None);
        assert_eq!(u("/user.slice/user-1000.slice/session-2.scope"), Unit::None);
        assert_eq!(u("/system.slice/ai-goose.service/helper"), Unit::Service("ai-goose.service".into(), false));
        assert_eq!(u("/system.slice/system-getty.slice/getty@tty1.service"), Unit::Service("getty@tty1.service".into(), false));
        assert_eq!(u("/"), Unit::None);
        assert_eq!(parse_cgroup(""), Unit::None);
    }

    #[test]
    fn escapes() {
        assert_eq!(unescape("a\\x2db"), "a-b");
        assert_eq!(unescape("a\\x"), "a\\x");
        assert_eq!(unescape("a\\xzz"), "a\\xzz");
        assert_eq!(unescape("å\\"), "å\\");
    }

    #[test]
    fn programs_are_the_sum_of_their_processes() {
        let mut menu = Menu::default();
        menu.add("org.mozilla.firefox", "[Desktop Entry]\nName=Firefox\nName[sv]=Eldräven\nIcon=ff\nExec=/usr/bin/firefox %u\n[Desktop Action x]\nName=New\n", true);
        menu.add("term", "[Desktop Entry]\nName=Terminal\nExec=cosmic-term\n", true);
        let p = |pid, name: &str, unit, uid| Proc {
            pid, name: name.into(), unit, uid, cpu: 5.0, mem: 100, disk: (uid != 0).then_some(1.0), ..Default::default()
        };
        let ff = Unit::App("org.mozilla.firefox".into());
        let mut kernel = p(2, "kswapd0", Unit::None, 0);
        kernel.kernel = true;
        let g = groups(
            &[p(10, "firefox", ff.clone(), 1000), p(11, "Web Content", ff, 1000), kernel,
              p(12, "cosmic-term", Unit::None, 1000), p(13, "sshd", Unit::Service("sshd.service".into(), false), 0)],
            &menu,
        );
        assert_eq!(g.len(), 3);
        assert_eq!((g[0].title.as_str(), g[0].cpu, g[0].mem, g[0].members.len()), ("Eldräven", 10.0, 200, 2));
        assert_eq!((g[0].disk, g[0].uid, g[0].icon.as_deref()), (Some(2.0), Some(1000), Some("ff")));
        assert_eq!((g[1].title.as_str(), g[1].kind), ("Terminal", Kind::Session));
        assert_eq!((g[2].title.as_str(), g[2].kind, g[2].disk), ("sshd", Kind::Service, None));
        assert_eq!(menu.by_unit("cosmic_term").unwrap().name, "Terminal");
        assert_eq!(menu.by_unit("unknown_app"), None);
    }

    #[test]
    fn ends_the_right_process_only() {
        let mut child = std::process::Command::new("sleep").arg("30").spawn().unwrap();
        let pid = child.id();
        let start = parse_stat(&read(format!("/proc/{pid}/stat")).unwrap()).unwrap().start;
        end(&[(pid, start + 1)], true).unwrap();
        assert!(child.try_wait().unwrap().is_none(), "another process with the same pid was ended");
        end(&[(pid, start)], false).unwrap();
        assert!(!child.wait().unwrap().success());
        // Gone: nothing to do, and no error.
        end(&[(pid, start)], true).unwrap();
    }

    #[test]
    fn reads_itself() {
        let mut t = Table::new("/proc".into());
        let all = t.read(None, 1, false);
        let me = all.iter().find(|p| p.pid == std::process::id()).unwrap();
        assert!(me.mem > 0);
        assert!(!me.kernel);
        assert_eq!(me.uid, rustix::process::geteuid().as_raw());
    }
}
