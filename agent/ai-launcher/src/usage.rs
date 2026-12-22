//! What the user opens often, so that it comes first. Kept only here:
//! ~/.local/state/ai-launcher/usage.json.

use std::{
    collections::HashMap,
    env, fs, io,
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

use serde_json::{Map, Value, json};

/// After so many days a start counts half.
const HALF: f64 = 14.0;
/// No more than this many are remembered.
const KEPT: usize = 300;

#[derive(Default)]
pub struct Usage {
    path: Option<PathBuf>,
    /// Program -> its weight, and the day it was so heavy.
    seen: HashMap<String, (f64, f64)>,
}

fn today() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64() / 86_400.0)
}

fn weight((weight, day): (f64, f64), now: f64) -> f64 {
    weight * 0.5f64.powf((now - day).max(0.0) / HALF)
}

impl Usage {
    pub fn load() -> Self {
        let state = env::var_os("XDG_STATE_HOME")
            .map(PathBuf::from)
            .filter(|p| p.is_absolute())
            .or_else(|| Some(PathBuf::from(env::var_os("HOME")?).join(".local/state")));
        let Some(path) = state.map(|s| s.join("ai-launcher/usage.json")) else { return Self::default() };
        let seen = fs::read_to_string(&path).map(|t| read(&t)).unwrap_or_default();
        Self { path: Some(path), seen }
    }

    pub fn add(&mut self, id: &str) {
        let now = today();
        let new = self.seen.get(id).map_or(0.0, |s| weight(*s, now)) + 1.0;
        self.seen.insert(id.to_string(), (new, now));
        if self.seen.len() > KEPT {
            let mut all: Vec<_> = self.seen.iter().map(|(k, v)| (weight(*v, now), k.clone())).collect();
            all.sort_by(|a, b| b.0.total_cmp(&a.0));
            for (_, id) in all.drain(KEPT..) {
                self.seen.remove(&id);
            }
        }
        if let Err(e) = self.save() {
            eprintln!("ai-launcher: usage.json: {e}");
        }
    }

    fn save(&self) -> io::Result<()> {
        use std::os::unix::fs::DirBuilderExt;
        let Some(path) = &self.path else { return Ok(()) };
        let all: Map<String, Value> = self.seen.iter().map(|(k, (w, d))| (k.clone(), json!([w, d]))).collect();
        if let Some(dir) = path.parent() {
            fs::DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
        }
        let new = path.with_extension("new");
        fs::write(&new, Value::Object(all).to_string())?;
        fs::rename(new, path)
    }

    /// 0 for what was never opened, up to 25.
    pub fn boost(&self, id: &str) -> u32 {
        let w = self.seen.get(id).map_or(0.0, |s| weight(*s, today()));
        (25.0 * w / (w + 3.0)).round() as u32
    }

    /// The most used first.
    pub fn often(&self) -> Vec<&str> {
        let now = today();
        let mut all: Vec<_> = self.seen.iter().map(|(k, v)| (weight(*v, now), k.as_str())).collect();
        all.sort_by(|a, b| b.0.total_cmp(&a.0).then(a.1.cmp(b.1)));
        all.into_iter().filter(|(w, _)| *w > 0.05).map(|(_, k)| k).collect()
    }
}

fn read(text: &str) -> HashMap<String, (f64, f64)> {
    let Ok(Value::Object(all)) = serde_json::from_str(text) else { return HashMap::new() };
    all.into_iter()
        .filter_map(|(k, v)| {
            let (w, d) = (v.get(0)?.as_f64()?, v.get(1)?.as_f64()?);
            (w.is_finite() && w >= 0.0 && d.is_finite()).then_some((k, (w, d)))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn often_and_lately() {
        let mut u = Usage::default();
        for _ in 0..3 {
            u.add("a");
        }
        u.add("b");
        // Ten times, but long ago.
        u.seen.insert("c".into(), (10.0, today() - 10.0 * HALF));
        assert_eq!(u.often(), ["a", "b"]);
        assert!(u.boost("a") > u.boost("b"));
        assert_eq!((u.boost("c"), u.boost("never")), (0, 0));
    }

    #[test]
    fn survives_nonsense() {
        assert!(read("nonsense").is_empty());
        assert_eq!(read(r#"{"a": [2.0, 100.0], "b": "x", "c": [1]}"#).len(), 1);
    }
}
