//! ai-launcher: programs, open windows, settings, files, sums and the AI
//! agent in one search. It takes the place of cosmic-launcher, whose name it
//! is also installed under, so that Super, Alt+Tab and the panel's button
//! start it (docs/agent.md).
//!
//!     ai-launcher [alt-tab|shift-alt-tab|input TEXT|close]

#[path = "../../cosmic-applet-ai/src/acp.rs"]
#[allow(dead_code)]
mod acp;
mod app;
mod apps;
mod calc;
mod chat;
#[path = "../../cosmic-applet-ai/src/config.rs"]
#[allow(dead_code)]
mod config;
mod files;
mod rank;
mod search;
mod start;
mod usage;
mod view;
mod windows;
mod words;

fn main() -> cosmic::iced::Result {
    let words: Vec<String> = std::env::args().skip(1).collect();
    let Some(order) = app::Order::read(&words) else {
        eprintln!("usage: ai-launcher [alt-tab|shift-alt-tab|input TEXT|close]");
        std::process::exit(2);
    };
    // It stays in the background: the session starts it, the keys wake it.
    let settings = cosmic::app::Settings::default().client_decorations(true).no_main_window(true).exit_on_close(false);
    cosmic::app::run_single_instance::<app::Launcher>(settings, app::Flags(order))
}
