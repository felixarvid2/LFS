//! What a program may reach outside its sandbox, in plain words. Read from
//! the metadata Flatpak enforces, not from what the program says of itself.

use std::collections::HashMap;

use crate::words::tr;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Reach {
    /// Practically outside the sandbox.
    Wide,
    /// Something of the user's.
    Some,
    /// Ordinary for a program with a window.
    Little,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Access {
    pub reach: Reach,
    pub what: String,
    pub why: String,
}

/// The [Context] and the bus names of a Flatpak metadata file.
fn sections(metadata: &str) -> HashMap<&str, HashMap<&str, &str>> {
    let mut all: HashMap<&str, HashMap<&str, &str>> = HashMap::new();
    let mut now = "";
    for line in metadata.lines() {
        let line = line.trim();
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            now = name;
        } else if let Some((k, v)) = line.split_once('=') {
            all.entry(now).or_default().insert(k.trim(), v.trim());
        }
    }
    all
}

/// Is the add-on made for this version of the program? The catalogue also
/// lists those for older ones: the metadata says which branches it loads.
pub fn takes(metadata: &str, branch: &str, addon: &str) -> bool {
    let mut parts = addon.split('/').skip(1);
    let (Some(id), _, Some(addon_branch)) = (parts.next(), parts.next(), parts.next()) else { return false };
    sections(metadata).iter().any(|(name, keys)| {
        let Some(point) = name.strip_prefix("Extension ") else { return false };
        let below = keys.get("subdirectories") == Some(&"true")
            && id.strip_prefix(point).is_some_and(|rest| rest.starts_with('.'));
        let wanted = keys.get("versions").or(keys.get("version")).unwrap_or(&branch);
        (id == point || below) && wanted.split(';').any(|v| v.trim() == addon_branch)
    })
}

/// The widest first. Empty for a program that reaches nothing.
pub fn read(metadata: &str) -> Vec<Access> {
    let all = sections(metadata);
    let list = |key: &str| -> Vec<&str> {
        all.get("Context")
            .and_then(|c| c.get(key))
            .map(|v| v.split(';').map(str::trim).filter(|v| !v.is_empty() && !v.starts_with('!')).collect())
            .unwrap_or_default()
    };
    let talks = |bus: &str, name: &str| {
        all.get(bus).and_then(|b| b.get(name)).is_some_and(|v| *v == "talk" || *v == "own")
    };
    let mut out = Vec::new();
    let mut add = |reach, what: &str, why: &str| {
        out.push(Access { reach, what: what.to_string(), why: why.to_string() });
    };

    if talks("Session Bus Policy", "org.freedesktop.Flatpak") {
        add(Reach::Wide, tr("Kör kommandon utanför sandlådan", "Runs commands outside the sandbox"),
            tr("Programmet kan göra allt som du kan göra.", "The program can do everything that you can."));
    }
    files(&list("filesystems"), &mut add);
    let sockets = list("sockets");
    if sockets.contains(&"session-bus") || sockets.contains(&"system-bus") {
        add(Reach::Wide, tr("Talar fritt med andra program", "Talks freely to other programs"),
            tr("Det når alla tjänster på D-Bus.", "It reaches every service on D-Bus."));
    }
    let devices = list("devices");
    if devices.contains(&"all") {
        add(Reach::Some, tr("Alla enheter", "All devices"),
            tr("Kamera, USB-enheter och handkontroller.", "Cameras, USB devices and game controllers."));
    } else if devices.contains(&"input") {
        add(Reach::Some, tr("Handkontroller och andra inmatningsenheter", "Game controllers and other input devices"), "");
    }
    if sockets.contains(&"x11") && !sockets.contains(&"fallback-x11") && !sockets.contains(&"wayland") {
        add(Reach::Some, tr("Äldre fönsterteknik (X11)", "Older window technology (X11)"),
            tr("Det kan se andra X11-programs fönster och tangenttryckningar.",
               "It can see the windows and key presses of other X11 programs."));
    }
    for (name, what) in [("ssh-auth", tr("Dina SSH-nycklar", "Your SSH keys")),
                         ("gpg-agent", tr("Dina GPG-nycklar", "Your GPG keys")),
                         ("pcsc", tr("Smartkort", "Smart cards"))] {
        if sockets.contains(&name) {
            add(Reach::Some, what, "");
        }
    }
    if talks("Session Bus Policy", "org.freedesktop.secrets") {
        add(Reach::Some, tr("Nyckelringen", "The keyring"),
            tr("Där sparade lösenord finns.", "Where saved passwords are."));
    }
    if sockets.contains(&"pulseaudio") {
        add(Reach::Little, tr("Ljud och mikrofon", "Sound and microphone"), "");
    }
    if list("shared").contains(&"network") {
        add(Reach::Little, tr("Nätet", "The network"), "");
    }
    if sockets.contains(&"cups") {
        add(Reach::Little, tr("Skrivare", "Printers"), "");
    }
    out.sort_by_key(|a| a.reach);
    out
}

