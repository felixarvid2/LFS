//! Swedish or English, and how numbers and dates are written.

/// Swedish when the session's language is Swedish, otherwise English.
pub fn sv() -> bool {
    static SV: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *SV.get_or_init(|| {
        ["LC_ALL", "LC_MESSAGES", "LANG"]
            .iter()
            .find_map(|k| std::env::var(k).ok().filter(|v| !v.is_empty()))
            .is_some_and(|v| v.starts_with("sv"))
    })
}

pub fn tr(sv_text: &'static str, en_text: &'static str) -> &'static str {
    if sv() { sv_text } else { en_text }
}

fn number(value: f64, decimals: usize) -> String {
    let s = format!("{value:.decimals$}");
    if sv() { s.replace('.', ",") } else { s }
}

/// "132 MB", "1.4 GB": decimal units, as Flathub writes them.
pub fn size(bytes: u64) -> String {
    let units = ["B", "kB", "MB", "GB", "TB"];
    let (mut value, mut unit) = (bytes as f64, 0);
    while value >= 999.5 && unit < units.len() - 1 {
        value /= 1000.0;
        unit += 1;
    }
    let decimals = usize::from(unit >= 3 && value < 99.95);
    format!("{} {}", number(value, decimals), units[unit])
}

/// "207 000", "1,2 mn": how many times a program was installed.
pub fn count(n: u64) -> String {
    if n >= 1_000_000 {
        return format!("{} {}", number(n as f64 / 1e6, 1), tr("mn", "M"));
    }
    // Three digits say enough.
    let mut step = 1;
    while n / step >= 1000 {
        step *= 10;
    }
    let digits = (n / step * step).to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(if sv() { '\u{a0}' } else { ',' });
        }
        out.push(c);
    }
    out
}

/// Year, month and day of a Unix time (the proleptic Gregorian calendar, UTC).
pub fn ymd(time: i64) -> (i64, usize, i64) {
    let z = time.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(month <= 2), month as usize, doy - (153 * mp + 2) / 5 + 1)
}

/// "21 december 2026".
pub fn date(time: i64) -> String {
    const SV: [&str; 12] = ["januari", "februari", "mars", "april", "maj", "juni", "juli",
                            "augusti", "september", "oktober", "november", "december"];
    const EN: [&str; 12] = ["January", "February", "March", "April", "May", "June", "July",
                            "August", "September", "October", "November", "December"];
    let (y, m, d) = ymd(time);
    format!("{d} {} {y}", if sv() { SV[m - 1] } else { EN[m - 1] })
}

pub fn now() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs() as i64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_and_counts() {
        // The tests run in either language.
        let plain = |s: String| s.replace(',', ".").replace('\u{a0}', ".");
        assert_eq!(plain(size(0)), "0 B");
        assert_eq!(plain(size(132_600_000)), "133 MB");
        assert_eq!(plain(size(1_440_000_000)), "1.4 GB");
        assert_eq!(plain(count(12)), "12");
        assert_eq!(plain(count(206_949)), "206.000");
        assert_eq!(plain(count(1_000)), "1.000");
        assert!(plain(count(12_881_296)).starts_with("12.9 "));
    }

    #[test]
    fn dates() {
        assert_eq!(ymd(0), (1970, 1, 1));
        assert_eq!(ymd(951_782_400), (2000, 2, 29));
        assert_eq!(ymd(1_797_862_172), (2026, 12, 21));
        assert!(date(1_797_862_172).starts_with("21 "));
    }
}
