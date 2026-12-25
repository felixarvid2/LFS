//! The graphics mode of a hybrid laptop: recipes/gpu-mode. Reading it needs
//! no rights; choosing one goes through pkexec, and polkit asks for the
//! password. A mode takes effect at the next restart.

use std::process::Stdio;

use serde_json::Value;

use crate::words::tr;

const PROGRAM: &str = "/usr/bin/gpu-mode";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Hybrid,
    Amd,
    Nvidia,
}

impl Mode {
    pub const ALL: [Mode; 3] = [Mode::Hybrid, Mode::Amd, Mode::Nvidia];

    /// On the command line and in gpu-mode's answers.
    pub fn word(self) -> &'static str {
        match self {
            Mode::Hybrid => "hybrid",
            Mode::Amd => "amd",
            Mode::Nvidia => "nvidia",
        }
    }

    fn from_word(word: &str) -> Option<Mode> {
        Mode::ALL.into_iter().find(|m| m.word() == word)
    }

    pub fn name(self) -> &'static str {
        match self {
            Mode::Hybrid => tr("Hybrid", "Hybrid"),
            Mode::Amd => tr("Bara AMD", "Only AMD"),
            Mode::Nvidia => tr("NVIDIA", "NVIDIA"),
        }
    }

    pub fn about(self) -> &'static str {
        match self {
            Mode::Hybrid => tr(
                "AMD ritar skrivbordet. NVIDIA-kortet sover tills ett program behöver det. Passar oftast bäst.",
                "AMD draws the desktop. The NVIDIA card sleeps until a program needs it. Best for most uses.",
            ),
            Mode::Amd => tr(
                "NVIDIA-kortet är avstängt, för längsta batteritid. Spel på kortet, CUDA och den lokala modellen fungerar inte.",
                "The NVIDIA card is switched off, for the longest battery life. Games on the card, CUDA and the local model do not work.",
            ),
            Mode::Nvidia => tr(
                "NVIDIA ritar skrivbordet och alla program. Kortet sover aldrig, så batteriet räcker kortare.",
                "NVIDIA draws the desktop and every program. The card never sleeps, so the battery lasts shorter.",
            ),
        }
    }

    /// What to know before choosing it.
    pub fn warning(self) -> &'static str {
        match self {
            Mode::Hybrid => tr(
                "AMD ritar skrivbordet och NVIDIA-kortet används vid behov.",
                "AMD draws the desktop and the NVIDIA card is used when needed.",
            ),
            Mode::Amd => tr(
                "NVIDIA-kortet stängs av helt. En skärm i en port som hör till NVIDIA, ofta HDMI, blir svart.",
                "The NVIDIA card is switched off entirely. A screen in a port that belongs to NVIDIA, often HDMI, goes black.",
            ),
            Mode::Nvidia => tr(
                "NVIDIA-kortet ritar allt och är alltid vaket. Datorn blir varmare och batteriet räcker kortare.",
                "The NVIDIA card draws everything and is always awake. The computer gets warmer and the battery lasts shorter.",
            ),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Status {
    /// Chosen; takes effect at the next restart if it is not the running one.
    pub chosen: Mode,
    pub running: Mode,
    /// Why the running mode is not in effect.
    pub problem: Option<String>,
    pub refused: Vec<(Mode, String)>,
    /// The card is switched off, and whether its port has cut the power.
    pub off: Option<bool>,
}

impl Status {
    pub fn restart(&self) -> bool {
        self.chosen != self.running
    }

    pub fn refusal(&self, mode: Mode) -> Option<&'static str> {
        self.refused.iter().find(|(m, _)| *m == mode).map(|(_, code)| why(code))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Failure {
    /// The password was not given: nothing to say about it.
    Dismissed,
    Because(String),
}

/// gpu-mode's codes in words.
pub fn why(code: &str) -> &'static str {
    match code {
        "no-card" => tr("Inget NVIDIA-kort hittades.", "No NVIDIA card was found."),
        "only-card" => tr(
            "NVIDIA-kortet är det enda som används (BIOS står på det dedikerade kortet). Utan det blir skärmen svart.",
            "The NVIDIA card is the only one in use (the BIOS is set to the dedicated card). Without it the screen goes black.",
        ),
        "screen-on-nvidia" => tr(
            "Ingen skärm är ansluten till AMD-grafiken. Utan NVIDIA-kortet blir det svart.",
            "No screen is connected to the AMD graphics. Without the NVIDIA card it goes black.",
        ),
        "no-driver" => tr("NVIDIA:s drivrutin är inte igång.", "NVIDIA's driver is not running."),
        _ => tr("Något gick fel. Loggen för systemd-udevd kan säga mer.",
                "Something went wrong. The log of systemd-udevd may say more."),
    }
}

fn parse(text: &str) -> Option<Status> {
    let v: Value = serde_json::from_str(text).ok()?;
    let mode = |k: &str| v.get(k)?.as_str().and_then(Mode::from_word);
    let card = v.get("card").filter(|c| c.is_object())?;
    Some(Status {
        chosen: mode("mode")?,
        running: mode("running")?,
        problem: v.get("problem").and_then(Value::as_str).map(str::to_string),
        refused: v.get("refused").and_then(Value::as_object).into_iter().flatten()
            .filter_map(|(m, code)| Some((Mode::from_word(m)?, code.as_str()?.to_string())))
            .collect(),
        off: (card.get("off") == Some(&Value::Bool(true)))
            .then(|| card.get("power").and_then(Value::as_str) == Some("D3cold")),
    })
}

/// None: gpu-mode is not installed, or there is no NVIDIA card to choose about.
pub async fn read() -> Option<Status> {
    let program = std::env::var("AI_GPU_MODE").unwrap_or_else(|_| PROGRAM.into());
    let out = tokio::process::Command::new(program)
        .args(["status", "--json"])
        .stdin(Stdio::null())
        .output()
        .await
        .ok()?;
    parse(&String::from_utf8_lossy(&out.stdout))
}

pub async fn choose(mode: Mode) -> Result<(), Failure> {
    let out = tokio::process::Command::new("pkexec")
        .args([PROGRAM, "set", mode.word(), "--json"])
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| Failure::Because(format!("pkexec: {e}")))?;
    answer(out.status.code(), &String::from_utf8_lossy(&out.stdout), &String::from_utf8_lossy(&out.stderr))
}

