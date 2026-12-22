//! The user's files and folders by name. The names are read into memory when
//! the launcher starts and again when it opens and they are old; searching
//! them then takes about a millisecond. Nothing is written to the disk.

use std::{
    collections::HashSet,
    env, fs,
    os::unix::ffi::OsStringExt,
    path::{Path, PathBuf},
    time::{Duration, Instant, SystemTime},
};

use memchr::memmem;

use crate::rank::{fold, fold_into, part};

/// Enough for a large home; about 30 MB.
const MOST: usize = 400_000;
/// So many of the best are asked when they were changed.
const CLOSER: usize = 60;
pub const FRESH: Duration = Duration::from_secs(120);

/// Every name folded, one per line, and what they are.
#[derive(Debug, Default)]
pub struct Index {
    names: String,
    /// Where each name begins, and which folder it is in.
    entries: Vec<Entry>,
    folders: Vec<PathBuf>,
    pub read: Option<Instant>,
}

#[derive(Debug)]
struct Entry {
    at: u32,
    folder: u32,
    dir: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct File {
    pub path: PathBuf,
    pub dir: bool,
    pub score: u32,
}

pub fn home() -> PathBuf {
    env::var_os("HOME").map_or_else(|| PathBuf::from("/"), PathBuf::from)
}

/// Folders in the home that are another computer's or a program's own: a
/// search must not wait for a network.
fn far_away(mounts: &str) -> HashSet<PathBuf> {
    mounts
        .lines()
        .filter_map(|line| {
            let (head, tail) = line.split_once(" - ")?;
            let kind = tail.split(' ').next()?;
            let far = ["nfs", "cifs", "smb", "9p", "autofs", "ceph", "afs", "fuse"].iter().any(|k| kind.starts_with(k));
            Some(PathBuf::from(unescape(head.split(' ').nth(4)?))).filter(|_| far)
        })
        .collect()
}

/// mountinfo writes a space as \040.
fn unescape(text: &str) -> String {
    text.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
}

/// What programs make and nobody looks for.
fn made_by_programs(dir: &Path, name: &str) -> bool {
    matches!(name, "node_modules" | "__pycache__" | "lost+found")
        || dir.join("CACHEDIR.TAG").exists()
        || dir.join("pyvenv.cfg").exists()
}

impl Index {
    pub fn read(root: &Path) -> Self {
        let far = far_away(&fs::read_to_string("/proc/self/mountinfo").unwrap_or_default());
        Self::walk(root, &far, MOST)
    }

    fn walk(root: &Path, far: &HashSet<PathBuf>, most: usize) -> Self {
        let mut index = Self { read: Some(Instant::now()), ..Self::default() };
        // The nearest folders first, so that a full index has lost the deepest.
        let mut waiting = std::collections::VecDeque::from([root.to_path_buf()]);
        while let Some(folder) = waiting.pop_front() {
            let Ok(entries) = fs::read_dir(&folder) else { continue };
            let number = index.folders.len() as u32;
            for e in entries.flatten() {
                if index.entries.len() >= most {
                    index.folders.push(folder);
                    return index;
                }
                let name = e.file_name();
                // A name that is not text cannot be typed either.
                let Some(name) = name.to_str().filter(|n| !n.starts_with('.') && !n.contains('\n')) else { continue };
                let Ok(kind) = e.file_type() else { continue };
                let dir = kind.is_dir();
                if dir {
                    let path = e.path();
                    if far.contains(&path) || made_by_programs(&path, name) {
                        continue;
                    }
                    waiting.push_back(path);
                }
                index.entries.push(Entry { at: index.names.len() as u32, folder: number, dir });
                fold_into(name, &mut index.names);
                // The name itself too: folding cannot be undone.
                index.names.push('\0');
                index.names.push_str(name);
                index.names.push('\n');
            }
            index.folders.push(folder);
        }
        index.names.shrink_to_fit();
        index.entries.shrink_to_fit();
        index
    }

    pub fn is_old(&self) -> bool {
        self.read.is_none_or(|r| r.elapsed() > FRESH)
    }

    /// The name of an entry: folded and as it is.
    fn name(&self, e: &Entry) -> (&str, &str) {
        let line = self.names[e.at as usize..].split('\n').next().unwrap_or_default();
        line.split_once('\0').unwrap_or((line, line))
    }

