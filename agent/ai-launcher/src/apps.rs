//! The programs that are installed, and the pages of COSMIC's settings: both
//! are .desktop files.

use std::{
    collections::HashSet,
    env,
    sync::Arc,
};

use cosmic::desktop::fde::{self, DesktopEntry};

use crate::rank::{Found, fold};

#[derive(Debug, Clone)]
pub struct App {
    pub id: String,
    pub name: String,
    pub about: String,
    pub icon: String,
    /// The page's name in `cosmic-settings PAGE`, if it is one.
    pub page: Option<String>,
    /// What else it can do: id and name ("New private window").
    pub actions: Vec<(String, String)>,
    pub entry: Arc<DesktopEntry>,
    pub found: Found,
}

/// Everything that can be started, and every entry to know windows by.
#[derive(Debug, Default)]
pub struct Apps {
    pub list: Vec<Arc<App>>,
    pub locales: Arc<[String]>,
    all: Vec<Arc<DesktopEntry>>,
    /// Names that programs have as they are.
    taken: HashSet<String>,
}

/// More words that people use for a page than its own keywords.
fn also_called(page: &str) -> &'static [&'static str] {
    match page {
        "displays" => &["bildskärm", "monitor", "upplösning", "skala", "hertz", "resolution", "scale", "refresh rate"],
        "wireless" => &["internet", "trådlöst", "wlan", "nät", "network", "wireless"],
        "wired" => &["ethernet", "internet", "kabel", "cable"],
        "sound" => &["volym", "högtalare", "hörlurar", "mikrofon", "volume", "speaker", "headphones", "microphone"],
        "power" => &["energi", "strömsparläge", "laddning", "viloläge", "energy", "battery", "charge", "suspend"],
        "bluetooth" => &["hörlurar", "headphones", "trådlöst"],
        "keyboard" => &["layout", "språk", "genväg", "kortkommando", "shortcut", "keys"],
        "mouse" => &["pekare", "markör", "pointer", "cursor", "scroll"],
        "touchpad" => &["styrplatta", "musplatta", "gester", "gestures"],
        "appearance" => &["mörkt läge", "ljust läge", "dark mode", "light mode", "theme", "utseende"],
        "wallpaper" => &["skrivbordsbild", "background"],
        "notifications" => &["notiser", "stör ej", "do not disturb"],
        "startup-apps" => &["autostart", "starta automatiskt"],
        "default-apps" => &["standardprogram", "webbläsare", "browser"],
        "date-time" | "time" => &["klocka", "tidszon", "clock"],
        "region-language" => &["locale", "land", "country"],
        "users" => &["lösenord", "password", "konto", "account"],
        "about" => &["version", "minne", "processor", "memory", "hardware", "maskinvara"],
        "workspaces" => &["virtuella skrivbord", "virtual desktops"],
        "vpn" => &["wireguard", "tunnel"],
        _ => &[],
    }
}

/// "COSMIC Filer" is called Filer here, unless another program has that name.
fn short<'a>(name: &'a str, taken: &HashSet<String>) -> &'a str {
    let name = name.trim();
    name.strip_prefix("COSMIC ").filter(|n| !taken.contains(*n)).unwrap_or(name)
}

fn page(entry: &DesktopEntry) -> Option<String> {
    let mut words = entry.exec()?.split_whitespace();
    let program = words.next()?.rsplit('/').next()?;
    (program == "cosmic-settings").then(|| words.next()).flatten().map(str::to_string)
}

/// Whether it belongs on this desktop.
fn here(entry: &DesktopEntry, desktops: &[String]) -> bool {
    let on = |list: Vec<&str>| list.iter().any(|d| desktops.iter().any(|h| h.eq_ignore_ascii_case(d)));
    entry.only_show_in().is_none_or(|l| l.iter().all(|d| d.is_empty()) || on(l)) && !entry.not_show_in().is_some_and(on)
}

fn installed(program: &str) -> bool {
    if program.contains('/') {
        return std::path::Path::new(program).exists();
    }
    env::var_os("PATH").is_some_and(|dirs| env::split_paths(&dirs).any(|d| d.join(program).is_file()))
}

impl Apps {
    pub fn load() -> Self {
        let locales = fde::get_languages_from_env();
        let entries: Vec<DesktopEntry> = fde::Iter::new(fde::default_paths())
            .filter_map(|path| DesktopEntry::from_path(path, Some(&locales)).ok())
            .collect();
        let desktops = fde::current_desktop().unwrap_or_default();
        Self::from(entries.into_iter(), locales, &desktops)
    }

