//! ai-log: what the AI agent has done on this computer. Every change with its
//! diff and an undo button, the calls to its tools, and which tools it may use
//! without asking (docs/agent.md).
//!
//!     ai-log [changes|calls|approvals]

mod admin;
mod app;
mod ask;
mod calls;
mod changes;
mod pages;
mod tools;
mod words;

/// The window's size when it opens.
const SIZE: (f32, f32) = (1040.0, 760.0);

fn main() -> cosmic::iced::Result {
    let word = std::env::args().nth(1);
    let page = match word.as_deref() {
        None => app::Page::Changes,
        Some(w) => match app::Page::ALL.into_iter().find(|p| p.word() == w) {
            Some(p) => p,
            None => {
                eprintln!("usage: ai-log [{}]", app::Page::ALL.map(app::Page::word).join("|"));
                std::process::exit(2);
            }
        },
    };
    let settings = cosmic::app::Settings::default()
        .size(cosmic::iced::Size::new(SIZE.0, SIZE.1))
        .size_limits(cosmic::iced::Limits::NONE.min_width(400.0).min_height(320.0));
    cosmic::app::run::<app::Log>(settings, page)
}
