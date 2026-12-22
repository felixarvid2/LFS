//! Swedish or English, and how times are written.

use jiff::{Timestamp, Zoned, civil::Date, tz::TimeZone};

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

pub fn tr<'a>(sv_text: &'a str, en_text: &'a str) -> &'a str {
    if sv() { sv_text } else { en_text }
}

pub fn local(t: Timestamp) -> Zoned {
    t.to_zoned(TimeZone::system())
}

/// "14:03"
pub fn clock(t: Timestamp) -> String {
    let z = local(t);
    format!("{:02}:{:02}", z.hour(), z.minute())
}

/// "Idag", "Igår", "3 december", "3 december 2025".
pub fn day(d: Date, today: Date) -> String {
    const SV: [&str; 12] = ["januari", "februari", "mars", "april", "maj", "juni", "juli", "augusti", "september",
        "oktober", "november", "december"];
    const EN: [&str; 12] = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
        "October", "November", "December"];
    if d == today {
        return tr("Idag", "Today").into();
    }
    if d.tomorrow().is_ok_and(|t| t == today) {
        return tr("Igår", "Yesterday").into();
    }
    let month = if sv() { SV } else { EN }[usize::from(d.month() as u8) - 1];
    if d.year() == today.year() { format!("{} {month}", d.day()) } else { format!("{} {month} {}", d.day(), d.year()) }
}

pub fn today() -> Date {
    Zoned::now().date()
}

#[cfg(test)]
mod tests {
    use super::*;
    use jiff::civil::date;

    #[test]
    fn days() {
        let today = date(2026, 1, 1);
        assert_eq!(day(today, today), tr("Idag", "Today"));
        assert_eq!(day(date(2025, 12, 31), today), tr("Igår", "Yesterday"));
        assert!(day(date(2025, 12, 3), today).ends_with("2025"));
        assert!(day(date(2026, 3, 3), date(2026, 5, 1)).starts_with("3 "));
    }
}
