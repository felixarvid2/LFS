//! The same rules as ai-install's check(), so that the pages can say what is
//! wrong before anything runs. ai-install checks again; it decides.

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

const RESERVED: [&str; 4] = ["root", "live", "ai", "ai-llm"];

pub fn user_name(name: &str) -> Result<(), &'static str> {
    let mut chars = name.chars();
    let first_ok = chars.next().is_some_and(|c| c.is_ascii_lowercase() || c == '_');
    let rest_ok = chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-');
    if name.is_empty() {
        Err(tr("Välj ett användarnamn.", "Choose a user name."))
    } else if !first_ok || !rest_ok || name.len() > 32 {
        Err(tr("Små bokstäver a–z, siffror, - och _, och först en bokstav.",
               "Small letters a–z, digits, - and _, starting with a letter."))
    } else if RESERVED.contains(&name) {
        Err(tr("Det namnet används av systemet.", "That name is used by the system."))
    } else {
        Ok(())
    }
}

pub fn full_name(name: &str) -> Result<(), &'static str> {
    if name.contains([':', ',', '\n']) {
        Err(tr("Namnet får inte innehålla : eller ,", "The name may not contain : or ,"))
    } else {
        Ok(())
    }
}

pub fn host_name(name: &str) -> Result<(), &'static str> {
    let ok = !name.is_empty()
        && name.len() <= 63
        && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
        && !name.starts_with('-')
        && !name.ends_with('-');
    if ok {
        Ok(())
    } else {
        Err(tr("Bokstäver a–z, siffror och -, högst 63 tecken.",
               "Letters a–z, digits and -, at most 63 characters."))
    }
}

pub fn passwords(a: &str, b: &str) -> Result<(), &'static str> {
    if a.is_empty() {
        Err(tr("Välj ett lösenord.", "Choose a password."))
    } else if a.contains('\n') {
        Err(tr("Lösenordet får inte innehålla radbrytningar.", "The password may not contain line breaks."))
    } else if a != b {
        Err(tr("Lösenorden är inte lika.", "The passwords differ."))
    } else {
        Ok(())
    }
}

/// "Felix Arvid" -> "felix", "Åsa Öberg" -> "asa".
pub fn suggest_user(full: &str) -> String {
    let first = full.split_whitespace().next().unwrap_or("");
    let mut out: String = first
        .to_lowercase()
        .chars()
        .map(|c| match c {
            'å' | 'ä' | 'á' | 'à' | 'â' => 'a',
            'ö' | 'ø' | 'ó' | 'ò' | 'ô' => 'o',
            'é' | 'è' | 'ê' | 'ë' => 'e',
            'ü' | 'ú' | 'ù' => 'u',
            'í' | 'ì' | 'ï' => 'i',
            c => c,
        })
        .filter(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == '-' || *c == '_')
        .collect();
    while out.starts_with(|c: char| !c.is_ascii_lowercase()) && !out.is_empty() {
        out.remove(0);
    }
    out.truncate(32);
    out
}

/// Disk sizes the way the box says them: 512 GB, not 476.9 GiB.
pub fn size(bytes: u64) -> String {
    let gb = bytes as f64 / 1e9;
    if gb >= 1000.0 {
        format!("{:.1} TB", gb / 1000.0)
    } else if gb >= 10.0 {
        format!("{gb:.0} GB")
    } else {
        format!("{gb:.1} GB")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn user_names_follow_ai_install() {
        assert!(user_name("felix").is_ok());
        assert!(user_name("_svc-2").is_ok());
        for bad in ["", "Felix", "1felix", "fe lix", "root", "live", "ai", "ai-llm", &"a".repeat(33)] {
            assert!(user_name(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn host_and_full_names() {
        assert!(host_name("legion").is_ok() && host_name("ai-lfs").is_ok());
        assert!(host_name("").is_err() && host_name("-a").is_err() && host_name("a b").is_err());
        assert!(full_name("Felix Arvid").is_ok() && full_name("a:b").is_err());
    }

    #[test]
    fn passwords_must_match() {
        assert!(passwords("x", "x").is_ok());
        assert!(passwords("", "").is_err() && passwords("x", "y").is_err());
    }

    #[test]
    fn suggested_user_names_are_valid() {
        assert_eq!(suggest_user("Felix Arvid"), "felix");
        assert_eq!(suggest_user("Åsa Öberg"), "asa");
        assert_eq!(suggest_user("  "), "");
        assert_eq!(suggest_user("3D Kalle"), "d");
    }

    #[test]
    fn sizes_like_on_the_box() {
        assert_eq!(size(512_110_190_592), "512 GB");
        assert_eq!(size(2_000_398_934_016), "2.0 TB");
        assert_eq!(size(8_053_063_680), "8.1 GB");
    }
}
