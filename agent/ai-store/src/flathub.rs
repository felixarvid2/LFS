//! What Flathub says about its programs: how often each is installed, which
//! are new, and the picks of the week. Fetched once a day for everybody
//! alike: the requests never say which program the user looks at.

use std::{
    collections::HashMap,
    env, fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, SystemTime},
};

use serde_json::{Value, json};

use crate::words::{now, ymd};

const API: &str = "https://flathub.org/api/v2";
const FRESH: Duration = Duration::from_secs(24 * 3600);
/// When the picks cannot be fetched.
const FALLBACK: [&str; 6] = ["org.inkscape.Inkscape", "org.blender.Blender", "org.gimp.GIMP", "org.kde.krita",
                             "org.videolan.VLC", "org.signal.Signal"];

#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Numbers {
    /// The last month.
    pub installs: u64,
    pub trending: f64,
    pub added: i64,
    pub updated: i64,
}

#[derive(Debug, Clone, Default)]
pub struct Lists {
    pub numbers: HashMap<String, Numbers>,
    pub picks: Vec<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum List {
    Trending,
    Popular,
    New,
    Updated,
}

impl Lists {
    pub fn installs(&self, id: &str) -> u64 {
        self.numbers.get(id).map_or(0, |n| n.installs)
    }

    /// The best of a list first.
    pub fn top(&self, list: List) -> Vec<String> {
        let key = |n: &Numbers| match list {
            List::Trending => n.trending,
            List::Popular => n.installs as f64,
            List::New => n.added as f64,
            List::Updated => n.updated as f64,
        };
        let mut all: Vec<(&String, f64)> = self
            .numbers
            .iter()
            // A few installations more is not a trend.
            .filter(|(_, n)| list != List::Trending || n.installs >= 500)
            .map(|(id, n)| (id, key(n)))
            .filter(|(_, k)| *k > 0.0)
            .collect();
        all.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(b.0)));
        all.into_iter().map(|a| a.0.clone()).collect()
    }
}

pub fn cache() -> PathBuf {
    let base = env::var_os("XDG_CACHE_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| PathBuf::from(env::var_os("HOME").unwrap_or_else(|| "/tmp".into())).join(".cache"));
    base.join("ai-store")
}

/// Fetch a file over HTTPS with curl, which knows the system's proxy and
/// certificates. Written beside its place first: a file that is there is whole.
pub fn fetch(url: &str, to: &Path, limit: u64) -> Result<(), String> {
    if !url.starts_with("https://") {
        return Err(format!("not https: {url}"));
    }
    let dir = to.parent().ok_or("no folder")?;
    fs::create_dir_all(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    let part = to.with_extension(format!("part{:?}", std::thread::current().id()).replace(['(', ')'], ""));
    let out = Command::new("curl")
        .args(["--silent", "--show-error", "--fail", "--location", "--compressed", "--globoff",
               "--proto", "=https", "--connect-timeout", "10", "--max-time", "60", "--max-filesize"])
        .arg(limit.to_string())
        .arg("--output")
        .arg(&part)
        .args(["--url", url])
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("curl: {e}"))?;
    if !out.status.success() {
        let _ = fs::remove_file(&part);
        return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
    }
    fs::rename(&part, to).map_err(|e| format!("{}: {e}", to.display()))
}

fn age(path: &Path) -> Option<Duration> {
    let time = fs::metadata(path).ok()?.modified().ok()?;
    Some(SystemTime::now().duration_since(time).unwrap_or_default())
}

/// What was fetched last, at once and without the network.
pub fn saved() -> Lists {
    let text = fs::read_to_string(cache().join("flathub.json")).unwrap_or_default();
    let mut lists = unpack(&text).unwrap_or_default();
    if lists.picks.is_empty() {
        lists.picks = FALLBACK.map(str::to_string).to_vec();
    }
    lists
}

pub fn fresh() -> bool {
    age(&cache().join("flathub.json")).is_some_and(|a| a < FRESH)
}

/// Fetch everything again.
pub fn update() -> Result<Lists, String> {
    let dir = cache();
    let page = |path: &str, name: &str| -> Result<Value, String> {
        let file = dir.join(name);
        fetch(&format!("{API}/{path}"), &file, 40_000_000)?;
        let text = fs::read_to_string(&file).map_err(|e| e.to_string());
        let _ = fs::remove_file(&file);
        serde_json::from_str(&text?).map_err(|e| format!("{path}: {e}"))
    };
    let mut numbers = HashMap::new();
    for n in 1..=20 {
        let v = page(&format!("collection/popular?page={n}&per_page=1000"), "page.json")?;
        read_page(&v, &mut numbers);
        if v.get("totalPages").and_then(Value::as_u64).unwrap_or(1) <= n {
            break;
        }
    }
    if numbers.is_empty() {
        return Err("Flathub answered without any programs".into());
    }
    let (y, m, d) = ymd(now());
    // The picks may be missing without the rest being so.
    let picks = page(&format!("app-picks/apps-of-the-week/{y}-{m:02}-{d:02}"), "picks.json").unwrap_or_default();
    let mut lists = Lists { numbers, picks: read_picks(&picks) };
    if lists.picks.is_empty() {
        lists.picks = saved().picks;
    }
    let file = dir.join("flathub.json");
    let part = dir.join("flathub.json.part");
    fs::write(&part, pack(&lists)).and_then(|()| fs::rename(&part, &file)).map_err(|e| e.to_string())?;
    Ok(lists)
}

fn read_page(v: &Value, to: &mut HashMap<String, Numbers>) {
    for h in v.get("hits").and_then(Value::as_array).into_iter().flatten() {
        let Some(id) = h.get("app_id").and_then(Value::as_str) else { continue };
        let int = |k: &str| h.get(k).and_then(Value::as_i64).unwrap_or(0);
        to.insert(id.to_string(), Numbers {
            installs: int("installs_last_month").max(0) as u64,
            trending: h.get("trending").and_then(Value::as_f64).unwrap_or(0.0),
            added: int("added_at"),
            updated: int("updated_at"),
        });
    }
}

fn read_picks(v: &Value) -> Vec<String> {
    let mut picks: Vec<(i64, String)> = v
        .get("apps")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|a| {
            let place = a.get("position").and_then(Value::as_i64).unwrap_or(99);
            Some((place, a.get("app_id")?.as_str()?.to_string()))
        })
        .collect();
    picks.sort();
    picks.into_iter().map(|p| p.1).collect()
}

