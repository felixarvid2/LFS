//! Icons and screenshots. They are fetched, unpacked and scaled by their own
//! threads, so that the window never waits for one: a page shows an empty
//! place first and the picture when it is there.

use std::{
    collections::HashMap,
    env, fs,
    hash::{DefaultHasher, Hash, Hasher},
    path::{Path, PathBuf},
    sync::{Arc, Condvar, Mutex},
    time::{Duration, SystemTime},
};

use cosmic::widget::image::Handle;
use futures::channel::mpsc::UnboundedSender;
use image::{DynamicImage, RgbaImage, imageops::FilterType};

use crate::{color::{self, Rgb}, flathub};

const THREADS: usize = 4;
/// Pictures kept in memory. A page shows less than fifty.
const KEEP: usize = 400;
/// A picture that is larger than this is not one for a window.
const LIMIT: u64 = 25_000_000;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum Source {
    File(PathBuf),
    Web(String),
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
struct Key {
    source: Source,
    /// The place it is to fill, in the screen's pixels.
    width: u32,
    height: u32,
    /// The corners' radius.
    round: u32,
    /// The screen's pixels for each of the page's, in percent.
    scale: u32,
}

#[derive(Debug, Clone)]
pub struct Loaded {
    pub handle: Handle,
    pub color: Option<Rgb>,
    /// In one tone only: dark or not.
    pub tone: Option<bool>,
    /// In the screen's pixels.
    pub width: u32,
    pub height: u32,
}

enum Place {
    Waiting,
    Failed,
    Ready(Loaded),
}

#[derive(Default)]
struct Shelf {
    places: HashMap<Key, (Place, u64)>,
    /// The last one asked for is first in turn: it is what is on the screen now.
    queue: Vec<Key>,
    clock: u64,
    /// Tells the window that there is something new to draw.
    news: Option<UnboundedSender<()>>,
}

#[derive(Clone, Default)]
pub struct Pictures(Arc<(Mutex<Shelf>, Condvar)>);

impl Pictures {
    pub fn start() -> Self {
        let p = Self::default();
        for _ in 0..THREADS {
            let p = p.clone();
            std::thread::spawn(move || p.work());
        }
        std::thread::spawn(|| tidy(&folder()));
        p
    }

    /// Where news of finished pictures goes.
    pub fn tell(&self, news: UnboundedSender<()>) {
        self.shelf().news = Some(news);
    }

    fn shelf(&self) -> std::sync::MutexGuard<'_, Shelf> {
        self.0.0.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// The picture, scaled to fit within the size, or None while it is on its way.
    pub fn get(&self, source: &Source, (width, height): (f32, f32), round: f32, scale: f32) -> Option<Loaded> {
        let px = |v: f32| (v * scale).round().max(1.0) as u32;
        let key = Key { source: source.clone(), width: px(width), height: px(height), round: (round * scale) as u32, scale: (scale * 100.0) as u32 };
        let mut shelf = self.shelf();
        shelf.clock += 1;
        let clock = shelf.clock;
        if let Some((place, used)) = shelf.places.get_mut(&key) {
            *used = clock;
            return match place {
                Place::Ready(l) => Some(l.clone()),
                _ => None,
            };
        }
        shelf.places.insert(key.clone(), (Place::Waiting, clock));
        shelf.queue.push(key);
        self.0.1.notify_one();
        None
    }

    /// It could not be fetched or read.
    pub fn failed(&self, source: &Source) -> bool {
        self.shelf().places.iter().any(|(k, (p, _))| k.source == *source && matches!(p, Place::Failed))
    }

    fn work(&self) {
        loop {
            let key = {
                let mut shelf = self.shelf();
                loop {
                    match shelf.queue.pop() {
                        Some(k) => break k,
                        None => shelf = self.0.1.wait(shelf).unwrap_or_else(|e| e.into_inner()),
                    }
                }
            };
            let place = match load(&key) {
                Some(l) => Place::Ready(l),
                None => Place::Failed,
            };
            let mut shelf = self.shelf();
            let clock = shelf.clock;
            shelf.places.insert(key, (place, clock));
            shelf.clear();
            if let Some(n) = &shelf.news {
                let _ = n.unbounded_send(());
            }
        }
    }
}

impl Shelf {
    /// Put away what has not been looked at for the longest.
    fn clear(&mut self) {
        if self.places.len() <= KEEP {
            return;
        }
        let mut ages: Vec<u64> = self.places.values().map(|p| p.1).collect();
        ages.sort_unstable();
        let limit = ages[ages.len() - KEEP * 3 / 4];
        self.places.retain(|_, (p, used)| *used >= limit || matches!(p, Place::Waiting));
    }
}

fn folder() -> PathBuf {
    flathub::cache().join("pictures")
}

fn load(key: &Key) -> Option<Loaded> {
    let path = match &key.source {
        Source::File(p) => p.clone(),
        Source::Web(url) => {
            let mut h = DefaultHasher::new();
            url.hash(&mut h);
            let path = folder().join(format!("{:016x}", h.finish()));
            if !path.is_file()
                && let Err(e) = flathub::fetch(url, &path, LIMIT)
            {
                if env::var_os("AI_STORE_DEBUG").is_some() {
                    eprintln!("ai-store: {url}: {e}");
                }
                return None;
            }
            path
        }
    };
    let img = open(&path)?;
    // A small screenshot is shown small: enlarged it is only blurred.
    let most = if matches!(key.source, Source::Web(_)) { (key.scale as f32 / 100.0).max(1.0) } else { f32::MAX };
    let small = fit(img, key.width, key.height, most);
    let color = color::of_picture(small.as_raw());
    let tone = color::one_tone(small.as_raw());
    let mut small = small;
    round(&mut small, key.round);
    let (width, height) = small.dimensions();
    Some(Loaded { handle: Handle::from_rgba(width, height, small.into_raw()), color, tone, width, height })
}

fn open(path: &Path) -> Option<DynamicImage> {
    let mut reader = image::ImageReader::open(path).ok()?.with_guessed_format().ok()?;
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(12_000);
    limits.max_image_height = Some(12_000);
    limits.max_alloc = Some(400_000_000);
    reader.limits(limits);
    reader.decode().ok()
}

/// As large as fits, but at most enlarged so many times.
fn fit(img: DynamicImage, width: u32, height: u32, most: f32) -> RgbaImage {
    let (w, h) = (img.width().max(1), img.height().max(1));
    let scale = (width as f32 / w as f32).min(height as f32 / h as f32).min(most);
    let to = |v: u32| ((v as f32 * scale).round() as u32).max(1);
    if (to(w), to(h)) == (w, h) {
        return img.into_rgba8();
    }
    image::imageops::resize(&img.into_rgba8(), to(w), to(h), if scale < 1.0 { FilterType::CatmullRom } else { FilterType::Triangle })
}

/// Round the corners, with soft edges.
fn round(img: &mut RgbaImage, radius: u32) {
    let (w, h) = img.dimensions();
    let r = radius.min(w / 2).min(h / 2);
    let r_f = r as f32;
    for y in 0..r {
        for x in 0..r {
            let (dx, dy) = (r_f - x as f32 - 0.5, r_f - y as f32 - 0.5);
            let cover = (r_f - dx.hypot(dy) + 0.5).clamp(0.0, 1.0);
            if cover < 1.0 {
                for (px, py) in [(x, y), (w - 1 - x, y), (x, h - 1 - y), (w - 1 - x, h - 1 - y)] {
                    let p = img.get_pixel_mut(px, py);
                    p.0[3] = (f32::from(p.0[3]) * cover) as u8;
                }
            }
        }
    }
}

/// Screenshots nobody has looked at for a month are removed.
fn tidy(dir: &Path) {
    const OLD: Duration = Duration::from_secs(30 * 24 * 3600);
    for f in fs::read_dir(dir).into_iter().flatten().flatten() {
        let old = f
            .metadata()
            .and_then(|m| m.accessed().or(m.modified()))
            .is_ok_and(|t| SystemTime::now().duration_since(t).unwrap_or_default() > OLD);
        if old {
            let _ = fs::remove_file(f.path());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scaled_to_fit() {
        let img = || DynamicImage::ImageRgba8(RgbaImage::from_pixel(200, 100, image::Rgba([9, 9, 9, 255])));
        assert_eq!(fit(img(), 100, 100, 9.0).dimensions(), (100, 50));
        assert_eq!(fit(img(), 200, 100, 9.0).dimensions(), (200, 100));
        assert_eq!(fit(img(), 1000, 10, 9.0).dimensions(), (20, 10));
        assert_eq!(fit(img(), 1000, 1000, 9.0).dimensions(), (1000, 500));
        assert_eq!(fit(img(), 1000, 1000, 1.0).dimensions(), (200, 100));
    }

    #[test]
    fn rounded_corners() {
        let mut img = RgbaImage::from_pixel(40, 20, image::Rgba([9, 9, 9, 255]));
        round(&mut img, 8);
        for (x, y) in [(0, 0), (39, 0), (0, 19), (39, 19)] {
            assert_eq!(img.get_pixel(x, y).0[3], 0);
        }
        assert_eq!(img.get_pixel(20, 0).0[3], 255);
        assert_eq!(img.get_pixel(0, 10).0[3], 255);
        // Larger than the picture: no crash.
        round(&mut img, 500);
    }

    #[test]
    fn asked_for_and_then_there() {
        let dir = env::temp_dir().join(format!("ai-store-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("a.png");
        RgbaImage::from_pixel(8, 8, image::Rgba([200, 30, 30, 255])).save(&file).unwrap();
        let p = Pictures::start();
        let (tx, mut rx) = futures::channel::mpsc::unbounded();
        p.tell(tx);
        let (good, bad) = (Source::File(file.clone()), Source::File(dir.join("none.png")));
        assert!(p.get(&good, (4.0, 4.0), 0.0, 2.0).is_none());
        assert!(p.get(&bad, (4.0, 4.0), 0.0, 2.0).is_none());
        for _ in 0..2 {
            futures::executor::block_on(futures::StreamExt::next(&mut rx)).unwrap();
        }
        let l = p.get(&good, (4.0, 4.0), 0.0, 2.0).unwrap();
        assert_eq!((l.width, l.color), (8, Some([200, 30, 30])));
        assert!(p.failed(&bad) && !p.failed(&good));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn the_oldest_is_put_away() {
        let mut s = Shelf::default();
        for i in 0..=KEEP as u32 {
            let key = Key { source: Source::Web(i.to_string()), width: 1, height: 1, round: 0, scale: 100 };
            s.places.insert(key, (if i == 0 { Place::Waiting } else { Place::Failed }, u64::from(i)));
        }
        s.clear();
        assert!(s.places.len() < KEEP);
        // One that is on its way stays.
        assert!(s.places.keys().any(|k| k.source == Source::Web("0".into())));
        assert!(s.places.keys().any(|k| k.source == Source::Web(KEEP.to_string())));
    }
}