    /// The first with a name counts: a user's own comes before the system's.
    fn from(entries: impl Iterator<Item = DesktopEntry>, locales: Vec<String>, desktops: &[String]) -> Self {
        let mut apps = Self { locales: locales.into(), ..Self::default() };
        let mut seen = HashSet::new();
        for entry in entries {
            if !seen.insert(entry.appid.clone()) || entry.hidden() || entry.type_() != Some("Application") {
                continue;
            }
            if !entry.no_display() && let Some(name) = entry.name(&apps.locales) {
                apps.taken.insert(name.trim().to_string());
            }
            apps.all.push(Arc::new(entry));
        }
        for entry in apps.all.clone() {
            let page = page(&entry);
            if (entry.no_display() && page.is_none())
                || !here(&entry, desktops)
                || entry.exec().is_none_or(str::is_empty)
                || entry.try_exec().is_some_and(|p| !p.is_empty() && !installed(p))
            {
                continue;
            }
            apps.list.push(Arc::new(App::new(entry, page, &apps.locales, &apps.taken)));
        }
        apps.list.sort_by_cached_key(|a| fold(&a.name));
        apps
    }

    pub fn get(&self, id: &str) -> Option<&Arc<App>> {
        self.list.iter().find(|a| a.id == id)
    }

    /// The name and the icon of the program a window belongs to.
    pub fn of_window(&self, app_id: &str) -> (String, String) {
        let same = |a: &str| a.eq_ignore_ascii_case(app_id);
        let entry = self
            .all
            .iter()
            .find(|e| same(&e.appid))
            .or_else(|| self.all.iter().find(|e| e.startup_wm_class().is_some_and(same)))
            // "org.gimp.GIMP" by "gimp", and the other way round.
            .or_else(|| self.all.iter().find(|e| e.appid.rsplit('.').next().is_some_and(same)))
            .or_else(|| {
                let last = app_id.rsplit('.').next()?;
                self.all.iter().find(|e| e.appid.eq_ignore_ascii_case(last))
            })
            .or_else(|| {
                self.all.iter().find(|e| {
                    let program = e.exec().and_then(|x| x.split_whitespace().next());
                    program.and_then(|p| p.rsplit('/').next()).is_some_and(same)
                })
            });
        match entry {
            Some(e) => (
                e.name(&self.locales).map_or_else(|| app_id.to_string(), |n| short(&n, &self.taken).to_string()),
                e.icon().unwrap_or(app_id).to_string(),
            ),
            None => (app_id.rsplit('.').next().unwrap_or(app_id).to_string(), app_id.to_string()),
        }
    }
}

impl App {
    fn new(entry: Arc<DesktopEntry>, page: Option<String>, locales: &[String], taken: &HashSet<String>) -> Self {
        let id = entry.appid.clone();
        let full = entry.name(locales).map_or_else(|| id.clone(), |n| n.trim().to_string());
        let name = short(&full, taken).to_string();
        let generic = entry.generic_name(locales).unwrap_or_default().trim().to_string();
        let comment = entry.comment(locales).unwrap_or_default().trim().to_string();
        let mut also: Vec<String> = vec![fold(&generic), fold(&full)];
        // In English too: "files" finds Filer, "settings" finds Inställningar.
        also.extend(entry.desktop_entry("Name").map(fold));
        // Not what every one of COSMIC's own has.
        let keywords = entry.keywords(locales).unwrap_or_default();
        also.extend(keywords.iter().map(|k| fold(k.trim())).filter(|k| k != "cosmic"));
        let program = entry.exec().and_then(|e| e.split_whitespace().next()).and_then(|p| p.rsplit('/').next());
        if let Some(page) = &page {
            also.extend(also_called(page).iter().map(|w| fold(w)));
        } else if let Some(p) = program.filter(|p| !["flatpak", "env", "sh", "bash", "python3"].contains(p)) {
            also.push(fold(p));
        }
        also.retain(|a| !a.is_empty());
        also.sort();
        also.dedup();
        let actions = entry
            .actions()
            .unwrap_or_default()
            .into_iter()
            .filter(|a| !a.is_empty() && entry.action_exec(a).is_some())
            .filter_map(|a| Some((a.to_string(), entry.action_name(a, locales)?.into_owned())))
            .collect();
        Self {
            found: Found { name: fold(&name), also, about: fold(&comment) },
            about: if comment.is_empty() || comment.chars().count() > 90 && !generic.is_empty() { generic } else { comment },
            icon: entry.icon().unwrap_or("application-x-executable").to_string(),
            id,
            name,
            page,
            actions,
            entry,
        }
    }
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::rank::words;

