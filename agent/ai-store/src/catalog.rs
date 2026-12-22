//! What there is to install: the AppStream catalogue Flatpak keeps for each
//! source, read into memory, and searching it.

use std::{
    collections::HashMap,
    fs::File,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
};

use quick_xml::{Reader, events::Event};

use crate::color::{self, Rgb};

/// What a COSMIC panel applet says that it provides.
const APPLET: &str = "com.system76.CosmicApplet";

/// A piece of a description.
#[derive(Debug, Clone, PartialEq)]
pub enum Para {
    Text(String),
    Item(String),
    Heading(String),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Picture {
    pub width: u32,
    pub height: u32,
    pub url: String,
}

#[derive(Debug, Clone, Default)]
pub struct Shot {
    pub caption: String,
    /// The same picture in several sizes, the smallest first.
    pub sizes: Vec<Picture>,
}

impl Shot {
    /// The smallest that is sharp at this width, else the largest.
    pub fn at(&self, width: u32) -> Option<&Picture> {
        self.sizes.iter().find(|p| p.width >= width).or(self.sizes.last())
    }
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Release {
    pub version: String,
    pub time: i64,
    pub notes: Vec<Para>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Link {
    Home,
    Help,
    Bugs,
    Code,
    Donate,
    Translate,
}

/// Flathub has checked who publishes the program.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Verified {
    #[default]
    No,
    Yes,
}

#[derive(Debug, Clone, Default)]
pub struct App {
    pub id: String,
    /// The Flatpak source's name, and the source is `flathub` or another.
    pub remote: String,
    /// app/org.gimp.GIMP/x86_64/stable
    pub full_ref: String,
    pub name: String,
    pub summary: String,
    pub developer: String,
    pub about: Vec<Para>,
    pub license: String,
    pub categories: Vec<String>,
    pub mimes: Vec<String>,
    pub links: Vec<(Link, String)>,
    pub shots: Vec<Shot>,
    pub releases: Vec<Release>,
    /// The maker's colours, for a light and a dark desktop.
    pub brand: [Option<Rgb>; 2],
    pub verified: Verified,
    pub applet: bool,
    pub icon: Option<PathBuf>,
    /// Lower case, for searching.
    find_name: String,
    find_words: String,
    find_text: String,
}

/// An extra part of a program: a plugin, a theme.
#[derive(Debug, Clone, PartialEq)]
pub struct Addon {
    pub remote: String,
    pub full_ref: String,
    pub name: String,
    pub summary: String,
}

#[derive(Debug, Default)]
pub struct Catalog {
    pub apps: Vec<App>,
    by_id: HashMap<String, Vec<usize>>,
    addons: HashMap<String, Vec<Addon>>,
}

/// One source's catalogue on the disk.
#[derive(Debug, Clone, PartialEq)]
pub struct Origin {
    pub remote: String,
    pub dir: PathBuf,
}

impl Catalog {
    /// The sources in the order they are preferred when two have the same program.
    pub fn load(origins: &[Origin], languages: &[&str]) -> Self {
        let mut all = Self::default();
        for o in origins {
            let packed = o.dir.join("appstream.xml.gz");
            let plain = o.dir.join("appstream.xml");
            if let Ok(f) = File::open(&packed) {
                all.read(BufReader::new(flate2::read::MultiGzDecoder::new(f)), o, languages);
            } else if let Ok(f) = File::open(&plain) {
                all.read(BufReader::new(f), o, languages);
            }
        }
        all
    }

