//! ai-installer: installs AI-native LFS from the live USB onto the
//! computer's disk. The pages ask for the disk, the user and a confirmation;
//! the work is done by `ai-install run` as root (see backend.rs and
//! docs/installation.md).

mod app;
mod backend;
mod checks;

fn main() -> cosmic::iced::Result {
    let settings = cosmic::app::Settings::default()
        .size(cosmic::iced::Size::new(720.0, 640.0))
        .size_limits(cosmic::iced::Limits::NONE.min_width(560.0).min_height(520.0));
    cosmic::app::run::<app::Installer>(settings, ())
}
