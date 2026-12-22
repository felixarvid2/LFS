//! ai-store: the app store. Programs and COSMIC panel applets from Flathub
//! and other Flatpak sources, with a button that asks the AI agent. It takes
//! the place of cosmic-store (docs/flatpak.md).
//!
//!     ai-store [explore|installed|updates|DEPARTMENT|ID|appstream:ID|mime:TYPE|FILE]

mod access;
mod app;
mod ask;
mod catalog;
mod color;
mod flathub;
mod flatpak;
mod pages;
mod pictures;
mod shelves;
mod style;
mod words;

/// The window's size when it opens.
const SIZE: (f32, f32) = (1200.0, 820.0);

fn main() {
    let word = std::env::args().nth(1);
    // A relative path means nothing to a store that is already open.
    let word = word.map(|w| match std::fs::canonicalize(&w) {
        Ok(p) if p.is_file() => p.to_string_lossy().into_owned(),
        _ => w,
    });
    if let Some(w) = &word
        && app::target(w).is_none()
    {
        eprintln!("usage: ai-store [explore|installed|updates|DEPARTMENT|ID|appstream:ID|mime:TYPE|FILE]");
        std::process::exit(2);
    }
    let settings = cosmic::app::Settings::default()
        .size(cosmic::iced::Size::new(SIZE.0, SIZE.1))
        .size_limits(cosmic::iced::Limits::NONE.min_width(420.0).min_height(360.0))
        // The program closes itself, as it may have to ask first.
        .exit_on_close(false);
    let ended = cosmic::app::run_single_instance::<app::Store>(settings, app::Flags(word));
    if let Err(e) = &ended {
        eprintln!("ai-store: {e}");
    }
    // Threads may still be fetching something. An ordinary exit takes OpenSSL
    // apart under them, and the program would crash after its window is gone.
    // SAFETY: only ends the process; nothing is left to be written.
    unsafe { libc::_exit(i32::from(ended.is_err())) }
}