    pub fn apps(files: &[(&str, &str)]) -> Apps {
        let locales = vec!["sv_SE".to_string()];
        let entries = files.iter().map(|(id, text)| {
            // The reader wants every key without a language too.
            let text = format!("[Desktop Entry]\nType=Application\nComment=\nKeywords=\n{text}\n");
            DesktopEntry::from_str(format!("/x/{id}.desktop"), &text, Some(&["sv_SE"])).unwrap()
        });
        Apps::from(entries, locales, &["cosmic".to_string()])
    }

    #[test]
    fn which_are_shown() {
        let a = apps(&[
            ("a", "Name=Files\nName[sv]=Filer\nExec=files %U\nKeywords=Folder;\nKeywords[sv]=Mapp;Katalog;"),
            ("a", "Name=The system's own\nExec=files"),
            ("b", "Name=Hidden\nExec=x\nHidden=true"),
            ("c", "Name=Not listed\nExec=x\nNoDisplay=true"),
            ("d", "Name=GNOME only\nExec=x\nOnlyShowIn=GNOME;"),
            ("e", "Name=Not here\nExec=x\nNotShowIn=COSMIC;"),
            ("f", "Name=Gone\nExec=x\nTryExec=/no/such/program"),
            ("g", "Name=Displays\nName[sv]=Skärmar\nExec=cosmic-settings displays\nNoDisplay=true\nOnlyShowIn=COSMIC\nKeywords[sv]=COSMIC;Skärm;"),
        ]);
        assert_eq!(a.list.iter().map(|a| a.name.as_str()).collect::<Vec<_>>(), ["Filer", "Skärmar"]);
        assert_eq!(a.list[1].page.as_deref(), Some("displays"));
        assert_eq!(a.list[0].page, None);
        let hit = |i: usize, q: &str| a.list[i].found.score(&words(q)).is_some();
        assert!(hit(0, "katalog") && hit(0, "files") && hit(0, "filer"));
        assert!(hit(1, "upplösning") && hit(1, "skarm") && !hit(1, "cosmic"));
    }

    #[test]
    fn cosmic_only_where_it_tells_them_apart() {
        let a = apps(&[
            ("com.system76.CosmicTerm", "Name=COSMIC Terminal\nExec=cosmic-term"),
            ("com.system76.CosmicFiles", "Name=COSMIC Files\nExec=cosmic-files"),
            ("lfs.ainative.Terminal", "Name=Terminal\nExec=ai-terminal"),
        ]);
        assert_eq!(a.list.iter().map(|a| a.name.as_str()).collect::<Vec<_>>(), ["COSMIC Terminal", "Files", "Terminal"]);
        assert_eq!(a.of_window("com.system76.CosmicTerm").0, "COSMIC Terminal");
    }

    #[test]
    fn windows_get_their_program() {
        let a = apps(&[
            ("org.gimp.GIMP", "Name=GIMP\nExec=gimp\nIcon=gimp-icon"),
            ("code", "Name=Code\nExec=/opt/code/bin/code-oss %F\nStartupWMClass=Code - OSS\nIcon=code"),
        ]);
        assert_eq!(a.of_window("org.gimp.gimp"), ("GIMP".into(), "gimp-icon".into()));
        assert_eq!(a.of_window("gimp").0, "GIMP");
        assert_eq!(a.of_window("Code - OSS").0, "Code");
        assert_eq!(a.of_window("code-oss").0, "Code");
        assert_eq!(a.of_window("org.x.Unknown"), ("Unknown".into(), "org.x.Unknown".into()));
    }

    #[test]
    fn actions() {
        let a = apps(&[("w", "Name=W\nExec=w\nActions=new;bad;\n[Desktop Action new]\nName=New window\nName[sv]=Nytt fönster\nExec=w --new\n[Desktop Action bad]\nName=No command")]);
        assert_eq!(a.list[0].actions, [("new".to_string(), "Nytt fönster".to_string())]);
    }
}
