//! ai-monitor: the system panel. The health check's findings, programs,
//! services, and what the processor, memory, graphics cards, disks and
//! network are doing, with a button that asks the AI agent about each
//! problem. It takes the place of cosmic-monitor (docs/agent.md).
//!
//!     ai-monitor [overview|health|programs|services|cpu|memory|gpu|disk|network|heat]

mod app;
mod gpu_mode;
mod graph;
mod health;
mod pages;
mod procs;
mod sample;
mod services;
mod words;

/// The window's size when it opens.
const SIZE: (f32, f32) = (1040.0, 760.0);

fn main() -> cosmic::iced::Result {
    let page = match std::env::args().nth(1) {
        None => app::Page::Overview,
        Some(a) => match app::Page::ALL.into_iter().find(|p| p.word() == a) {
            Some(p) => p,
            None => {
                let words: Vec<&str> = app::Page::ALL.iter().map(|p| p.word()).collect();
                eprintln!("usage: ai-monitor [{}]", words.join("|"));
                std::process::exit(2);
            }
        },
    };
    let settings = cosmic::app::Settings::default()
        .size(cosmic::iced::Size::new(SIZE.0, SIZE.1))
        .size_limits(cosmic::iced::Limits::NONE.min_width(420.0).min_height(360.0));
    cosmic::app::run::<app::Monitor>(settings, page)
}
