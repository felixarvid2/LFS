//! Starts programs. Each gets a systemd unit of its own in app.slice, as when
//! COSMIC's own components start them, so that it outlives the launcher and
//! systemd-oomd can tell them apart (docs/minne.md).

use std::{env, process::Command, sync::Arc};

use cosmic::desktop::fde::DesktopEntry;
use cosmic_launch::{CustomExecutable, EntryLauncher, gpu};
use tokio::sync::OnceCell;

use crate::{search::Power, words::tr};

/// The terminals `ai`'s other callers use (agent/src/ai_agent/launcher_plugin.py), in the same order.
const TERMINALS: [&str; 6] = ["ai-terminal -e", "cosmic-term -e", "foot", "alacritty -e", "kitty", "xterm -e"];

async fn bus() -> Result<&'static zbus::Connection, String> {
    static BUS: OnceCell<zbus::Connection> = OnceCell::const_new();
    BUS.get_or_try_init(zbus::Connection::session).await.map_err(|e| e.to_string())
}

/// The graphics cards, if there is more than one (switcheroo-control).
pub async fn gpus() -> Arc<[gpu::Descriptor]> {
    static GPUS: OnceCell<Arc<[gpu::Descriptor]>> = OnceCell::const_new();
    GPUS.get_or_init(|| async {
        let Ok(system) = zbus::Connection::system().await else { return Arc::from([]) };
        gpu::enumerate(&system).await.map(|g| g.collect()).unwrap_or_else(|| Arc::from([]))
    })
    .await
    .clone()
}

/// So that the new window may take the focus.
fn vars(token: Option<String>) -> Vec<(String, String)> {
    let Some(token) = token else { return Vec::new() };
    vec![("XDG_ACTIVATION_TOKEN".into(), token.clone()), ("DESKTOP_STARTUP_ID".into(), token)]
}

pub async fn program(
    entry: Arc<DesktopEntry>, locales: Arc<[String]>, action: Option<String>, other_gpu: bool, token: Option<String>,
) -> Result<(), String> {
    // "other" than what the program asks for itself.
    let prefer = match entry.prefers_non_default_gpu() != other_gpu {
        true => gpu::Preference::NonDefault,
        false => gpu::Preference::Default,
    };
    let what = EntryLauncher::new(entry, locales);
    cosmic_launch::spawn(bus().await?, &what, action.as_deref(), &gpus().await, Some(prefer), vars(token), &[] as &[&str])
        .await
        .map_err(|e| e.to_string())
}

/// A command where %f stands for one argument, whatever characters it has.
async fn command(name: &str, exec: String, argument: &str, token: Option<String>) -> Result<(), String> {
    let home = env::var("HOME").unwrap_or_else(|_| "/".into());
    let what = CustomExecutable::new(name.into(), exec).working_dir(home);
    let bus = bus().await?;
    // systemd puts variables into a unit's command, also here: a question
    // about $PATH would arrive without the word.
    let argument = if systemd(bus).await { argument.replace('$', "$$") } else { argument.to_string() };
    cosmic_launch::spawn(bus, &what, None, &[], None, vars(token), &[argument]).await.map_err(|e| e.to_string())
}

async fn systemd(bus: &zbus::Connection) -> bool {
    let reply = bus
        .call_method(Some("org.freedesktop.DBus"), "/org/freedesktop/DBus", Some("org.freedesktop.DBus"), "NameHasOwner",
                     &"org.freedesktop.systemd1")
        .await;
    reply.is_ok_and(|r| r.body().deserialize().unwrap_or(false))
}

/// A file, a folder or a web address.
pub async fn open(what: String, token: Option<String>) -> Result<(), String> {
    command("xdg-open", "xdg-open %f".into(), &what, token).await
}

fn terminal() -> Result<String, String> {
    if let Ok(own) = env::var("AI_TERMINAL")
        && !own.trim().is_empty()
    {
        return Ok(own);
    }
    let dirs = env::var_os("PATH").unwrap_or_default();
    TERMINALS
        .iter()
        .find(|t| env::split_paths(&dirs).any(|d| d.join(t.split(' ').next().unwrap_or(t)).is_file()))
        .map(|t| t.to_string())
        .ok_or_else(|| tr("Hittar ingen terminal", "Found no terminal").to_string())
}

pub async fn ask_in_terminal(question: String, token: Option<String>) -> Result<(), String> {
    command("ai", format!("{} ai -i -- %f", terminal()?), &question, token).await
}

/// The command as in a shell, and the shell stays so that the answer can be read.
pub async fn in_terminal(run: String, token: Option<String>) -> Result<(), String> {
    let run = format!("{run}\nexec bash");
    command("terminal", format!("{} bash -c %f", terminal()?), &run, token).await
}

/// cosmic-osd asks before it logs out, restarts and shuts down.
pub async fn power(what: Power) -> Result<(), String> {
    let exec = match what {
        Power::Lock => "loginctl lock-session",
        Power::Suspend => "systemctl suspend",
        Power::LogOut => "cosmic-osd log-out",
        Power::Restart => "cosmic-osd restart",
        Power::ShutDown => "cosmic-osd shutdown",
    };
    // Not in a unit of its own: loginctl then would not know which session.
    run(exec.split(' ').collect())
}

fn run(argv: Vec<&str>) -> Result<(), String> {
    use std::{os::unix::process::CommandExt, process::Stdio};
    let mut child = Command::new(argv[0])
        .args(&argv[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|e| format!("{}: {e}", argv[0]))?;
    // Take care of its exit, so that it does not stay as a zombie.
    std::thread::spawn(move || child.wait());
    Ok(())
}

pub fn notify(title: &str, body: &str) {
    let _ = run(vec!["notify-send", "--app-name=AI", "--icon=lfs.ainative.Launcher", title, body]);
}