    fn read(&mut self, xml: impl BufRead, origin: &Origin, languages: &[&str]) {
        components(xml, languages, |c| {
            let bundle = c.all("bundle").find(|b| b.attr("type") == Some("flatpak"));
            let Some(full_ref) = bundle.map(|b| b.text.clone()) else { return };
            match c.attr("type") {
                Some("desktop-application" | "desktop") if full_ref.starts_with("app/") => {
                    let app = app(&c, origin, full_ref);
                    if app.name.is_empty() {
                        return;
                    }
                    self.by_id.entry(app.id.clone()).or_default().push(self.apps.len());
                    self.apps.push(app);
                }
                Some("addon") => {
                    let addon = Addon {
                        remote: origin.remote.clone(),
                        full_ref,
                        name: c.best("name"),
                        summary: c.best("summary"),
                    };
                    for e in c.all("extends") {
                        self.addons.entry(id(&e.text)).or_default().push(addon.clone());
                    }
                }
                _ => {}
            }
        });
    }

    pub fn get(&self, id: &str) -> Option<&App> {
        self.apps.get(*self.by_id.get(id)?.first()?)
    }

    /// The program as this source has it.
    pub fn from(&self, id: &str, remote: &str) -> Option<&App> {
        self.by_id.get(id)?.iter().map(|i| &self.apps[*i]).find(|a| a.remote == remote)
    }

    pub fn addons(&self, app: &App) -> impl Iterator<Item = &Addon> {
        self.addons.get(&app.id).into_iter().flatten().filter(|a| a.remote == app.remote)
    }

    /// One of each program, in the catalogue's order.
    pub fn unique(&self) -> impl Iterator<Item = &App> {
        self.apps.iter().enumerate().filter(|(i, a)| self.by_id[&a.id].first() == Some(i)).map(|(_, a)| a)
    }

    /// The programs that match every word, the best first.
    pub fn search(&self, query: &str, installs: impl Fn(&str) -> u64) -> Vec<String> {
        let query = query.trim().to_lowercase();
        if query.is_empty() {
            return Vec::new();
        }
        let words: Vec<Vec<&str>> = query.split_whitespace().map(meanings).collect();
        let mut hits: Vec<(f32, &App)> = self
            .unique()
            .filter_map(|a| Some((a.score(&query, &words)? + ((installs(&a.id) + 1) as f32).log10() * 12.0, a)))
            .collect();
        hits.sort_by(|a, b| b.0.total_cmp(&a.0).then_with(|| a.1.find_name.cmp(&b.1.find_name)));
        hits.into_iter().map(|h| h.1.id.clone()).collect()
    }

    /// The programs that open this kind of file.
    pub fn opens(&self, mime: &str) -> Vec<String> {
        self.unique().filter(|a| a.mimes.iter().any(|m| m == mime)).map(|a| a.id.clone()).collect()
    }
}

impl App {
    fn score(&self, query: &str, words: &[Vec<&str>]) -> Option<f32> {
        let mut score = match () {
            () if self.find_name == query => 120.0,
            () if self.find_name.starts_with(query) => 50.0,
            () => 0.0,
        };
        for meanings in words {
            // What was written counts for more than what it means: "webbläsare"
            // is not looking for a program named Browser.
            let scores = meanings.iter().enumerate().filter_map(|(i, w)| {
                self.word_score(w).map(|s| if i == 0 { s } else { s.min(20.0) })
            });
            let best = scores.fold(None, |a: Option<f32>, b| {
                Some(a.map_or(b, |a| a.max(b)))
            });
            // Every word has to be there somewhere.
            score += best?;
        }
        Some(score)
    }

    fn word_score(&self, w: &str) -> Option<f32> {
        let starts = |text: &str| text.split(|c: char| !c.is_alphanumeric()).any(|t| t.starts_with(w));
        if starts(&self.find_name) {
            Some(40.0)
        } else if self.find_name.contains(w) {
            Some(25.0)
        } else if starts(&self.find_words) {
            Some(20.0)
        } else if self.id.to_lowercase().contains(w) {
            Some(8.0)
        } else if starts(&self.find_text) {
            Some(2.0)
        } else {
            None
        }
    }

    /// Free software, as far as the licence says.
    pub fn free(&self) -> Option<bool> {
        let l = self.license.to_lowercase();
        if l.is_empty() {
            None
        } else {
            Some(!l.contains("proprietary") && l != "licenseref-scancode-unknown")
        }
    }

