//! Everything that is asked of Flatpak, through libflatpak. Every call may
//! take long (the network, or a password dialog from polkit), so each runs
//! on a thread of its own and opens the installations again: they cannot
//! be moved between threads.

use std::{
    cell::{Cell, RefCell},
    collections::HashSet,
    env, fs,
    os::unix::process::CommandExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    ptr,
    rc::Rc,
    time::{Duration, Instant, SystemTime},
};

use libflatpak::{
    Installation, InstalledRef, Ref, RefKind, Remote, Transaction, TransactionOperation,
    gio::{self, Cancellable},
    glib::{self, translate::*},
    prelude::*,
};

use crate::{catalog::{self, Origin}, words::{size, tr}};

const NONE: Option<&Cancellable> = Cancellable::NONE;
/// The catalogues are fetched again after this long.
const OLD: Duration = Duration::from_secs(24 * 3600);
/// Every step counts for something in the progress, also without a download.
const STEP: f64 = 4e6;

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Installed {
    pub id: String,
    pub full_ref: String,
    pub origin: String,
    /// In the user's own installation, and not the system's.
    pub user: bool,
    /// A program, and not a runtime or an add-on.
    pub app: bool,
    pub name: String,
    pub summary: String,
    pub version: String,
    pub size: u64,
    /// Why it gets no more updates.
    pub ended: Option<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Repo {
    pub name: String,
    pub title: String,
    pub url: String,
    pub user: bool,
    /// Where its catalogue is on the disk.
    pub dir: Option<PathBuf>,
}

#[derive(Debug, Clone, Default)]
pub struct State {
    pub installed: Vec<Installed>,
    pub repos: Vec<Repo>,
    /// The NVIDIA driver's version, when the programs lack their part of it.
    pub nvidia: Option<String>,
}

impl State {
    pub fn origins(&self) -> Vec<Origin> {
        let mut all: Vec<Origin> = self
            .repos
            .iter()
            .filter_map(|r| Some(Origin { remote: r.name.clone(), dir: r.dir.clone()? }))
            .filter(|o| catalog::exists(&o.dir))
            .collect();
        all.dedup_by(|a, b| a.remote == b.remote);
        catalog::sort_origins(&mut all);
        all
    }

    pub fn program(&self, id: &str) -> Option<&Installed> {
        self.installed.iter().find(|i| i.app && i.id == id)
    }

    pub fn has(&self, full_ref: &str) -> Option<&Installed> {
        self.installed.iter().find(|i| i.full_ref == full_ref)
    }
}

fn say(e: &glib::Error) -> String {
    use libflatpak::Error as F;
    let known = if e.matches(F::OutOfSpace) || e.matches(gio::IOErrorEnum::NoSpace) {
        tr("Det finns inte plats på disken.", "There is no room on the disk.")
    } else if e.matches(gio::IOErrorEnum::HostNotFound)
        || e.matches(gio::IOErrorEnum::NetworkUnreachable)
        || e.matches(gio::IOErrorEnum::HostUnreachable)
        || e.matches(gio::IOErrorEnum::TimedOut)
        || e.matches(gio::IOErrorEnum::ConnectionRefused)
        || e.matches(gio::IOErrorEnum::ProxyFailed)
        || e.domain() == gio::ResolverError::domain()
    {
        tr("Det går inte att nå servern. Är datorn ansluten till nätet?",
           "The server cannot be reached. Is the computer connected to the network?")
    } else if e.matches(F::PermissionDenied) || e.matches(gio::DBusError::AccessDenied)
        || e.matches(gio::DBusError::AuthFailed)
    {
        tr("Det behöver godkännas med lösenordet.", "It has to be approved with the password.")
    } else {
        return e.message().to_string();
    };
    known.to_string()
}

/// The system's and the user's own installation, those that can be opened.
fn installations() -> Result<Vec<(bool, Installation)>, String> {
    let system = Installation::new_system(NONE).map_err(|e| say(&e))?;
    let mut all = vec![(false, system)];
    all.extend(Installation::new_user(NONE).ok().map(|u| (true, u)));
    Ok(all)
}

fn installation(user: bool) -> Result<Installation, String> {
    if user { Installation::new_user(NONE) } else { Installation::new_system(NONE) }.map_err(|e| say(&e))
}

fn text(s: Option<glib::GString>) -> String {
    s.map(|s| s.to_string()).unwrap_or_default()
}

fn full(r: &impl IsA<Ref>) -> String {
    text(r.format_ref())
}

fn installed(r: &InstalledRef, user: bool) -> Installed {
    let id = text(r.name());
    Installed {
        full_ref: full(r),
        origin: text(r.origin()),
        user,
        app: r.kind() == RefKind::App,
        name: r.appdata_name().map_or_else(|| id.clone(), |n| n.to_string()),
        summary: text(r.appdata_summary()),
        version: text(r.appdata_version()),
        // Of the languages only some are here, but the size is for all.
        size: if r.subpaths().is_empty() { r.installed_size() } else { 0 },
        ended: r.eol().filter(|_| r.eol_rebase().is_none()).map(|e| e.to_string()),
        id,
    }
}

/// What is installed, and from where more can be had. Needs no network.
pub fn state() -> Result<State, String> {
    let mut s = State::default();
    for (user, inst) in installations()? {
        let refs = inst.list_installed_refs(NONE).map_err(|e| say(&e))?;
        s.installed.extend(refs.iter().map(|r| installed(r, user)));
        for r in inst.list_remotes(NONE).map_err(|e| say(&e))? {
            // One without a list is a leftover from a single .flatpakref.
            if r.is_disabled() || r.is_noenumerate() {
                continue;
            }
            let name = text(r.name());
            s.repos.push(Repo {
                title: r.title().filter(|t| !t.is_empty()).map_or_else(|| name.clone(), |t| t.to_string()),
                url: text(r.url()),
                user,
                dir: r.appstream_dir(None).and_then(|d| d.path()),
                name,
            });
        }
    }
    s.nvidia = nvidia_missing(&s.installed, fs::read_to_string("/sys/module/nvidia/version").ok().as_deref());
    Ok(s)
}

/// Flatpak programs have their own copy of the NVIDIA driver's libraries,
/// which has to be exactly as new as the kernel's (docs/flatpak.md).
fn nvidia_missing(installed: &[Installed], driver: Option<&str>) -> Option<String> {
    let version = driver?.trim();
    let full = nvidia_ref(version);
    let part = full.split('/').nth(1).unwrap_or("");
    let needed = installed.iter().any(|i| i.id.starts_with("org.freedesktop.Platform.GL"));
    (needed && !installed.iter().any(|i| i.id == part)).then(|| version.to_string())
}

pub fn nvidia_ref(version: &str) -> String {
    format!("runtime/org.freedesktop.Platform.GL.nvidia-{}/x86_64/1.4", version.replace('.', "-"))
}

/// Fetch the catalogues that are old or missing. Says whether any is new.
pub fn refresh(all: bool) -> Result<bool, String> {
    let (mut new, mut error) = (false, None);
    for (_, inst) in installations()? {
        for r in inst.list_remotes(NONE).map_err(|e| say(&e))? {
            if r.is_disabled() || r.is_noenumerate() {
                continue;
            }
            let age = r
                .appstream_timestamp(None)
                .and_then(|f| f.path())
                .and_then(|p| fs::metadata(p).ok()?.modified().ok())
                .map(|t| SystemTime::now().duration_since(t).unwrap_or_default());
            if !all && age.is_some_and(|a| a < OLD) {
                continue;
            }
            match inst.update_appstream_sync(&text(r.name()), None, NONE) {
                Ok(()) => new = true,
                Err(e) => {
                    // Without a network Flatpak says that the source has no
                    // catalogue. Whether it answers at all tells which it is.
                    let e = if e.message().contains("No such ref") {
                        match inst.list_remote_refs_sync(&text(r.name()), NONE) {
                            Ok(_) => continue,
                            Err(e) => e,
                        }
                    } else {
                        e
                    };
                    error = Some(format!("{}: {}", text(r.title().or(r.name())), say(&e)));
                }
            }
        }
    }
    match error {
        Some(e) if !new => Err(e),
        _ => Ok(new),
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Update {
    pub id: String,
    pub full_ref: String,
    pub user: bool,
    pub app: bool,
    pub name: String,
    pub download: u64,
}

/// What has a newer version. Asks the sources.
pub fn updates() -> Result<Vec<Update>, String> {
    let mut all = Vec::new();
    for (user, inst) in installations()? {
        for r in inst.list_installed_refs_for_update(NONE).map_err(|e| say(&e))? {
            let i = installed(&r, user);
            let some = !r.subpaths().is_empty();
            let download = if some { 0 } else { inst.fetch_remote_size_sync(&i.origin, &r, NONE).map_or(0, |s| s.0) };
            all.push(Update { id: i.id, full_ref: i.full_ref, user, app: i.app, name: i.name, download });
        }
    }
    all.sort_by_key(|u| (!u.app, u.name.to_lowercase()));
    Ok(all)
}

/// What the source says about a program that may be installed.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Details {
    /// All that has to be fetched, with what the program needs.
    pub download: u64,
    /// The runtime, when it is among that.
    pub runtime: Option<String>,
    pub metadata: String,
    pub ended: Option<String>,
}

pub fn details(remote: &str, full_ref: &str) -> Result<Details, String> {
    let r = Ref::parse(full_ref).map_err(|e| say(&e))?;
    let all = installations()?;
    let (_, inst) = all
        .iter()
        .find(|(_, i)| i.remote_by_name(remote, NONE).is_ok())
        .ok_or_else(|| format!("{}: {remote}", tr("Källan finns inte", "There is no such source")))?;
    let found = inst
        .fetch_remote_ref_sync(remote, r.kind(), &text(r.name()), r.arch().as_deref(), r.branch().as_deref(), NONE)
        .map_err(|e| say(&e))?;
    let metadata = found.metadata().map(|b| String::from_utf8_lossy(&b).into_owned()).unwrap_or_default();
    // Everything that comes with it, unless the program is here already.
    let here = all.iter().any(|(_, i)| {
        i.installed_ref(r.kind(), &text(r.name()), r.arch().as_deref(), r.branch().as_deref(), NONE).is_ok()
    });
    let plan = if here { None } else { plan(inst, remote, full_ref) };
    let (download, runtime) = plan.unwrap_or((found.download_size(), None));
    Ok(Details {
        download,
        runtime,
        metadata,
        ended: found.eol().filter(|_| found.eol_rebase().is_none()).map(|e| e.to_string()),
    })
}

/// How much a step downloads. For a part of the languages Flatpak only
/// knows the size of them all, so they count as nothing.
fn to_fetch(op: &TransactionOperation) -> u64 {
    if op.subpaths().is_empty() { op.download_size() } else { 0 }
}

/// What an installation would fetch: Flatpak works it out, and is stopped
/// before it begins.
fn plan(inst: &Installation, remote: &str, full_ref: &str) -> Option<(u64, Option<String>)> {
    let t = Transaction::for_installation(inst, NONE).ok()?;
    t.add_default_dependency_sources();
    t.connect_local("choose-remote-for-ref", false, |_| Some(0_i32.to_value()));
    t.connect_local("add-new-remote", false, |_| Some(false.to_value()));
    t.add_install(remote, full_ref, &[]).ok()?;
    let found = Rc::new(Cell::new(None));
    let f = found.clone();
    t.connect_ready(move |t| {
        let ops = t.operations();
        let bytes = ops.iter().map(to_fetch).sum();
        let runtime = ops.iter().filter_map(|o| Ref::parse(&o.get_ref()?).ok()).find_map(|r| {
            let id = text(r.name());
            id.ends_with(".Platform").then(|| format!("{} {}", runtime_name(&id), text(r.branch())))
        });
        f.set(Some((bytes, runtime)));
        false
    });
    let _ = t.run(NONE);
    found.take()
}

/// "GNOME" for org.gnome.Platform.
fn runtime_name(id: &str) -> &str {
    match id {
        "org.gnome.Platform" => "GNOME",
        "org.kde.Platform" => "KDE",
        "org.freedesktop.Platform" => "Freedesktop",
        other => other,
    }
}

/// Runtimes that no program uses any more: how many, and how much they take.
pub fn unused() -> Result<(usize, u64), String> {
    let mut sum = (0, 0);
    for (_, inst) in installations()? {
        for r in inst.list_unused_refs(None, NONE).map_err(|e| say(&e))? {
            sum = (sum.0 + 1, sum.1 + r.installed_size());
        }
    }
    Ok(sum)
}

// --- changes ----------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
pub enum Job {
    Install { remote: String, full_ref: String },
    /// A .flatpakref that the user has agreed to.
    InstallFile(Vec<u8>),
    /// With the program's id: also its settings and files under ~/.var/app.
    Remove { full_ref: String, user: bool, data: Option<String> },
    Update(Vec<(String, bool)>),
    /// The runtimes no program uses.
    Clean,
    AddRepo { name: String, file: Vec<u8> },
    RemoveRepo { name: String, user: bool },
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Progress {
    /// From 0 to 1.
    pub part: f32,
    pub line: String,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Stopped {
    /// The user pressed cancel.
    Cancelled,
    Failed(String),
}

impl From<String> for Stopped {
    fn from(s: String) -> Self {
        Self::Failed(s)
    }
}

fn stopped(e: &glib::Error, cancel: &Cancellable) -> Stopped {
    if cancel.is_cancelled() || e.matches(gio::IOErrorEnum::Cancelled) {
        Stopped::Cancelled
    } else {
        Stopped::Failed(say(e))
    }
}

/// Do it, and tell how it goes. Runs until it is finished.
pub fn run(job: &Job, cancel: &Cancellable, tell: impl Fn(Progress) + 'static) -> Result<(), Stopped> {
    let tell: Rc<dyn Fn(Progress)> = Rc::new(tell);
    match job {
        Job::Install { remote, full_ref } => {
            // For the whole computer, unless only the user has the source.
            let system = installation(false)?;
            let user = system.remote_by_name(remote, NONE).is_err();
            let inst = if user { installation(true)? } else { system };
            transaction(&inst, cancel, tell, Rules::default(), |t| t.add_install(remote, full_ref, &[]))
        }
        Job::InstallFile(data) => {
            let rules = Rules { new_repo: true, ..Rules::default() };
            let data = glib::Bytes::from(data);
            transaction(&installation(false)?, cancel, tell, rules, |t| t.add_install_flatpakref(&data))
        }
        Job::Remove { full_ref, user, data } => {
            transaction(&installation(*user)?, cancel, tell, Rules::default(), |t| t.add_uninstall(full_ref))?;
            if let Some(id) = data {
                remove_data(id)?;
            }
            Ok(())
        }
        Job::Update(refs) => {
            for user in [false, true] {
                let mine: Vec<&String> = refs.iter().filter(|r| r.1 == user).map(|r| &r.0).collect();
                if mine.is_empty() {
                    continue;
                }
                let rules = Rules { update: true, ..Rules::default() };
                transaction(&installation(user)?, cancel, tell.clone(), rules, |t| {
                    mine.iter().try_for_each(|r| t.add_update(r, &[], None))
                })?;
            }
            Ok(())
        }
        Job::Clean => {
            for (_, inst) in installations()? {
                let refs = inst.list_unused_refs(None, cancel.into()).map_err(|e| stopped(&e, cancel))?;
                if !refs.is_empty() {
                    transaction(&inst, cancel, tell.clone(), Rules::default(), |t| {
                        refs.iter().try_for_each(|r| t.add_uninstall(&full(r)))
                    })?;
                }
            }
            Ok(())
        }
        Job::AddRepo { name, file } => {
            let inst = installation(false)?;
            let remote = Remote::from_file(name, &glib::Bytes::from(file)).map_err(|e| stopped(&e, cancel))?;
            inst.add_remote(&remote, true, Some(cancel)).map_err(|e| stopped(&e, cancel))?;
            tell(Progress { part: 0.5, line: tr("Hämtar katalogen", "Fetching the catalogue").into() });
            inst.update_appstream_sync(name, None, Some(cancel)).map_err(|e| stopped(&e, cancel))
        }
        Job::RemoveRepo { name, user } => {
            let inst = installation(*user)?;
            inst.remove_remote(name, Some(cancel)).map_err(|e| match e.matches(libflatpak::Error::RemoteUsed) {
                true => Stopped::Failed(tr("Avinstallera först programmen som kommer därifrån.",
                                           "First uninstall the programs that come from it.").into()),
                false => stopped(&e, cancel),
            })
        }
    }
}

#[derive(Clone, Copy, Default)]
struct Rules {
    /// The user has agreed to a source that is not there yet.
    new_repo: bool,
    /// Go on with the next program when one fails, and follow a program that
    /// has changed its name.
    update: bool,
}

/// How far a transaction has come: each step by the size of its download.
#[derive(Default)]
struct Count {
    all: Cell<f64>,
    /// The bytes to download in all.
    bytes: Cell<u64>,
    before: Cell<f64>,
    bytes_before: Cell<u64>,
    now: RefCell<Option<(f64, u64)>>,
}

impl Count {
    fn plan(&self, ops: &[TransactionOperation]) {
        let bytes: u64 = ops.iter().map(to_fetch).sum();
        self.bytes.set(bytes);
        self.all.set(bytes as f64 + STEP * ops.len() as f64);
    }

    fn begin(&self, op_bytes: u64) {
        if let Some((weight, bytes)) = self.now.take() {
            self.before.set(self.before.get() + weight);
            self.bytes_before.set(self.bytes_before.get() + bytes);
        }
        self.now.replace(Some((op_bytes as f64 + STEP, op_bytes)));
    }

    /// `done` of this step, in percent, and how much of it has been fetched.
    fn at(&self, done: i32, fetched: u64) -> Progress {
        let (weight, bytes) = self.now.borrow().unwrap_or((STEP, 0));
        let part = (self.before.get() + weight * f64::from(done.clamp(0, 100)) / 100.0) / self.all.get().max(weight);
        let line = if bytes > 0 && done < 98 {
            let so_far = self.bytes_before.get() + fetched.min(bytes);
            format!("{} {} {}", size(so_far), tr("av", "of"), size(self.bytes.get()))
        } else {
            tr("Lägger på plats", "Putting in place").to_string()
        };
        Progress { part: part.min(1.0) as f32, line }
    }
}

fn transaction(
    inst: &Installation,
    cancel: &Cancellable,
    tell: Rc<dyn Fn(Progress)>,
    rules: Rules,
    fill: impl FnOnce(&Transaction) -> Result<(), glib::Error>,
) -> Result<(), Stopped> {
    let t = Transaction::for_installation(inst, Some(cancel)).map_err(|e| stopped(&e, cancel))?;
    // The runtime can be in the other installation.
    t.add_default_dependency_sources();
    fill(&t).map_err(|e| stopped(&e, cancel))?;

    let count = Rc::new(Count::default());
    let c = count.clone();
    t.connect_ready(move |t| {
        c.plan(&t.operations());
        true
    });
    t.connect_new_operation(move |_, op, progress| {
        count.begin(to_fetch(op));
        progress.set_update_frequency(200);
        tell(count.at(0, 0));
        let (count, tell) = (count.clone(), tell.clone());
        progress.connect_changed(move |p| tell(count.at(p.progress(), p.bytes_transferred())));
    });
    // These have no wrappers in the crate. The first source that has the
    // runtime will do, as in `flatpak --noninteractive`.
    t.connect_local("choose-remote-for-ref", false, |_| Some(0_i32.to_value()));
    t.connect_local("add-new-remote", false, move |_| Some(rules.new_repo.to_value()));
    let errors: Rc<RefCell<Vec<String>>> = Rc::default();
    let e = errors.clone();
    let stop = cancel.clone();
    t.connect_local("operation-error", false, move |v| {
        // 1: not fatal, a translation or such that could not be fetched.
        let harmless = v.get(3).and_then(|f| f.get::<i32>().ok()).is_some_and(|f| f & 1 == 1);
        if stop.is_cancelled() {
            return Some(false.to_value());
        }
        if !harmless && rules.update {
            let name = v.get(1).and_then(|o| o.get::<TransactionOperation>().ok()).and_then(|o| o.get_ref());
            let name = text(name);
            let name = name.split('/').nth(1).unwrap_or("?").to_string();
            let why = v.get(2).and_then(|e| e.get::<glib::Error>().ok()).map_or(String::new(), |e| say(&e));
            e.borrow_mut().push(format!("{name}: {why}"));
        }
        Some((harmless || rules.update).to_value())
    });
    if rules.update {
        t.connect_local("end-of-lifed-with-rebase", false, |v| Some(rebase(v).to_value()));
    }
    t.run(Some(cancel)).map_err(|e| stopped(&e, cancel))?;
    let errors = errors.take();
    if errors.is_empty() { Ok(()) } else { Err(Stopped::Failed(errors.join("\n"))) }
}

/// The program goes on under another name: install that, and move the settings.
fn rebase(v: &[glib::Value]) -> bool {
    let string = |i: usize| v.get(i).and_then(|s| s.get::<Option<String>>().ok().flatten());
    let (Some(t), Some(remote), Some(old), Some(new)) =
        (v.first().and_then(|t| t.get::<Transaction>().ok()), string(1), string(2), string(4))
    else {
        return false;
    };
    let ids: Vec<String> = v.get(5).and_then(|s| s.get().ok()).unwrap_or_default();
    let ids: Vec<&str> = ids.iter().map(String::as_str).collect();
    // Not in the crate either.
    let added = unsafe {
        let mut error = ptr::null_mut();
        let ids: Stash<'_, *mut *const std::ffi::c_char, _> = ids.as_slice().to_glib_none();
        let ok = libflatpak::ffi::flatpak_transaction_add_rebase(
            t.to_glib_none().0, remote.to_glib_none().0, new.to_glib_none().0, ptr::null_mut(), ids.0, &mut error);
        if !error.is_null() {
            drop::<glib::Error>(from_glib_full(error));
        }
        ok != glib::ffi::GFALSE
    };
    added && t.add_uninstall(&old).is_ok()
}

// --- files ------------------------------------------------------------------------

/// A Flatpak id, and nothing that is a path.
pub fn is_id(id: &str) -> bool {
    id.split('.').count() >= 2
        && id.split('.').all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-'))
}

fn data_folder(id: &str) -> Option<PathBuf> {
    let home = PathBuf::from(env::var_os("HOME")?);
    (is_id(id) && home.is_absolute()).then(|| home.join(".var/app").join(id))
}

pub fn has_data(id: &str) -> bool {
    data_folder(id).is_some_and(|d| d.is_dir())
}

fn remove_data(id: &str) -> Result<(), Stopped> {
    let Some(dir) = data_folder(id) else { return Ok(()) };
    // A link is not followed: only what is in the folder goes.
    match fs::symlink_metadata(&dir) {
        Ok(m) if m.is_dir() => fs::remove_dir_all(&dir).map_err(|e| Stopped::Failed(format!("{}: {e}", dir.display()))),
        _ => Ok(()),
    }
}

/// A .flatpakref or .flatpakrepo the user has opened.
#[derive(Debug, Clone, PartialEq)]
pub enum Opened {
    Program { id: String, title: String, url: String, data: Vec<u8> },
    Repo { name: String, title: String, url: String, data: Vec<u8> },
}

pub fn read_file(path: &Path) -> Result<Opened, String> {
    let too_large = fs::metadata(path).map_err(|e| format!("{}: {e}", path.display()))?.len() > 1_000_000;
    if too_large {
        return Err(tr("Filen är ingen Flatpak-fil.", "The file is not a Flatpak file.").into());
    }
    let data = fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    parse_file(data, path.file_stem().and_then(|s| s.to_str()).unwrap_or(""))
}

pub fn parse_file(data: Vec<u8>, stem: &str) -> Result<Opened, String> {
    let k = glib::KeyFile::new();
    let bad = || tr("Filen är ingen Flatpak-fil.", "The file is not a Flatpak file.").to_string();
    k.load_from_bytes(&glib::Bytes::from(&data), glib::KeyFileFlags::NONE).map_err(|_| bad())?;
    let get = |group: &str, key: &str| k.string(group, key).ok().map(|s| s.to_string()).filter(|s| !s.is_empty());
    let signed = |group: &str| {
        if get(group, "GPGKey").is_none() {
            return Err(tr("Källan är inte signerad, så den kan inte läggas till här.",
                          "The source is not signed, so it cannot be added here.").to_string());
        }
        Ok(())
    };
    if k.has_group("Flatpak Ref") {
        let g = "Flatpak Ref";
        let id = get(g, "Name").filter(|i| is_id(i)).ok_or_else(bad)?;
        let url = get(g, "Url").ok_or_else(bad)?;
        signed(g)?;
        return Ok(Opened::Program { title: get(g, "Title").unwrap_or_else(|| id.clone()), id, url, data });
    }
    if k.has_group("Flatpak Repo") {
        let g = "Flatpak Repo";
        let url = get(g, "Url").ok_or_else(bad)?;
        signed(g)?;
        let title = get(g, "Title").unwrap_or_else(|| stem.to_string());
        let name: String = stem.chars().filter(|c| c.is_ascii_alphanumeric() || "-_".contains(*c)).collect();
        let name = if name.is_empty() { "source".to_string() } else { name };
        return Ok(Opened::Repo { name, title, url, data });
    }
    Err(bad())
}

/// Start an installed program, and wait until it ends. An error is only one
/// if it came at once: what a program ends with later is its own business.
pub fn launch(i: &Installed) -> Result<(), String> {
    let start = Instant::now();
    let parts: Vec<&str> = i.full_ref.split('/').collect();
    let [_, id, arch, branch] = parts[..] else { return Err(i.full_ref.clone()) };
    let mut child = Command::new("flatpak")
        .args(["run", if i.user { "--user" } else { "--system" }])
        .arg(format!("--arch={arch}"))
        .arg(format!("--branch={branch}"))
        .arg(id)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|e| format!("flatpak: {e}"))?;
    match child.wait() {
        Ok(s) if !s.success() && start.elapsed() < Duration::from_secs(5) => Err(format!(
            "{} {}: flatpak run {id}",
            i.name,
            tr("gick inte att starta. Se varför i en terminal", "could not be started. See why in a terminal")
        )),
        _ => Ok(()),
    }
}

/// The ids of programs, without doubles, in the order of their names.
pub fn programs(installed: &[Installed]) -> Vec<&Installed> {
    let mut seen = HashSet::new();
    let mut all: Vec<&Installed> = installed.iter().filter(|i| i.app).collect();
    all.sort_by_key(|i| (i.name.to_lowercase(), i.user));
    all.retain(|i| seen.insert((&i.full_ref, i.user)));
    all
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_and_not_paths() {
        assert!(is_id("org.gimp.GIMP") && is_id("io.github.a-b_c.D") && is_id("com.x"));
        for bad in ["", "org", "..", "org..x", "../x.y", "a/b.c", "org.gimp.", "/etc.d", "a b.c"] {
            assert!(!is_id(bad), "{bad}");
        }
        assert!(data_folder("../../x").is_none());
    }

    #[test]
    fn opened_files() {
        let r = b"[Flatpak Ref]\nName=org.x.Y\nTitle=Y\nUrl=https://x.org/repo\nGPGKey=AAAA\n".to_vec();
        match parse_file(r.clone(), "y").unwrap() {
            Opened::Program { id, title, url, data } => {
                assert_eq!((id.as_str(), title.as_str(), url.as_str(), data), ("org.x.Y", "Y", "https://x.org/repo", r));
            }
            o => panic!("{o:?}"),
        }
        let r = b"[Flatpak Repo]\nTitle=My source\nUrl=https://x.org/repo\nGPGKey=AAAA\n".to_vec();
        assert!(matches!(parse_file(r, "my/ source").unwrap(), Opened::Repo { name, .. } if name == "mysource"));
        // Without a signature, with a path for a name, and something else.
        assert!(parse_file(b"[Flatpak Repo]\nUrl=https://x.org/\n".to_vec(), "x").is_err());
        assert!(parse_file(b"[Flatpak Ref]\nName=../x\nUrl=https://x\nGPGKey=A\n".to_vec(), "x").is_err());
        assert!(parse_file(b"hello".to_vec(), "x").is_err());
    }

    #[test]
    fn the_nvidia_part() {
        let i = |id: &str| Installed { id: id.into(), ..Default::default() };
        let have = [i("org.freedesktop.Platform.GL.default"), i("org.freedesktop.Platform.GL.nvidia-610-1-2")];
        assert_eq!(nvidia_missing(&have, Some("620.73.04\n")).as_deref(), Some("620.73.04"));
        assert_eq!(nvidia_missing(&have, Some("610.1.2")), None);
        assert_eq!(nvidia_missing(&have, None), None);
        // Nothing installed that draws anything.
        assert_eq!(nvidia_missing(&[], Some("620.73.04")), None);
    }

    #[test]
    fn progress_by_size() {
        let c = Count::default();
        c.all.set(100e6 + 2.0 * STEP);
        c.bytes.set(100_000_000);
        c.begin(75_000_000);
        assert_eq!(c.at(0, 0).part, 0.0);
        let half = c.at(50, 37_000_000);
        assert!((half.part - 0.3657).abs() < 0.001, "{half:?}");
        assert!(half.line.starts_with("37 MB"));
        c.begin(25_000_000);
        assert!(c.at(0, 5_000_000).line.starts_with("80 MB"));
        assert_eq!(c.at(100, 25_000_000).part, 1.0);
        // More steps than were planned never go past the end.
        c.begin(0);
        assert_eq!(c.at(100, 0).part, 1.0);
    }
}
