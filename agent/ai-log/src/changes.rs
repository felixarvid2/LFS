//! The record of what the agent has changed in /etc
//! (agent/src/ai_agent/changes.py, /var/lib/ai-changes/<id>/info.json), and
//! what has become of each change since.

use std::{
    collections::HashMap,
    env, fs,
    io::Read,
    path::{Path, PathBuf},
};

use jiff::Timestamp;
use serde_json::Value;
use sha2::{Digest, Sha256};

/// MAX_FILE in changes.py: nothing larger is ever changed.
const MAX_FILE: u64 = 256 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum What {
    Changed,
    Created,
    Removed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    /// The file is as the change left it: can be undone.
    Standing,
    /// Another change has taken it back.
    Undone,
    /// The file has been changed again since.
    ChangedSince,
    /// The file is not for this user to read: root finds out when undoing.
    Unknown,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Change {
    pub id: String,
    pub time: Timestamp,
    pub path: String,
    pub reason: String,
    /// "agent", or the user who undid something.
    pub by: String,
    pub snapshot: Option<String>,
    pub undoes: Option<String>,
    pub what: What,
    pub after: Option<String>,
    pub state: State,
}

impl Change {
    pub fn can_undo(&self) -> bool {
        matches!(self.state, State::Standing | State::Unknown)
    }
}

pub fn store() -> PathBuf {
    env::var_os("AI_CHANGES_DIR").map_or_else(|| "/var/lib/ai-changes".into(), PathBuf::from)
}

fn root() -> PathBuf {
    env::var_os("AI_CHANGES_ROOT").map_or_else(|| "/".into(), PathBuf::from)
}

/// Newest first. An error only when there is a record that cannot be read.
pub fn load() -> Result<Vec<Change>, String> {
    load_from(&store(), &root())
}

fn load_from(store: &Path, root: &Path) -> Result<Vec<Change>, String> {
    let dir = match fs::read_dir(store) {
        Ok(d) => d,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(format!("{}: {e}", store.display())),
    };
    let mut all: Vec<Change> = dir
        .flatten()
        .filter_map(|d| {
            let c = parse(&fs::read_to_string(d.path().join("info.json")).ok()?)?;
            // The id is used as a path: only the one of its own directory.
            (d.file_name().to_str() == Some(&c.id)).then_some(c)
        })
        .collect();
    all.sort_by(|a, b| (a.time, &a.id).cmp(&(b.time, &b.id)));
    settle(&mut all, &|path| now(&root.join(path.trim_start_matches('/'))));
    all.reverse();
    Ok(all)
}

fn parse(json: &str) -> Option<Change> {
    let v: Value = serde_json::from_str(json).ok()?;
    let text = |k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
    let flag = |k: &str| v.get(k).and_then(Value::as_bool).unwrap_or(false);
    Some(Change {
        id: text("id")?,
        time: text("time")?.parse().ok()?,
        path: text("path")?,
        reason: text("reason").unwrap_or_default(),
        by: text("by").unwrap_or_default(),
        snapshot: text("snapshot"),
        undoes: text("undoes"),
        what: match (flag("created"), flag("removed")) {
            (true, _) => What::Created,
            (_, true) => What::Removed,
            _ => What::Changed,
        },
        after: text("sha256_after"),
        state: State::Unknown,
    })
}

/// The checksum of the file as it is: None inside when there is no file, and
/// nothing at all when it cannot be told.
fn now(path: &Path) -> Option<Option<String>> {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Some(None),
        Err(_) => return None,
    };
    if !meta.is_file() || meta.len() > MAX_FILE {
        return Some(Some(String::new())); // certainly not what was written
    }
    let mut data = Vec::new();
    fs::File::open(path).ok()?.take(MAX_FILE + 1).read_to_end(&mut data).ok()?;
    Some(Some(Sha256::digest(&data).iter().map(|b| format!("{b:02x}")).collect()))
}

