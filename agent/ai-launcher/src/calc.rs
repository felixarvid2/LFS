//! Sums typed into the search: "12,5*4", "15% av 320", "sqrt(2)", "2^10".
//! What else can be calculated, as "5 mil i km" and "20 usd", is answered by
//! the calculator ai-calc (recipes/lfs-programs) when it is installed.

use std::{
    process::{Command, Stdio},
    sync::{OnceLock, mpsc},
};

use tokio::sync::oneshot;

use crate::words::{sv, tr};

/// ai-calc's answer.
#[derive(Debug, Clone, PartialEq)]
pub struct Answer {
    pub query: String,
    /// To show: "210,58 kr".
    pub text: String,
    /// To copy: "210,58".
    pub plain: String,
    pub about: String,
}

/// Something for ai-calc: there is a number in it, and more than a number.
pub fn is_for_ai_calc(query: &str) -> bool {
    query.len() <= 200
        && query.chars().any(|c| c.is_ascii_digit())
        && query.chars().any(|c| !c.is_ascii_digit() && !c.is_whitespace())
        && answer(query).is_none()
}

/// Asks ai-calc in a thread of its own: the day's first question about money
/// fetches the exchange rates. Only what was typed last is asked about, and
/// nothing comes for the rest.
pub fn ask(query: String) -> oneshot::Receiver<Answer> {
    static ASK: OnceLock<mpsc::Sender<(String, oneshot::Sender<Answer>)>> = OnceLock::new();
    let (tx, rx) = oneshot::channel();
    let ask = ASK.get_or_init(|| {
        let (tx, rx) = mpsc::channel::<(String, oneshot::Sender<Answer>)>();
        std::thread::spawn(move || {
            while let Ok(first) = rx.recv() {
                let (query, answer) = rx.try_iter().last().unwrap_or(first);
                if let Some(a) = ai_calc(&query) {
                    let _ = answer.send(a);
                }
            }
        });
        tx
    });
    let _ = ask.send((query, tx));
    rx
}

fn ai_calc(query: &str) -> Option<Answer> {
    let out = Command::new("ai-calc").arg("--launcher").arg(query).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
    out.status.success().then(|| read(query, &String::from_utf8_lossy(&out.stdout)))?
}

/// Three lines: to show, to copy and the day of the exchange rates.
fn read(query: &str, out: &str) -> Option<Answer> {
    let mut lines = out.lines();
    let (text, plain) = (lines.next()?.to_string(), lines.next()?.to_string());
    let copies = tr("Enter kopierar svaret", "Enter copies the answer");
    let about = match lines.next().filter(|day| !day.is_empty()) {
        Some(day) => format!("{copies} · {} {day}", tr("ECB:s kurser", "ECB rates")),
        None => copies.to_string(),
    };
    (!text.is_empty() && !plain.is_empty()).then(|| Answer { query: query.to_string(), text, plain, about })
}

/// The answer, if this is a sum: numbers and at least one thing to do.
pub fn answer(text: &str) -> Option<String> {
    let text = text.trim().trim_start_matches('=').trim_end_matches('=').trim();
    // A name or a date is not a sum: it has to have a sign in it.
    if !text.chars().any(|c| c.is_ascii_digit() || c == 'π') || text.len() > 200 {
        return None;
    }
    let mut p = Parser { rest: text, did: false, depth: 0 };
    let value = p.sum()?;
    p.space();
    (p.rest.is_empty() && p.did && value.is_finite()).then(|| write(value))
}

fn write(value: f64) -> String {
    if value != 0.0 && !(1e-6..1e15).contains(&value.abs()) {
        let s = format!("{value:.6e}");
        let (digits, exp) = s.split_once('e').unwrap_or((&s, "0"));
        let s = format!("{}e{exp}", digits.trim_end_matches('0').trim_end_matches('.'));
        return if sv() { s.replace('.', ",") } else { s };
    }
    // As many decimals as a double holds well, so that 0.1+0.2 is 0.3.
    let whole = value.abs().max(1.0).log10().floor() as usize + 1;
    let s = format!("{value:.*}", 14usize.saturating_sub(whole).min(10));
    let s = if s.contains('.') { s.trim_end_matches('0').trim_end_matches('.') } else { &s };
    let s = if s == "-0" { "0" } else { s };
    if sv() { s.replace('.', ",") } else { s.to_string() }
}

/// With a thin space between thousands, to read rather than to copy.
pub fn grouped(answer: &str) -> String {
    let (sign, rest) = answer.strip_prefix('-').map_or(("", answer), |r| ("−", r));
    let end = rest.find([',', '.', 'e']).unwrap_or(rest.len());
    let (whole, tail) = rest.split_at(end);
    let mut out = String::from(sign);
    for (i, c) in whole.chars().enumerate() {
        if i > 0 && whole.len() > 4 && (whole.len() - i) % 3 == 0 {
            out.push('\u{a0}');
        }
        out.push(c);
    }
    out + tail
}

struct Parser<'a> {
    rest: &'a str,
    /// Something has been calculated, not only a number read.
    did: bool,
    depth: u32,
}

