//! How well a name answers what was typed.

/// Lower case and without accents, one letter for one letter, so that "skarm"
/// finds "Skärm". (An "ö" typed still finds "ö".)
pub fn fold(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    fold_into(text, &mut out);
    out
}

pub fn fold_into(text: &str, out: &mut String) {
    for c in text.chars() {
        if c.is_ascii() {
            out.push(c.to_ascii_lowercase());
            continue;
        }
        for c in c.to_lowercase() {
            match c {
                'å' | 'ä' | 'á' | 'à' | 'â' | 'ã' | 'ā' => out.push('a'),
                'ö' | 'ó' | 'ò' | 'ô' | 'õ' | 'ø' => out.push('o'),
                'é' | 'è' | 'ê' | 'ë' | 'ē' => out.push('e'),
                'ü' | 'ú' | 'ù' | 'û' => out.push('u'),
                'í' | 'ì' | 'î' | 'ï' => out.push('i'),
                'ç' | 'č' => out.push('c'),
                'ñ' => out.push('n'),
                'š' => out.push('s'),
                'ž' => out.push('z'),
                'æ' => out.push_str("ae"),
                // Letters with their accent apart, as macOS names files.
                '\u{300}'..='\u{36f}' => {}
                c => out.push(c),
            }
        }
    }
}

pub fn words(query: &str) -> Vec<String> {
    fold(query).split_whitespace().map(str::to_string).collect()
}

/// A letter that begins a word.
fn starts_word(text: &str, at: usize) -> bool {
    text[..at].chars().next_back().is_none_or(|c| !c.is_alphanumeric())
}

/// How well one typed word fits a name, both folded: 100 for the whole name
/// down to 45 for a part inside a word.
pub fn part(word: &str, name: &str) -> Option<u32> {
    let mut best = None;
    for (at, _) in name.match_indices(word) {
        let end = at + word.len();
        let whole = name[end..].chars().next().is_none_or(|c| !c.is_alphanumeric());
        let score = match (at == 0, starts_word(name, at), whole) {
            (true, _, true) if end == name.len() => 100,
            (true, _, true) => 94,
            (true, _, false) => 90,
            (_, true, true) => 82,
            (_, true, false) => 75,
            _ => 45,
        };
        best = best.max(Some(score));
    }
    best
}

/// "lw" for LibreOffice Writer, "vsc" for Visual Studio Code.
fn initials(word: &str, name: &str) -> bool {
    let mut heads = name.split(|c: char| !c.is_alphanumeric()).filter_map(|w| w.chars().next());
    word.chars().count() >= 2 && word.chars().all(|c| heads.next() == Some(c))
}

/// One letter wrong, missing, extra or swapped with its neighbour.
fn nearly(word: &str, name: &str) -> bool {
    let w: Vec<char> = word.chars().collect();
    if w.len() < 4 {
        return false;
    }
    name.split(|c: char| !c.is_alphanumeric()).any(|n| {
        let n: Vec<char> = n.chars().collect();
        // While typing, the name may well be longer.
        (w.len().saturating_sub(1)..=w.len() + 1).any(|len| len <= n.len() && one_off(&w, &n[..len]))
    })
}

fn one_off(a: &[char], b: &[char]) -> bool {
    let same = a.iter().zip(b).take_while(|(x, y)| x == y).count();
    let (a, b) = (&a[same..], &b[same..]);
    // The first letter is seldom wrong; without this everything looks alike.
    if same == 0 {
        return false;
    }
    match (a, b) {
        ([], []) => true,
        ([x, y, a @ ..], [p, q, b @ ..]) if x == q && y == p && a == b => true,
        ([_, a @ ..], [_, b @ ..]) if a == b => true,
        ([_, a @ ..], b) if a == b => true,
        (a, [_, b @ ..]) if a == b => true,
        _ => false,
    }
}

/// What a program or a page is found by, folded.
#[derive(Debug, Default, Clone)]
pub struct Found {
    pub name: String,
    /// Its other names and keywords.
    pub also: Vec<String>,
    /// What it says about itself.
    pub about: String,
}

impl Found {
    /// Every word must fit somewhere. None if one does not.
    pub fn score(&self, words: &[String]) -> Option<u32> {
        if words.is_empty() {
            return None;
        }
        // Typed exactly as it is called, spaces and all.
        if words.len() > 1 && self.name.starts_with(&words.join(" ")) {
            return Some(95);
        }
        let mut sum = 0;
        for w in words {
            sum += self.word(w)?;
        }
        Some(sum / words.len() as u32)
    }

    fn word(&self, w: &str) -> Option<u32> {
        // One letter only says how something begins.
        let short = w.chars().count() == 1;
        let name = part(w, &self.name).filter(|s| !short || *s >= 75);
        let also = self.also.iter().filter_map(|a| part(w, a)).max().filter(|s| *s >= 75).map(|s| s * 7 / 10);
        let about = part(w, &self.about).filter(|s| *s >= 75 && !short).map(|_| 30);
        name.max(also).max(about).or_else(|| match () {
            () if initials(w, &self.name) => Some(60),
            () if nearly(w, &self.name) => Some(25),
            () => None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn found(name: &str, also: &[&str], about: &str) -> Found {
        Found { name: fold(name), also: also.iter().map(|a| fold(a)).collect(), about: fold(about) }
    }

    #[test]
    fn folds() {
        assert_eq!(fold("Skärmar ÅÄÖ é"), "skarmar aao e");
        assert_eq!(fold("a\u{30a}ngstro\u{308}m"), "angstrom");
        assert_eq!(words("  Två  ord "), ["tva", "ord"]);
    }

    #[test]
    fn order_of_fits() {
        let s = |w: &str, n: &str| part(w, n);
        assert_eq!(s("firefox", "firefox"), Some(100));
        assert!(s("fire", "firefox") > s("fire", "mozilla firefox"));
        assert!(s("fox", "mozilla fox") > s("fox", "firefox"));
        assert_eq!(s("x", "abc"), None);
        // The best of several places counts.
        assert_eq!(s("a", "ba a"), Some(82));
    }

    #[test]
    fn programs() {
        let writer = found("LibreOffice Writer", &["ordbehandlare", "Dokument"], "Skapa och redigera text");
        let q = |t: &str| writer.score(&words(t));
        assert!(q("libre") > q("writer"));
        assert!(q("writer") > q("dokument"));
        assert!(q("dokument") > q("redigera"));
        assert_eq!(q("lw"), Some(60));
        assert_eq!(q("wirter"), Some(25));
        assert_eq!(q("writr"), Some(25));
        assert_eq!(q("libreoffice wr"), Some(95));
        assert!(q("writer libre").is_some());
        assert_eq!(q("writer gimp"), None);
        assert_eq!(q(""), None);
    }

    #[test]
    fn one_letter_begins_a_word() {
        assert_eq!(found("Filer", &["mapp"], "").score(&words("r")), None);
        assert!(found("Filer", &["mapp"], "").score(&words("f")).is_some());
        assert!(found("Filer", &["mapp"], "").score(&words("m")).is_some());
    }

    #[test]
    fn typos_only_when_close() {
        assert!(nearly("fierfox", "firefox"));
        assert!(nearly("fire", "firefox"));
        assert!(nearly("firfox", "firefox"));
        assert!(!nearly("fir", "far"));
        assert!(!nearly("termos", "terminal"));
        assert!(!nearly("birefox", "firefox"));
    }
}