    pub fn updated(&self) -> Option<i64> {
        self.releases.first().map(|r| r.time).filter(|t| *t > 0)
    }
}

/// Few programs have Swedish words in the catalogue, so the common ones are
/// also searched for in English.
fn meanings(word: &str) -> Vec<&str> {
    const WORDS: [(&str, &[&str]); 46] = [
        ("anteckning", &["note"]), ("bild", &["image", "picture", "graphics"]), ("bok", &["book"]),
        ("bokföring", &["accounting"]), ("böcker", &["book"]), ("chatt", &["chat"]),
        ("dagbok", &["journal", "diary"]), ("dela", &["share"]), ("e-post", &["email", "mail"]),
        ("ekonomi", &["finance", "budget"]), ("filhanterare", &["file"]), ("foto", &["photo"]),
        ("fjärr", &["remote"]), ("inspelning", &["record"]), ("kalender", &["calendar"]),
        ("kalkyl", &["spreadsheet"]), ("karta", &["map"]), ("kartor", &["map"]), ("klocka", &["clock"]),
        ("kod", &["code"]), ("ljud", &["audio", "sound"]), ("lösenord", &["password"]),
        ("matte", &["math"]), ("mejl", &["email", "mail"]), ("miniräknare", &["calculator"]),
        ("musik", &["music"]), ("nyheter", &["news", "feed"]), ("ordbehandl", &["word processor", "document"]),
        ("ordbok", &["dictionary"]), ("podd", &["podcast"]), ("recept", &["recipe"]), ("redigera", &["edit"]),
        ("rita", &["draw", "paint"]), ("schack", &["chess"]), ("skriva", &["writ"]),
        ("skärm", &["screen", "display"]), ("skärminspelning", &["screen record", "screencast"]),
        ("spel", &["game"]), ("språk", &["language"]), ("säkerhetskopi", &["backup"]),
        ("tangentbord", &["keyboard"]), ("träning", &["fitness", "workout"]), ("tv", &["tv"]),
        ("väder", &["weather"]), ("webbläsare", &["browser"]), ("översätt", &["translat"]),
    ];
    let mut all = vec![word];
    if word.chars().count() >= 3 {
        for (sv, en) in WORDS {
            // "kalend" while it is being written, and "kalendern" afterwards.
            if sv.starts_with(word) || word.starts_with(sv) {
                all.extend(en);
            }
        }
    }
    all
}

/// Some catalogues still write org.gimp.GIMP.desktop.
fn id(s: &str) -> String {
    let s = s.trim();
    s.strip_suffix(".desktop").filter(|r| r.matches('.').count() >= 2).unwrap_or(s).to_string()
}

fn app(c: &Node, origin: &Origin, full_ref: String) -> App {
    let icon = c
        .all("icon")
        .filter(|i| i.attr("type") == Some("cached") && i.attr("scale").is_none_or(|s| s == "1"))
        // A name, never a path out of the folder.
        .filter(|i| !i.text.contains('/'))
        .max_by_key(|i| i.number("width"))
        .map(|i| {
            let size = i.number("width");
            origin.dir.join(format!("icons/{size}x{size}")).join(&i.text)
        });
    let texts = |list: &str, item: &str| -> Vec<String> {
        c.all(list).flat_map(|l| l.all(item)).map(|n| n.text.clone()).collect()
    };
    let mut mimes: Vec<String> = texts("provides", "mediatype");
    mimes.extend(texts("mimetypes", "mimetype"));
    let brand = |scheme: &str| {
        let colours: Vec<&Node> = c.all("branding").flat_map(|b| b.all("color")).collect();
        colours
            .iter()
            .find(|n| n.attr("scheme_preference") == Some(scheme))
            .or(colours.iter().find(|n| n.attr("scheme_preference").is_none()))
            .and_then(|n| color::parse(&n.text))
    };
    let value = |key: &str| {
        c.all("custom").flat_map(|v| v.all("value")).find(|v| v.attr("key") == Some(key)).map(|v| v.text.as_str())
    };
    let name = c.best("name");
    let summary = c.best("summary");
    let developer = c.all("developer").next().map(|d| d.best("name")).filter(|d| !d.is_empty());
    let mut links = Vec::new();
    for u in c.all("url") {
        let kind = match u.attr("type") {
            Some("homepage") => Link::Home,
            Some("help" | "faq") => Link::Help,
            Some("bugtracker") => Link::Bugs,
            Some("vcs-browser") => Link::Code,
            Some("donation") => Link::Donate,
            Some("translate") => Link::Translate,
            _ => continue,
        };
        // It is opened with the browser: nothing but the web.
        if (u.text.starts_with("https://") || u.text.starts_with("http://")) && !links.iter().any(|(k, _)| *k == kind) {
            links.push((kind, u.text.clone()));
        }
    }
    links.sort_by_key(|(k, _)| *k as u8);
    let about = c.localized("description").map(paragraphs).unwrap_or_default();
    let mut releases: Vec<Release> = c
        .all("releases")
        .flat_map(|r| r.all("release"))
        .map(|r| Release {
            version: r.attr("version").unwrap_or("").to_string(),
            time: r.attr("timestamp").and_then(|t| t.parse().ok()).unwrap_or(0),
            notes: r.localized("description").map(paragraphs).unwrap_or_default(),
        })
        .collect();
    releases.sort_by_key(|r| std::cmp::Reverse(r.time));
    releases.truncate(3);

    let id = id(&c.best("id"));
    let mut words = texts("keywords", "keyword");
    let categories = texts("categories", "category");
    words.extend(categories.iter().cloned());
    words.push(summary.clone());
    let plain: Vec<&str> = about
        .iter()
        .map(|p| match p {
            Para::Text(t) | Para::Item(t) | Para::Heading(t) => t.as_str(),
        })
        .collect();
    App {
        remote: origin.remote.clone(),
        full_ref,
        find_name: name.to_lowercase(),
        find_words: words.join(" ").to_lowercase(),
        find_text: plain.join(" ").to_lowercase(),
        developer: developer.unwrap_or_else(|| c.best("developer_name")),
        license: c.best("project_license"),
        applet: c.all("provides").flat_map(|p| p.all("id")).any(|i| i.text == APPLET),
        brand: [brand("light"), brand("dark")],
        verified: match value("flathub::verification::verified") {
            Some("true") => Verified::Yes,
            _ => Verified::No,
        },
        shots: shots(c),
        id, name, summary, about, categories, mimes, links, releases, icon,
    }
}

fn shots(c: &Node) -> Vec<Shot> {
    let mut list: Vec<(bool, Shot)> = c
        .all("screenshots")
        .flat_map(|s| s.all("screenshot"))
        .filter_map(|s| {
            let picture = |i: &Node| Picture {
                width: i.number("width"),
                height: i.number("height"),
                url: i.text.clone(),
            };
            let images: Vec<&Node> = s.all("image").filter(|i| i.text.starts_with("https://")).collect();
            let mut sizes: Vec<Picture> = images
                .iter()
                .filter(|i| i.attr("type") == Some("thumbnail"))
                .map(|i| picture(i))
                .filter(|p| p.width > 0 && p.height > 0)
                .collect();
            // Small ones from Flathub first: the originals are anywhere.
            if sizes.is_empty() {
                sizes = images.iter().map(|i| picture(i)).collect();
            }
            sizes.sort_by_key(|p| p.width);
            (!sizes.is_empty()).then(|| (s.attr("type") == Some("default"), Shot { caption: s.best("caption"), sizes }))
        })
        .collect();
    list.sort_by_key(|(first, _)| !first);
    list.into_iter().map(|(_, s)| s).collect()
}

fn paragraphs(n: &Node) -> Vec<Para> {
    let mut out = Vec::new();
    for c in &n.children {
        match c.name.as_str() {
            "p" if !c.text.is_empty() => out.push(Para::Text(c.text.clone())),
            "heading" if !c.text.is_empty() => out.push(Para::Heading(c.text.clone())),
            "ul" | "ol" => {
                out.extend(c.all("li").filter(|l| !l.text.is_empty()).map(|l| Para::Item(l.text.clone())));
            }
            _ => {}
        }
    }
    out
}

// --- XML ------------------------------------------------------------------------

/// An element. Text in other languages than the user's is not kept.
#[derive(Debug, Default)]
struct Node {
    name: String,
    attrs: Vec<(String, String)>,
    text: String,
    /// In the user's language, and not only the original text.
    local: bool,
    children: Vec<Node>,
}

impl Node {
    fn attr(&self, key: &str) -> Option<&str> {
        self.attrs.iter().find(|a| a.0 == key).map(|a| a.1.as_str())
    }