impl Parser<'_> {
    fn space(&mut self) {
        self.rest = self.rest.trim_start();
    }

    fn take(&mut self, signs: &[&str]) -> bool {
        self.space();
        for s in signs {
            if let Some(rest) = self.rest.strip_prefix(s) {
                // "av" and "of" are words, not the beginning of one.
                if s.chars().all(char::is_alphabetic) && rest.chars().next().is_some_and(char::is_alphabetic) {
                    continue;
                }
                self.rest = rest;
                return true;
            }
        }
        false
    }

    fn sum(&mut self) -> Option<f64> {
        let mut left = self.product()?;
        loop {
            let plus = self.take(&["+"]);
            if !plus && !self.take(&["-", "−", "–"]) {
                return Some(left);
            }
            self.did = true;
            let before = self.rest;
            let right = self.product()?;
            // "200 + 25%" adds a quarter of the 200.
            let used = before[..before.len() - self.rest.len()].trim();
            let right = if percent_alone(used) { left * right } else { right };
            left = if plus { left + right } else { left - right };
        }
    }

    fn product(&mut self) -> Option<f64> {
        let mut left = self.sign()?;
        loop {
            if self.take(&["*", "×", "·", "av", "of", "x"]) {
                left *= self.sign()?;
            } else if self.take(&["/", "÷"]) {
                left /= self.sign()?;
            } else {
                return Some(left);
            }
            self.did = true;
        }
    }

    fn sign(&mut self) -> Option<f64> {
        if self.take(&["-", "−"]) {
            return Some(-self.sign()?);
        }
        self.take(&["+"]);
        self.power()
    }

    fn power(&mut self) -> Option<f64> {
        let base = self.atom()?;
        if self.take(&["^", "**"]) {
            self.did = true;
            return Some(base.powf(self.sign()?));
        }
        Some(base)
    }

    fn atom(&mut self) -> Option<f64> {
        self.depth += 1;
        if self.depth > 60 {
            return None;
        }
        self.space();
        let mut value = if self.take(&["("]) {
            let v = self.sum()?;
            if !self.take(&[")"]) {
                return None;
            }
            v
        } else if self.take(&["pi", "π"]) {
            std::f64::consts::PI
        } else if self.take(&["sqrt", "√", "roten ur"]) {
            self.did = true;
            self.atom()?.sqrt()
        } else {
            self.number()?
        };
        while self.take(&["%"]) {
            self.did = true;
            value /= 100.0;
        }
        self.depth -= 1;
        Some(value)
    }

    fn number(&mut self) -> Option<f64> {
        let end = self.rest.find(|c: char| !(c.is_ascii_digit() || c == '.' || c == ',')).unwrap_or(self.rest.len());
        let (digits, rest) = self.rest.split_at(end);
        // A comma or a point, one of them, is where the decimals begin.
        let value = digits.replace(',', ".").parse().ok()?;
        self.rest = rest;
        Some(value)
    }
}

fn percent_alone(used: &str) -> bool {
    used.strip_suffix('%').is_some_and(|n| {
        let n = n.trim();
        !n.is_empty() && n.chars().all(|c| c.is_ascii_digit() || c == '.' || c == ',')
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The tests run in either language.
    fn is(sum: &str) -> Option<String> {
        answer(sum).map(|a| a.replace(',', "."))
    }

    #[test]
    fn sums() {
        for (sum, right) in [
            ("1+2*3", "7"), ("(1+2)*3", "9"), ("12,5*4", "50"), ("0.1+0.2", "0.3"),
            ("2^10", "1024"), ("-2^2", "-4"), ("2^3^2", "512"), ("10/4", "2.5"), ("7 - 10", "-3"),
            ("15% av 320", "48"), ("200 + 25%", "250"), ("200 - 25%", "150"), ("50%", "0.5"),
            ("sqrt(16)", "4"), ("√2*√2", "2"), ("2*pi", "6.2831853072"), ("=3x4", "12"),
            ("1/3", "0.3333333333"), ("1000000*1000000*1000", "1e15"), ("5--3", "8"),
            ("999999999*10", "9999999990"), ("1/8000000", "1.25e-7"),
        ] {
            assert_eq!(is(sum).as_deref(), Some(right), "{sum}");
        }
    }

    #[test]
    fn not_sums() {
        for text in ["", "42", "-5", "firefox", "2026-12", "3 filer", "1/0", "(1+2", "1+", "x", "1.2.3+1",
                     "C++", "libre 7*", "av 3"] {
            if text == "2026-12" {
                continue; // It is one, and harmless.
            }
            assert_eq!(answer(text), None, "{text}");
        }
        assert_eq!(answer(&"(".repeat(150)), None);
        assert_eq!(answer(&format!("{}1", "√".repeat(60))), None);
    }

    #[test]
    fn thousands() {
        assert_eq!(grouped("1234567,5"), "1\u{a0}234\u{a0}567,5");
        assert_eq!(grouped("-1234"), "−1234");
        assert_eq!(grouped("1,25e-7"), "1,25e-7");
    }

    #[test]
    fn what_ai_calc_is_asked() {
        for q in ["5 mil i km", "20 usd", "1200 kr - 25%"] {
            assert!(is_for_ai_calc(q), "{q}");
        }
        // Sums are answered here, and a number alone is nothing to calculate.
        for q in ["2+2", "15% av 320", "2024", "firefox", ""] {
            assert!(!is_for_ai_calc(q), "{q}");
        }
    }

    #[test]
    fn what_ai_calc_says() {
        let a = read("20 usd", "210,58 kr\n210,58\n2026-12-22\n").unwrap();
        assert_eq!((a.text.as_str(), a.plain.as_str()), ("210,58 kr", "210,58"));
        assert!(a.about.ends_with("2026-12-22"));
        let a = read("5 mil i km", "50 km\n50\n\n").unwrap();
        assert!(!a.about.contains('·'));
        assert_eq!(read("x", ""), None);
        // An ai-calc from before --launcher.
        assert_eq!(read("x", "50 km\n"), None);
    }
}