fn answer(code: Option<i32>, out: &str, err: &str) -> Result<(), Failure> {
    if let Ok(v) = serde_json::from_str::<Value>(out) {
        return match v.get("error").and_then(Value::as_str) {
            Some("failed") => Err(Failure::Because(
                v.get("why").and_then(Value::as_str).unwrap_or("gpu-mode").to_string(),
            )),
            Some(e) => Err(Failure::Because(why(e).to_string())),
            None => Ok(()),
        };
    }
    Err(match code {
        // The dialog was closed
        Some(126) => Failure::Dismissed,
        Some(127) => Failure::Because(tr("Du fick inte lov att göra det.", "You were not allowed to do that.").into()),
        _ => Failure::Because(err.lines().last().unwrap_or("pkexec").to_string()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_gpu_modes_answer() {
        let s = parse(r#"{"mode":"amd","running":"hybrid","restart":true,"problem":null,
            "card":{"slot":"0000:01:00.0","off":false,"power":null},"refused":{"nvidia":"no-driver","x":"y"}}"#).unwrap();
        assert!(s.restart() && s.chosen == Mode::Amd && s.off.is_none());
        assert_eq!(s.refusal(Mode::Nvidia), Some(why("no-driver")));
        assert_eq!(s.refusal(Mode::Amd), None);
        let off = |power: &str| {
            parse(&format!(r#"{{"mode":"amd","running":"amd","card":{{"off":true,"power":{power}}}}}"#)).unwrap()
        };
        assert_eq!(off(r#""D3cold""#).off, Some(true));
        assert_eq!(off(r#""D0""#).off, Some(false));
        assert!(!off("null").restart());
        // No NVIDIA card, an unknown mode, or no answer: nothing to choose.
        assert_eq!(parse(r#"{"mode":"hybrid","running":"hybrid","card":null}"#), None);
        assert_eq!(parse(r#"{"mode":"turbo","running":"hybrid","card":{}}"#), None);
        assert_eq!(parse(""), None);
    }

    #[test]
    fn the_answer_to_a_choice() {
        assert_eq!(answer(Some(0), r#"{"mode":"amd"}"#, ""), Ok(()));
        assert_eq!(answer(Some(126), "", "Request dismissed"), Err(Failure::Dismissed));
        assert_eq!(answer(Some(1), r#"{"error":"only-card","why":"x"}"#, ""),
                   Err(Failure::Because(why("only-card").into())));
        assert_eq!(answer(Some(1), r#"{"error":"failed","why":"Read-only file system"}"#, ""),
                   Err(Failure::Because("Read-only file system".into())));
        assert!(matches!(answer(Some(127), "", "Not authorized"), Err(Failure::Because(_))));
    }
}
