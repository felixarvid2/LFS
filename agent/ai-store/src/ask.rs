//! How a question is put to the agent: a terminal with `ai -i`, as the
//! health notifications and the system panel do it.

use std::{
    env,
    os::unix::process::CommandExt,
    process::{Command, Stdio},
};

use crate::words::tr;

/// The terminals the launcher and the notifications use
/// (agent/src/ai_agent/launcher_plugin.py), in the same order.
const TERMINALS: [&[&str]; 6] = [
    &["ai-terminal", "-e"],
    &["cosmic-term", "-e"],
    &["foot"],
    &["alacritty", "-e"],
    &["kitty"],
    &["xterm", "-e"],
];

fn terminal() -> Option<Vec<String>> {
    if let Ok(custom) = env::var("AI_TERMINAL")
        && !custom.trim().is_empty()
    {
        return Some(custom.split_whitespace().map(str::to_string).collect());
    }
    let dirs = env::var_os("PATH")?;
    TERMINALS
        .iter()
        .find(|t| env::split_paths(&dirs).any(|d| d.join(t[0]).is_file()))
        .map(|t| t.iter().map(|s| s.to_string()).collect())
}

fn command(mut terminal: Vec<String>, question: &str) -> Vec<String> {
    terminal.extend(["ai", "-i", "--", question].map(str::to_string));
    terminal
}

/// Open a terminal where the agent answers.
pub fn ask(question: &str) -> Result<(), String> {
    let terminal = terminal().ok_or_else(|| {
        tr("Hittar ingen terminal att fråga agenten i.", "Found no terminal to ask the agent in.").to_string()
    })?;
    start(&command(terminal, question))
}

/// Open a web page.
pub fn browse(url: &str) -> Result<(), String> {
    start(&["xdg-open".to_string(), url.to_string()])
}

fn start(argv: &[String]) -> Result<(), String> {
    let mut child = Command::new(&argv[0])
        .args(&argv[1..])
        .current_dir(env::var("HOME").unwrap_or_else(|_| "/".into()))
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|e| format!("{}: {e}", argv[0]))?;
    // Take care of its exit, so that it does not stay as a zombie.
    std::thread::spawn(move || child.wait());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_question_is_one_argument_and_never_an_option() {
        let argv = command(vec!["foot".into()], "--help; rm x");
        assert_eq!(argv, ["foot", "ai", "-i", "--", "--help; rm x"]);
    }
}