fn files(list: &[&str], add: &mut impl FnMut(Reach, &str, &str)) {
    let mut folders: Vec<String> = Vec::new();
    // The widest of host, home and the system's files says enough.
    let mut wide = 0;
    for entry in list {
        let (path, mode) = entry.split_once(':').unwrap_or((entry, "rw"));
        let write = mode != "ro";
        let folder = match path {
            "host" | "/" | "home" | "~" | "~/" => {
                wide = wide.max(if write { 2 } else { 1 });
                continue;
            }
            p if p.starts_with("xdg-run") || p.starts_with("/run") || p.starts_with("/tmp") => continue,
            // Settings of the desktop: colours, fonts.
            p if p.starts_with("xdg-config") || p.starts_with("~/.config") || p.starts_with("xdg-cache") => continue,
            "host-os" | "host-etc" => tr("Systemets filer", "The system's files").to_string(),
            "xdg-download" => tr("Hämtade filer", "Downloads").to_string(),
            "xdg-documents" => tr("Dokument", "Documents").to_string(),
            "xdg-music" => tr("Musik", "Music").to_string(),
            "xdg-pictures" => tr("Bilder", "Pictures").to_string(),
            "xdg-videos" => tr("Video", "Videos").to_string(),
            "xdg-desktop" => tr("Skrivbordet", "The desktop").to_string(),
            "/media" | "/run/media" | "/mnt" => tr("Andra diskar", "Other disks").to_string(),
            p => p.to_string(),
        };
        if !folders.contains(&folder) {
            folders.push(folder);
        }
    }
    match wide {
        2 => add(Reach::Wide, tr("Alla dina filer", "All your files"),
                 tr("Det kan läsa, ändra och ta bort dem.", "It can read, change and delete them.")),
        1 => add(Reach::Wide, tr("Alla dina filer, utan att ändra dem", "All your files, without changing them"),
                 tr("Det kan läsa dem.", "It can read them.")),
        _ if !folders.is_empty() => {
            add(Reach::Some, tr("Vissa mappar", "Some folders"), &folders.join(", "));
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reach(m: &str) -> Vec<Reach> {
        read(m).into_iter().map(|a| a.reach).collect()
    }

    #[test]
    fn nothing_and_everything() {
        assert!(read("").is_empty());
        assert!(read("[Context]\nsockets=wayland;fallback-x11;\nshared=ipc;\n").is_empty());
        let m = "[Context]\nfilesystems=home;xdg-download;\nshared=network;\n[Session Bus Policy]\norg.freedesktop.Flatpak=talk\n";
        assert_eq!(reach(m), [Reach::Wide, Reach::Wide, Reach::Little]);
    }

    #[test]
    fn addons_for_the_right_version() {
        let m = "[Application]\nname=a.b\n[Extension a.b.Plugin]\nsubdirectories=true\nversions=3;25.08\n[Extension a.b.Manual]\ndirectory=x\n";
        let takes = |r: &str| takes(m, "stable", r);
        assert!(takes("runtime/a.b.Plugin.X/x86_64/3") && takes("runtime/a.b.Plugin.X/x86_64/25.08"));
        assert!(!takes("runtime/a.b.Plugin.X/x86_64/2") && !takes("runtime/a.b.Pluginer/x86_64/3"));
        // Without a version it is the program's own branch.
        assert!(takes("runtime/a.b.Manual/x86_64/stable") && !takes("runtime/a.b.Manual/x86_64/beta"));
        assert!(!takes("runtime/a.b.Manual.X/x86_64/stable") && !takes("nonsense"));
    }

    #[test]
    fn some_folders() {
        let a = read("[Context]\nfilesystems=xdg-config/gtk-3.0:ro;xdg-download;/run/udev:ro;xdg-run/x:ro;~/Games;!host;\n");
        assert_eq!(a.len(), 1);
        assert_eq!(a[0].reach, Reach::Some);
        assert!(a[0].why.contains("~/Games") && a[0].why.contains(", "));
        // Reading only is still all the files.
        assert_eq!(reach("[Context]\nfilesystems=host:ro\n"), [Reach::Wide]);
    }

    #[test]
    fn old_windows_only_without_wayland() {
        assert_eq!(reach("[Context]\nsockets=x11;\n"), [Reach::Some]);
        assert!(reach("[Context]\nsockets=x11;wayland;\n").is_empty());
        assert_eq!(reach("[Context]\ndevices=all;\nsockets=pulseaudio;ssh-auth;\n"), [Reach::Some, Reach::Some, Reach::Little]);
        // A name that is only seen gives nothing.
        assert!(reach("[Session Bus Policy]\norg.freedesktop.Flatpak=see\n").is_empty());
    }
}