/// Only what is used: Flathub's answer is several megabytes.
fn pack(l: &Lists) -> String {
    let numbers: serde_json::Map<String, Value> = l
        .numbers
        .iter()
        .map(|(id, n)| (id.clone(), json!([n.installs, n.trending, n.added, n.updated])))
        .collect();
    json!({"numbers": numbers, "picks": l.picks}).to_string()
}

fn unpack(text: &str) -> Option<Lists> {
    let v: Value = serde_json::from_str(text).ok()?;
    let numbers = v
        .get("numbers")?
        .as_object()?
        .iter()
        .filter_map(|(id, n)| {
            Some((id.clone(), Numbers {
                installs: n.get(0)?.as_u64()?,
                trending: n.get(1)?.as_f64()?,
                added: n.get(2)?.as_i64()?,
                updated: n.get(3)?.as_i64()?,
            }))
        })
        .collect();
    let picks = v.get("picks")?.as_array()?.iter().filter_map(|p| p.as_str().map(str::to_string)).collect();
    Some(Lists { numbers, picks })
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub fn lists() -> Lists {
        let page = json!({"totalPages": 1, "hits": [
            {"app_id": "a", "installs_last_month": 900, "trending": 1.5, "added_at": 10, "updated_at": 99},
            {"app_id": "b", "installs_last_month": 40, "trending": 9.0, "added_at": 30, "updated_at": 50},
            {"app_id": "c", "installs_last_month": 5000, "trending": 0.4, "added_at": 20, "updated_at": 60},
            {"app_id": "d", "installs_last_month": null}, {"name": "no id"}]});
        let mut numbers = HashMap::new();
        read_page(&page, &mut numbers);
        let picks = read_picks(&json!({"apps": [{"app_id": "c", "position": 2}, {"app_id": "a", "position": 1}]}));
        Lists { numbers, picks }
    }

    #[test]
    fn the_lists() {
        let l = lists();
        assert_eq!(l.picks, ["a", "c"]);
        assert_eq!(l.top(List::Popular), ["c", "a", "b"]);
        assert_eq!(l.top(List::New), ["b", "c", "a"]);
        assert_eq!(l.top(List::Updated), ["a", "c", "b"]);
        // b has too few installations for a trend.
        assert_eq!(l.top(List::Trending), ["a", "c"]);
    }

    #[test]
    fn saved_and_read_again() {
        let l = lists();
        let back = unpack(&pack(&l)).unwrap();
        assert_eq!((back.numbers, back.picks), (l.numbers, l.picks));
        assert!(unpack("").is_none() && unpack("{}").is_none());
        assert!(read_picks(&Value::Null).is_empty());
    }

    #[test]
    fn only_https() {
        assert!(fetch("http://example.org/a", Path::new("/tmp/never"), 1).is_err());
        assert!(fetch("file:///etc/passwd", Path::new("/tmp/never"), 1).is_err());
    }
}
