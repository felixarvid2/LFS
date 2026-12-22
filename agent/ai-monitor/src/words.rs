//! Swedish or English, and how numbers are written.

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

/// A number with the language's decimal sign.
pub fn number(value: f64, decimals: usize) -> String {
    let s = format!("{value:.decimals$}");
    if sv() { s.replace('.', ",") } else { s }
}

/// Bytes with three significant digits: "15.0 GiB" (memory, binary) or
/// "512 GB" (disks and network, decimal, as on the box).
fn scaled(bytes: f64, step: f64, units: [&str; 5]) -> String {
    let mut value = bytes;
    let mut unit = 0;
    // 999.5 and up would be written with four digits.
    while value >= 999.5 && unit < units.len() - 1 {
        value /= step;
        unit += 1;
    }
    let decimals = if unit == 0 || value >= 99.95 { 0 } else { 1 };
    format!("{} {}", number(value, decimals), units[unit])
}

pub fn memory(bytes: u64) -> String {
    scaled(bytes as f64, 1024.0, ["B", "KiB", "MiB", "GiB", "TiB"])
}

pub fn disk(bytes: u64) -> String {
    scaled(bytes as f64, 1000.0, ["B", "kB", "MB", "GB", "TB"])
}

pub fn rate(bytes_per_second: f64) -> String {
    format!("{}/s", scaled(bytes_per_second, 1000.0, ["B", "kB", "MB", "GB", "TB"]))
}

pub fn percent(value: f32) -> String {
    format!("{} %", number(f64::from(value), 0))
}

/// "3 d 4 h", "4 h 12 min", "12 min".
pub fn duration(seconds: u64) -> String {
    let (d, h, m) = (seconds / 86_400, seconds / 3600 % 24, seconds / 60 % 60);
    if d > 0 {
        format!("{d} d {h} h")
    } else if h > 0 {
        format!("{h} h {m} min")
    } else {
        format!("{m} min")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // The tests run in either language: compare without the decimal sign.
    fn plain(s: String) -> String {
        s.replace(',', ".")
    }

    #[test]
    fn sizes() {
        assert_eq!(plain(memory(0)), "0 B");
        assert_eq!(plain(memory(16 * 1024 * 1024 * 1024)), "16.0 GiB");
        assert_eq!(plain(memory(1000)), "1.0 KiB");
        assert_eq!(plain(disk(512_110_190_592)), "512 GB");
        assert_eq!(plain(disk(999_700)), "1.0 MB");
        assert_eq!(plain(rate(1_500_000.0)), "1.5 MB/s");
    }

    #[test]
    fn durations() {
        assert_eq!(duration(59), "0 min");
        assert_eq!(duration(4 * 3600 + 720), "4 h 12 min");
        assert_eq!(duration(3 * 86_400 + 4 * 3600), "3 d 4 h");
    }
}