    /// The best files for these words. The longest word has to be in the name,
    /// the others may be in the folders above it.
    pub fn search(&self, words: &[String], recent: &[PathBuf], most: usize) -> Vec<File> {
        let Some(longest) = words.iter().max_by_key(|w| w.len()).filter(|w| w.len() >= 2) else { return Vec::new() };
        let home = home();
        let mut hits: Vec<(u32, usize)> = Vec::new();
        let mut last = usize::MAX;
        for at in memmem::find_iter(self.names.as_bytes(), longest.as_bytes()) {
            let i = self.entries.partition_point(|e| e.at as usize <= at) - 1;
            if i == last {
                continue;
            }
            last = i;
            let e = &self.entries[i];
            let (name, _) = self.name(e);
            // Found in the part that is not folded.
            if at >= e.at as usize + name.len() {
                continue;
            }
            let folder = &self.folders[e.folder as usize];
            let mut above = None;
            let mut sum = 0;
            for w in words {
                let fits = part(w, name).map(|s| s * 7 / 10).or_else(|| {
                    let above = above.get_or_insert_with(|| {
                        fold(&folder.strip_prefix(&home).unwrap_or(folder).to_string_lossy())
                    });
                    part(w, above).map(|s| s * 3 / 10)
                });
                match fits {
                    Some(s) => sum += s,
                    None => {
                        sum = 0;
                        break;
                    }
                }
            }
            if sum > 0 {
                let deep = folder.components().count().saturating_sub(home.components().count()).min(10) as u32;
                hits.push(((sum / words.len() as u32).saturating_sub(deep).max(1), i));
            }
        }
        // Shorter names first among equals: "rapport.odt" before "rapport (kopia 3).odt".
        let better = |a: &(u32, usize), b: &(u32, usize)| {
            b.0.cmp(&a.0).then_with(|| {
                let len = |i: usize| self.name(&self.entries[i]).0.len();
                len(a.1).cmp(&len(b.1))
            })
        };
        if hits.len() > CLOSER {
            hits.select_nth_unstable_by(CLOSER, better);
            hits.truncate(CLOSER);
        }
        let now = SystemTime::now();
        let mut files: Vec<File> = hits
            .into_iter()
            .filter_map(|(score, i)| {
                let e = &self.entries[i];
                let path = self.folders[e.folder as usize].join(self.name(e).1);
                // Removed since the names were read.
                let changed = fs::symlink_metadata(&path).ok()?.modified().ok();
                let days = changed.and_then(|c| now.duration_since(c).ok()).map_or(0, |d| d.as_secs() / 86_400);
                let lately = if recent.contains(&path) { 15 } else { 8u32.saturating_sub(days.min(100) as u32 / 4) };
                Some(File { path, dir: e.dir, score: score + lately })
            })
            .collect();
        files.sort_by(|a, b| {
            b.score.cmp(&a.score).then_with(|| {
                let len = |f: &File| f.path.file_name().map_or(0, |n| n.len());
                len(a).cmp(&len(b)).then_with(|| a.path.cmp(&b.path))
            })
        });
        files.truncate(most);
        files
    }
}

// --- recently used ----------------------------------------------------------------

/// What programs and the file manager say was opened, the latest first.
pub fn recent() -> Vec<PathBuf> {
    let data = env::var_os("XDG_DATA_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".local/share"));
    let Ok(text) = fs::read_to_string(data.join("recently-used.xbel")) else { return Vec::new() };
    let mut all = bookmarks(&text);
    all.sort_by(|a, b| b.1.cmp(&a.1));
    all.into_iter().map(|(p, _)| p).filter(|p| p.starts_with(home()) && p.is_file()).take(50).collect()
}

/// The files in recently-used.xbel and when they were last used. The times
/// are all written alike (ISO 8601, UTC), so they sort as text.
fn bookmarks(text: &str) -> Vec<(PathBuf, String)> {
    text.split("<bookmark ")
        .skip(1)
        .filter_map(|b| {
            let head = &b[..b.find('>')?];
            let value = |key: &str| {
                let at = head.find(&format!("{key}=\""))? + key.len() + 2;
                Some(&head[at..at + head[at..].find('"')?])
            };
            let path = decode(&entities(value("href")?.strip_prefix("file://")?))?;
            let used = value("visited").max(value("modified")).unwrap_or_default();
            Some((path, used.to_string()))
        })
        .collect()
}

fn entities(text: &str) -> String {
    text.replace("&apos;", "'").replace("&quot;", "\"").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
}

/// %C3%A5 is å.
fn decode(text: &str) -> Option<PathBuf> {
    let mut out = Vec::with_capacity(text.len());
    let mut bytes = text.bytes();
    while let Some(b) = bytes.next() {
        if b == b'%' {
            let hex = [bytes.next()?, bytes.next()?];
            out.push(u8::from_str_radix(std::str::from_utf8(&hex).ok()?, 16).ok()?);
        } else {
            out.push(b);
        }
    }
    Some(PathBuf::from(std::ffi::OsString::from_vec(out)))
}

// --- how they are shown -----------------------------------------------------------

/// "~/Dokument/Skola", or "2 dagar sedan" could follow.
pub fn place(path: &Path) -> String {
    let folder = path.parent().unwrap_or(path);
    match folder.strip_prefix(home()) {
        Ok(p) if p.as_os_str().is_empty() => "~".to_string(),
        Ok(p) => format!("~/{}", p.display()),
        Err(_) => folder.display().to_string(),
    }
}

/// The name of the picture for a file, from its ending.
pub fn icon(path: &Path, dir: bool) -> &'static str {
    if dir {
        return "folder";
    }
    let ending = path.extension().and_then(|e| e.to_str()).unwrap_or_default().to_ascii_lowercase();
    match ending.as_str() {
        "pdf" => "application-pdf",
        "doc" | "docx" | "odt" | "rtf" | "pages" => "x-office-document",
        "xls" | "xlsx" | "ods" | "csv" | "tsv" => "x-office-spreadsheet",
        "ppt" | "pptx" | "odp" => "x-office-presentation",
        "png" | "jpg" | "jpeg" | "gif" | "webp" | "svg" | "avif" | "heic" | "bmp" | "tif" | "tiff" | "xcf" | "kra" => {
            "image-x-generic"
        }
        "mp4" | "mkv" | "webm" | "mov" | "avi" | "m4v" => "video-x-generic",
        "mp3" | "flac" | "ogg" | "opus" | "wav" | "m4a" => "audio-x-generic",
        "zip" | "tar" | "gz" | "xz" | "zst" | "bz2" | "7z" | "rar" | "iso" | "img" => "package-x-generic",
        "html" | "htm" => "text-html",
        "sh" | "py" | "rs" | "js" | "ts" | "c" | "h" | "cpp" | "java" | "go" | "css" | "lua" | "json" | "toml"
        | "yaml" | "yml" | "xml" => "text-x-script",
        "ttf" | "otf" | "woff" | "woff2" => "font-x-generic",
        _ => "text-x-generic",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rank::words;

    fn tree() -> PathBuf {
        static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
        let n = N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let dir = env::temp_dir().join(format!("ai-launcher-test-{}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        for f in ["Dokument/Skola/Rapport höst.odt", "Dokument/rapport.pdf", "Dokument/rapport (kopia).pdf",
                  "Bilder/Åre 2026/IMG_1.jpg", ".hemlig/rapport.txt", "kod/node_modules/rapport.js",
                  "kod/target/CACHEDIR.TAG", "kod/target/rapport", "kod/main.rs"] {
            let p = dir.join(f);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, "x").unwrap();
        }
        dir
    }

    fn names(files: &[File]) -> Vec<String> {
        files.iter().map(|f| f.path.file_name().unwrap().to_string_lossy().into_owned()).collect()
    }

    #[test]
    fn finds_files() {
        let dir = tree();
        let index = Index::walk(&dir, &HashSet::new(), MOST);
        let find = |q: &str| names(&index.search(&words(q), &[], 10));
        assert_eq!(find("rapport"), ["rapport.pdf", "rapport (kopia).pdf", "Rapport höst.odt"]);
        assert_eq!(find("rapport skola"), ["Rapport höst.odt"]);
        assert_eq!(find("höst"), ["Rapport höst.odt"]);
        assert_eq!(find("host"), ["Rapport höst.odt"]);
        assert_eq!(find("are"), ["Åre 2026"]);
        assert_eq!(find("hemlig"), Vec::<String>::new());
        assert_eq!(find("r"), Vec::<String>::new());
        assert_eq!(find("finnsinte"), Vec::<String>::new());
        assert!(index.search(&words("skola"), &[], 1)[0].dir);
        // A file that is gone is not shown.
        fs::remove_file(dir.join("Dokument/rapport.pdf")).unwrap();
        assert_eq!(find("rapport pdf"), ["rapport (kopia).pdf"]);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn stops_when_full_and_skips_far_folders() {
        let dir = tree();
        let few = Index::walk(&dir, &HashSet::new(), 3);
        assert_eq!(few.entries.len(), 3);
        few.search(&words("dokument"), &[], 5);
        let far = Index::walk(&dir, &HashSet::from([dir.join("Dokument")]), MOST);
        assert!(far.search(&words("rapport"), &[], 5).is_empty());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn network_folders() {
        let text = "36 35 98:0 / /home/a/Min\\040nas rw - cifs //nas/x rw\n\
                    37 35 0:9 / /home/a/moln rw - fuse.rclone x rw\n38 35 0:9 / /home rw - btrfs /dev/x rw\n";
        assert_eq!(far_away(text), HashSet::from(["/home/a/Min nas".into(), "/home/a/moln".into()]));
    }

    #[test]
    fn reads_recent() {
        let text = r#"<xbel><bookmark href="file:///home/a/F%C3%B6rslag%20&amp;%20id%C3%A9.odt" added="2026-01-01T00:00:00Z" modified="2026-01-02T00:00:00Z" visited="2026-01-03T00:00:00Z"><info/></bookmark>
            <bookmark href="https://example.com" modified="x"></bookmark><bookmark href="file:///b%4" modified="2"></bookmark></xbel>"#;
        assert_eq!(bookmarks(text), [(PathBuf::from("/home/a/Förslag & idé.odt"), "2026-01-03T00:00:00Z".to_string())]);
    }
}