/// `all` is oldest first.
fn settle(all: &mut [Change], now: &dyn Fn(&str) -> Option<Option<String>>) {
    // From the newest: an undo that has itself been undone does not count.
    let mut undone: HashMap<String, bool> = HashMap::new();
    let mut files: HashMap<String, Option<Option<String>>> = HashMap::new();
    for c in all.iter_mut().rev() {
        let gone = undone.contains_key(&c.id);
        if let Some(u) = &c.undoes
            && !gone
        {
            undone.insert(u.clone(), true);
        }
        let file = files.entry(c.path.clone()).or_insert_with(|| now(&c.path));
        c.state = match file {
            _ if gone => State::Undone,
            None => State::Unknown,
            Some(sum) if *sum == c.after => State::Standing,
            Some(_) => State::ChangedSince,
        };
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mark {
    Same,
    Old,
    New,
    Gap,
}

/// The lines of a unified diff, without its headers.
pub fn lines(diff: &str) -> Vec<(Mark, String)> {
    let mut out = Vec::new();
    let mut within = false;
    for l in diff.lines() {
        if l.starts_with("@@") {
            if within {
                out.push((Mark::Gap, String::new()));
            }
            within = true;
        } else if within {
            let mark = match l.as_bytes().first() {
                Some(b'+') => Mark::New,
                Some(b'-') => Mark::Old,
                Some(b'\\') => continue,
                _ => Mark::Same,
            };
            out.push((mark, l.get(1..).unwrap_or("").replace('\t', "    ")));
        }
    }
    out
}

/// The diff, if everyone may read the file it is about. None: ask root.
pub fn diff(id: &str) -> Option<String> {
    fs::read_to_string(store().join(id).join("diff")).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(store: &Path, id: &str, more: &str) {
        fs::create_dir_all(store.join(id)).unwrap();
        fs::write(
            store.join(id).join("info.json"),
            format!(r#"{{"id": "{id}", "time": "2026-12-22T{}:00:00+01:00", "path": "/etc/a.conf", "reason": "r", "by": "agent", {more}}}"#,
                &id[9..11]),
        )
        .unwrap();
    }

    fn sum(s: &str) -> String {
        Sha256::digest(s).iter().map(|b| format!("{b:02x}")).collect()
    }

    #[test]
    fn what_has_become_of_each_change() {
        let d = env::temp_dir().join(format!("ai-log-test-{}", std::process::id()));
        let (store, root) = (d.join("store"), d.join("root"));
        fs::create_dir_all(root.join("etc")).unwrap();
        let states = |s: &Path| load_from(s, &root).unwrap().iter().map(|c| c.state).collect::<Vec<_>>();
        assert_eq!(load_from(&store, &root), Ok(vec![]));

        fs::write(root.join("etc/a.conf"), "två").unwrap();
        write(&store, "20261222-100000", &format!(r#""created": true, "sha256_after": "{}""#, sum("ett")));
        write(&store, "20261222-110000", &format!(r#""sha256_after": "{}""#, sum("två")));
        assert_eq!(states(&store), [State::Standing, State::ChangedSince]);
        // The second is undone: now the first stands
        fs::write(root.join("etc/a.conf"), "ett").unwrap();
        write(&store, "20261222-120000", &format!(r#""undoes": "20261222-110000", "sha256_after": "{}""#, sum("ett")));
        assert_eq!(states(&store), [State::Standing, State::Undone, State::Standing]);
        // And the undo is undone
        fs::write(root.join("etc/a.conf"), "två").unwrap();
        write(&store, "20261222-130000", &format!(r#""undoes": "20261222-120000", "sha256_after": "{}""#, sum("två")));
        assert_eq!(states(&store), [State::Standing, State::Undone, State::Standing, State::ChangedSince]);
        // Removed by hand; a removal stands when there is no file
        fs::remove_file(root.join("etc/a.conf")).unwrap();
        assert_eq!(states(&store)[0], State::ChangedSince);
        write(&store, "20261222-140000", r#""removed": true, "sha256_after": null"#);
        let all = load_from(&store, &root).unwrap();
        assert_eq!((all[0].what, all[0].state), (What::Removed, State::Standing));
        assert_eq!(all.last().unwrap().what, What::Created);

        // Broken, or one that says it is another
        write(&store, "20261222-150000", "nonsense");
        fs::create_dir_all(store.join("x")).unwrap();
        fs::copy(store.join("20261222-140000/info.json"), store.join("x/info.json")).unwrap();
        assert_eq!(load_from(&store, &root).unwrap().len(), 5);
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn a_diff_in_lines() {
        let d = "--- a/etc/a\n+++ b/etc/a\n@@ -1,3 +1,3 @@\n x\n-gammal\n+ny\n@@ -9 +9 @@\n--- streck\n+\tb\n\\ No newline at end of file\n";
        use Mark::*;
        let l = lines(d);
        assert_eq!(l.iter().map(|x| x.0).collect::<Vec<_>>(), [Same, Old, New, Gap, Old, New]);
        assert_eq!((l[2].1.as_str(), l[4].1.as_str(), l[5].1.as_str()), ("ny", "-- streck", "    b"));
        assert!(lines("").is_empty());
    }
}
