//! The store's departments: which programs belong where, and their colours.

use crate::{catalog::App, color::Rgb, words::tr};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Shelf {
    Create,
    Work,
    Media,
    Play,
    Internet,
    Develop,
    Learn,
    Tools,
    Applets,
}

/// A narrower choice within a department, and AppStream's names for it.
pub type Part = (&'static str, &'static [&'static str]);

impl Shelf {
    pub const ALL: [Shelf; 9] = [
        Shelf::Create, Shelf::Work, Shelf::Media, Shelf::Play, Shelf::Internet,
        Shelf::Develop, Shelf::Learn, Shelf::Tools, Shelf::Applets,
    ];

    pub fn word(self) -> &'static str {
        match self {
            Shelf::Create => "create",
            Shelf::Work => "work",
            Shelf::Media => "media",
            Shelf::Play => "play",
            Shelf::Internet => "internet",
            Shelf::Develop => "develop",
            Shelf::Learn => "learn",
            Shelf::Tools => "tools",
            Shelf::Applets => "applets",
        }
    }

    pub fn title(self) -> &'static str {
        match self {
            Shelf::Create => tr("Skapa", "Create"),
            Shelf::Work => tr("Arbeta", "Work"),
            Shelf::Media => tr("Lyssna och titta", "Listen and watch"),
            Shelf::Play => tr("Spela", "Play"),
            Shelf::Internet => tr("Internet", "Internet"),
            Shelf::Develop => tr("Utveckla", "Develop"),
            Shelf::Learn => tr("Lära", "Learn"),
            Shelf::Tools => tr("Verktyg", "Tools"),
            Shelf::Applets => tr("Appletar", "Applets"),
        }
    }

    pub fn about(self) -> &'static str {
        match self {
            Shelf::Create => tr("Bild, foto, video, musik och 3D", "Pictures, photos, video, music and 3D"),
            Shelf::Work => tr("Dokument, kalkyl och ekonomi", "Documents, spreadsheets, finance"),
            Shelf::Media => tr("Musik, film, tv och poddar", "Music, films, TV and podcasts"),
            Shelf::Play => tr("Spel av alla slag", "Games of every kind"),
            Shelf::Internet => tr("Webb, chatt, e-post och filer", "Web, chat, email and files"),
            Shelf::Develop => tr("Kod, databaser och felsökning", "Code, databases and debugging"),
            Shelf::Learn => tr("Språk, matte och vetenskap", "Languages, maths and science"),
            Shelf::Tools => tr("Filer, säkerhet och systemet", "Files, security and the system"),
            Shelf::Applets => tr("Småprogram för panelen", "Small programs for the panel"),
        }
    }

    /// White text can be read on each of them (tested).
    pub fn colour(self) -> Rgb {
        match self {
            Shelf::Create => [0xc2, 0x3e, 0x10],
            Shelf::Work => [0x1f, 0x5a, 0xc8],
            Shelf::Media => [0xa8, 0x1e, 0x78],
            Shelf::Play => [0xb8, 0x1f, 0x3a],
            Shelf::Internet => [0x07, 0x6d, 0x99],
            Shelf::Develop => [0x12, 0x73, 0x5c],
            Shelf::Learn => [0x70, 0x3c, 0xc9],
            Shelf::Tools => [0x50, 0x5f, 0x72],
            Shelf::Applets => [0x4a, 0x48, 0xc4],
        }
    }

    pub fn icon(self) -> &'static [u8] {
        match self {
            Shelf::Create => include_bytes!("../data/icons/create.svg"),
            Shelf::Work => include_bytes!("../data/icons/work.svg"),
            Shelf::Media => include_bytes!("../data/icons/media.svg"),
            Shelf::Play => include_bytes!("../data/icons/play.svg"),
            Shelf::Internet => include_bytes!("../data/icons/internet.svg"),
            Shelf::Develop => include_bytes!("../data/icons/develop.svg"),
            Shelf::Learn => include_bytes!("../data/icons/learn.svg"),
            Shelf::Tools => include_bytes!("../data/icons/tools.svg"),
            Shelf::Applets => include_bytes!("../data/icons/applets.svg"),
        }
    }

    fn categories(self) -> &'static [&'static str] {
        match self {
            Shelf::Create => &["Graphics", "Photography", "AudioVideoEditing", "3DGraphics", "Midi", "Sequencer"],
            Shelf::Work => &["Office", "Finance", "ProjectManagement"],
            Shelf::Media => &["AudioVideo", "Audio", "Video", "Music", "Player", "TV"],
            Shelf::Play => &["Game"],
            Shelf::Internet => &["Network"],
            Shelf::Develop => &["Development"],
            Shelf::Learn => &["Education", "Science"],
            Shelf::Tools => &["Utility", "System", "Settings", "Security"],
            Shelf::Applets => &[],
        }
    }

    pub fn holds(self, a: &App) -> bool {
        match self {
            Shelf::Applets => a.applet,
            // An applet is of no use anywhere but in the panel.
            _ => !a.applet && has(a, self.categories()),
        }
    }

    pub fn parts(self) -> &'static [Part] {
        // One table for each language, as the names are fixed.
        macro_rules! parts {
            ($(($sv:literal, $en:literal, [$($c:literal),*])),* $(,)?) => {
                if crate::words::sv() { &[$(($sv, &[$($c),*])),*] } else { &[$(($en, &[$($c),*])),*] }
            };
        }
        match self {
            Shelf::Create => parts![
                ("Rita och måla", "Draw and paint", ["2DGraphics", "RasterGraphics", "VectorGraphics"]),
                ("Foto", "Photos", ["Photography"]),
                ("Video", "Video", ["AudioVideoEditing"]),
                ("3D", "3D", ["3DGraphics"]),
                ("Musik", "Music", ["Midi", "Sequencer", "Mixer", "Music"]),
            ],
            Shelf::Work => parts![
                ("Skriva", "Write", ["WordProcessor", "TextEditor", "Publishing"]),
                ("Kalkyl", "Spreadsheets", ["Spreadsheet", "Chart"]),
                ("Kalender och projekt", "Calendars and projects", ["Calendar", "ProjectManagement"]),
                ("Ekonomi", "Finance", ["Finance"]),
                ("Läsa", "Read", ["Viewer"]),
            ],
            Shelf::Media => parts![
                ("Musik", "Music", ["Music"]),
                ("Film och video", "Films and video", ["Video"]),
                ("Tv", "TV", ["TV"]),
                ("Spelare", "Players", ["Player"]),
            ],
            Shelf::Play => parts![
                ("Action", "Action", ["ActionGame", "Shooter"]),
                ("Äventyr", "Adventure", ["AdventureGame", "RolePlaying"]),
                ("Strategi", "Strategy", ["StrategyGame"]),
                ("Pussel", "Puzzles", ["LogicGame", "BlocksGame"]),
                ("Arkad", "Arcade", ["ArcadeGame"]),
                ("Kort och bräde", "Cards and boards", ["BoardGame", "CardGame"]),
                ("Sport och simulering", "Sports and simulation", ["SportsGame", "Simulation"]),
                ("Barn", "Children", ["KidsGame"]),
                ("Emulatorer", "Emulators", ["Emulator"]),
            ],
            Shelf::Internet => parts![
                ("Webbläsare", "Browsers", ["WebBrowser"]),
                ("Chatt", "Chat", ["InstantMessaging", "Chat", "VideoConference"]),
                ("E-post", "Email", ["Email"]),
                ("Filer", "Files", ["FileTransfer", "P2P"]),
                ("Nyheter", "News", ["Feed", "News"]),
                ("Fjärrstyrning", "Remote control", ["RemoteAccess"]),
            ],
            Shelf::Develop => parts![
                ("Utvecklingsmiljöer", "IDEs", ["IDE"]),
                ("Textredigerare", "Text editors", ["TextEditor"]),
                ("Webben", "The web", ["WebDevelopment"]),
                ("Databaser", "Databases", ["Database"]),
                ("Versioner", "Versions", ["RevisionControl"]),
                ("Felsökning", "Debugging", ["Debugger", "Profiling"]),
            ],
            Shelf::Learn => parts![
                ("Språk", "Languages", ["Languages"]),
                ("Matematik", "Mathematics", ["Math", "NumericalAnalysis"]),
                ("Astronomi", "Astronomy", ["Astronomy"]),
                ("Geografi", "Geography", ["Geography", "Maps"]),
                ("Teknik", "Engineering", ["Engineering", "Electronics", "Robotics"]),
                ("Vetenskap", "Science", ["Science"]),
            ],
            Shelf::Tools => parts![
                ("Filer", "Files", ["FileTools", "FileManager", "Archiving", "Compression"]),
                ("Säkerhet", "Security", ["Security"]),
                ("Text", "Text", ["TextTools", "TextEditor"]),
                ("Räkna", "Calculate", ["Calculator"]),
                ("Tid", "Time", ["Clock", "Calendar"]),
                ("Systemet", "The system", ["System", "Monitor", "Settings"]),
            ],
            Shelf::Applets => &[],
        }
    }
}

pub fn has(a: &App, categories: &[&str]) -> bool {
    a.categories.iter().any(|c| categories.contains(&c.as_str()))
}

#[cfg(test)]
#[allow(clippy::field_reassign_with_default)]
mod tests {
    use super::*;
    use crate::color::contrast;

    #[test]
    fn white_text_on_every_shelf() {
        for s in Shelf::ALL {
            assert!(contrast(s.colour(), [255; 3]) >= 4.5, "{s:?} {}", contrast(s.colour(), [255; 3]));
        }
    }

    #[test]
    fn where_things_stand() {
        let mut game = App::default();
        game.categories = vec!["Game".into(), "LogicGame".into()];
        assert!(Shelf::Play.holds(&game) && !Shelf::Work.holds(&game));
        assert!(has(&game, Shelf::Play.parts()[3].1));
        let mut applet = App::default();
        applet.applet = true;
        applet.categories = vec!["Utility".into()];
        assert!(Shelf::Applets.holds(&applet) && !Shelf::Tools.holds(&applet));
        assert!(!Shelf::Applets.holds(&game));
    }
}