    fn number(&self, key: &str) -> u32 {
        self.attr(key).and_then(|v| v.parse().ok()).unwrap_or(0)
    }

    fn all<'a, 'n>(&'a self, name: &'n str) -> impl Iterator<Item = &'a Node> + use<'a, 'n> {
        self.children.iter().filter(move |c| c.name == name)
    }

    fn localized(&self, name: &str) -> Option<&Node> {
        self.all(name).find(|c| c.local).or_else(|| self.all(name).next())
    }

    fn best(&self, name: &str) -> String {
        self.localized(name).map(|n| n.text.clone()).unwrap_or_default()
    }
}

/// "sv_SE" and "sv" for a Swedish user.
fn speaks(languages: &[&str], lang: &str) -> bool {
    languages.iter().any(|l| lang == *l || lang.split(['_', '-', '@']).next() == Some(l))
}

/// Call `each` with every component. What is not well-formed ends the reading:
/// the rest is then missing, and what was read still counts.
fn components(xml: impl BufRead, languages: &[&str], mut each: impl FnMut(Node)) {
    let mut reader = Reader::from_reader(xml);
    let mut buf = Vec::new();
    let mut stack: Vec<Node> = Vec::new();
    // Inside an element in another language: how deep.
    let mut skip = 0_usize;
    loop {
        buf.clear();
        let Ok(event) = reader.read_event_into(&mut buf) else { return };
        match event {
            Event::Eof => return,
            Event::Start(_) if skip > 0 => skip += 1,
            Event::End(_) if skip > 0 => skip -= 1,
            _ if skip > 0 => {}
            Event::Start(e) => match open(&e, languages) {
                Some(n) => stack.push(n),
                None => skip = 1,
            },
            Event::Empty(e) => {
                if let (Some(n), Some(parent)) = (open(&e, languages), stack.last_mut()) {
                    parent.children.push(n);
                }
            }
            Event::Text(t) => {
                if let (Some(n), Ok(t)) = (stack.last_mut(), t.decode()) {
                    n.text.push_str(&t);
                }
            }
            Event::CData(t) => {
                if let (Some(n), Ok(t)) = (stack.last_mut(), t.decode()) {
                    n.text.push_str(&t);
                }
            }
            Event::GeneralRef(r) => {
                if let Some(n) = stack.last_mut() {
                    if let Ok(Some(c)) = r.resolve_char_ref() {
                        n.text.push(c);
                    } else if let Ok(name) = r.decode()
                        && let Some(s) = quick_xml::escape::resolve_predefined_entity(&name)
                    {
                        n.text.push_str(s);
                    }
                }
            }
            Event::End(_) => {
                let Some(mut n) = stack.pop() else { return };
                match stack.last_mut() {
                    // <em> and <code> are part of the sentence.
                    Some(parent) if n.name == "em" || n.name == "code" => parent.text.push_str(&n.text),
                    Some(parent) => {
                        n.text = n.text.split_whitespace().collect::<Vec<_>>().join(" ");
                        if n.name == "component" { each(n) } else { parent.children.push(n) }
                    }
                    None => return,
                }
            }
            _ => {}
        }
    }
}

/// None when it is in a language the user does not have.
fn open(e: &quick_xml::events::BytesStart<'_>, languages: &[&str]) -> Option<Node> {
    let mut n = Node { name: String::from_utf8_lossy(e.name().as_ref()).into_owned(), ..Node::default() };
    for a in e.attributes().flatten() {
        let value = a.unescape_value().unwrap_or_default().into_owned();
        if a.key.as_ref() == b"xml:lang" {
            if !speaks(languages, &value) {
                return None;
            }
            n.local = true;
        } else {
            n.attrs.push((String::from_utf8_lossy(a.key.as_ref()).into_owned(), value));
        }
    }
    Some(n)
}

/// The sources' catalogues, Flathub first.
pub fn sort_origins(origins: &mut [Origin]) {
    origins.sort_by_key(|o| (o.remote != "flathub", o.remote.clone()));
}

pub fn exists(dir: &Path) -> bool {
    dir.join("appstream.xml.gz").is_file() || dir.join("appstream.xml").is_file()
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub const XML: &str = r##"<?xml version="1.0"?><components version="0.8">
<component type="desktop-application"><id>org.gimp.GIMP.desktop</id><name>GIMP</name>
 <summary>High-end image creation</summary><summary xml:lang="de">Bilder</summary><summary xml:lang="sv">Skapa bilder</summary>
 <developer id="x"><name>The GIMP team</name></developer>
 <description><p>Paint &amp; <em>retouch</em>
   photos.</p><ul><li>One</li><li>Two</li></ul></description>
 <description xml:lang="de"><p>Malen</p><ul><li>Eins</li></ul></description>
 <icon type="cached" width="64" height="64">org.gimp.GIMP.png</icon>
 <icon type="cached" width="128" height="128">org.gimp.GIMP.png</icon>
 <icon type="cached" width="128" height="128" scale="2">org.gimp.GIMP.png</icon>
 <categories><category>Graphics</category></categories><keywords><keyword>paint</keyword></keywords>
 <provides><mediatype>image/png</mediatype></provides><project_license>GPL-3.0-or-later</project_license>
 <url type="homepage">https://gimp.org</url><url type="help">file:///etc/passwd</url>
 <branding><color type="primary" scheme_preference="light">#f4e4cb</color><color type="primary" scheme_preference="dark">#293a56</color></branding>
 <screenshots><screenshot><image type="source">https://a/2.png</image></screenshot>
  <screenshot type="default"><caption>Main</caption><image type="source">https://a/1.png</image>
  <image type="thumbnail" width="1248" height="702">https://b/1248.png</image><image type="thumbnail" width="624" height="351">https://b/624.png</image></screenshot></screenshots>
 <releases><release version="3.0" timestamp="100"/><release version="3.2" timestamp="200"><description><p>New</p></description></release></releases>
 <bundle type="flatpak">app/org.gimp.GIMP/x86_64/stable</bundle>
 <custom><value key="flathub::verification::verified">true</value></custom></component>
<component type="addon"><id>org.gimp.GIMP.Plugin.X</id><extends>org.gimp.GIMP.desktop</extends><name>X</name><summary>Extra</summary>
 <bundle type="flatpak">runtime/org.gimp.GIMP.Plugin.X/x86_64/3</bundle></component>
<component type="desktop-application"><id>io.github.weather</id><name>Weather</name><summary>Panel</summary>
 <icon type="cached" width="64">../../evil.png</icon><project_license>LicenseRef-proprietary=https://x</project_license>
 <provides><id>com.system76.CosmicApplet</id></provides><bundle type="flatpak">app/io.github.weather/x86_64/stable</bundle></component>
<component type="desktop-application"><id>org.photo.App</id><name>Photo Paint</name><summary>Paint</summary>
 <bundle type="flatpak">app/org.photo.App/x86_64/stable</bundle></component>
<component type="runtime"><id>r</id><name>R</name><bundle type="flatpak">runtime/r/x86_64/1</bundle></component>
</components>"##;

    pub fn catalog() -> Catalog {
        let mut c = Catalog::default();
        let o = Origin { remote: "flathub".into(), dir: "/a".into() };
        c.read(XML.as_bytes(), &o, &["sv"]);
        c
    }

    #[test]
    fn a_program() {
        let c = catalog();
        assert_eq!(c.apps.len(), 3);
        let g = c.get("org.gimp.GIMP").unwrap();
        assert_eq!((g.name.as_str(), g.summary.as_str(), g.developer.as_str()), ("GIMP", "Skapa bilder", "The GIMP team"));
        assert_eq!(g.about, [Para::Text("Paint & retouch photos.".into()), Para::Item("One".into()), Para::Item("Two".into())]);
        assert_eq!(g.icon.as_deref(), Some(Path::new("/a/icons/128x128/org.gimp.GIMP.png")));
        assert_eq!(g.brand, [Some([0xf4, 0xe4, 0xcb]), Some([0x29, 0x3a, 0x56])]);
        assert_eq!((g.verified, g.free(), g.applet), (Verified::Yes, Some(true), false));
        // Only web addresses, and the newest version first.
        assert_eq!(g.links, [(Link::Home, "https://gimp.org".to_string())]);
        assert_eq!(g.releases[0].version, "3.2");
        assert_eq!(g.updated(), Some(200));
        assert_eq!(c.addons(g).count(), 1);
    }

    #[test]
    fn pictures() {
        let c = catalog();
        let shots = &c.get("org.gimp.GIMP").unwrap().shots;
        assert_eq!(shots[0].caption, "Main");
        assert_eq!(shots[0].at(600).unwrap().url, "https://b/624.png");
        assert_eq!(shots[0].at(700).unwrap().url, "https://b/1248.png");
        assert_eq!(shots[0].at(4000).unwrap().url, "https://b/1248.png");
        assert_eq!(shots[1].at(600).unwrap().url, "https://a/2.png");
    }

    #[test]
    fn another_language_and_a_strange_icon() {
        let mut c = Catalog::default();
        let o = Origin { remote: "x".into(), dir: "/a".into() };
        c.read(XML.as_bytes(), &o, &[]);
        assert_eq!(c.get("org.gimp.GIMP").unwrap().summary, "High-end image creation");
        let w = c.get("io.github.weather").unwrap();
        assert!(w.applet && w.icon.is_none() && w.free() == Some(false));
        assert!(c.from("org.gimp.GIMP", "flathub").is_none());
        // Cut off in the middle: what came before is kept.
        let mut c = Catalog::default();
        c.read(&XML.as_bytes()[..XML.find("<component type=\"addon\"").unwrap() + 30], &o, &[]);
        assert_eq!(c.apps.len(), 1);
    }

    #[test]
    fn searching() {
        let c = catalog();
        let find = |q: &str| c.search(q, |_| 0);
        assert_eq!(find("gimp"), ["org.gimp.GIMP"]);
        // In the name before among the keywords.
        assert_eq!(find("paint"), ["org.photo.App", "org.gimp.GIMP"]);
        assert_eq!(find("  "), Vec::<String>::new());
        assert_eq!(find("paint nothing"), Vec::<String>::new());
        // Swedish words find what is only described in English.
        assert_eq!(find("väder"), ["io.github.weather"]);
        assert_eq!(find("foto"), ["org.photo.App", "org.gimp.GIMP"]);
        // Many installations lift a program.
        let popular = c.search("paint", |id| if id == "org.gimp.GIMP" { 90_000_000 } else { 0 });
        assert_eq!(popular[0], "org.gimp.GIMP");
        assert_eq!(c.opens("image/png"), ["org.gimp.GIMP"]);
    }
}
