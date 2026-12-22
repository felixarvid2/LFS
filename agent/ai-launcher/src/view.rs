//! How the launcher looks: a field, the list under it and a line about the keys.

use std::sync::LazyLock;

use cosmic::{
    Element,
    iced::{
        Alignment, Background, Border, Color, Degrees, Gradient, Length, Shadow, Vector,
        core::text::{Ellipsize, EllipsizeHeightLimit, Wrapping},
        gradient,
        widget::{column, row},
    },
    theme,
    widget::{self, autosize, button, container, icon, markdown, mouse_area, scrollable, space, text, text_input},
};

use crate::{
    app::{Launcher, Message, Mode},
    chat::{Chat, Choice, Entry, Status},
    search::{Do, Icon, Item, Section},
    words::tr,
};

type El<'a> = Element<'a, Message>;

pub const WIDTH: f32 = 720.0;
/// The list is never higher than this.
pub const LIST: f32 = 456.0;
const EDGE: f32 = 10.0;
const ROW: f32 = 52.0;
const HEADING: f32 = 30.0;
const TILE: f32 = 104.0;
const ROUND: f32 = 18.0;

static AUTOSIZE: LazyLock<widget::Id> = LazyLock::new(|| widget::Id::new("autosize"));
static ITEMS: LazyLock<widget::Id> = LazyLock::new(|| widget::Id::new("items"));

pub fn list_id() -> widget::Id {
    ITEMS.clone()
}

// --- colours ----------------------------------------------------------------------

fn ink(t: &cosmic::Theme) -> Color {
    t.cosmic().on_bg_color().into()
}

fn shade(t: &cosmic::Theme, alpha: f32) -> Color {
    Color { a: alpha, ..ink(t) }
}

fn accent(t: &cosmic::Theme, alpha: f32) -> Color {
    Color { a: alpha, ..Color::from(t.cosmic().accent_color()) }
}

fn colored(color: fn(&cosmic::Theme) -> Color) -> theme::Text {
    theme::Text::Custom(match color {
        // Text takes a function without anything of its own, so one for each colour.
        c if std::ptr::fn_addr_eq(c, soft_ink as fn(&cosmic::Theme) -> Color) => |t| style(soft_ink(t)),
        _ => |t| style(ink(t)),
    })
}

fn style(color: Color) -> cosmic::iced::widget::text::Style {
    cosmic::iced::widget::text::Style { color: Some(color), ..Default::default() }
}

fn soft_ink(t: &cosmic::Theme) -> Color {
    shade(t, 0.66)
}

fn filled(color: fn(&cosmic::Theme) -> Color, radius: f32) -> theme::Container<'static> {
    theme::Container::custom(move |t| container::Style {
        background: Some(Background::Color(color(t))),
        border: Border { radius: radius.into(), ..Default::default() },
        ..Default::default()
    })
}

fn agent_colours() -> Background {
    Background::Gradient(Gradient::Linear(
        gradient::Linear::new(Degrees(135.0))
            .add_stop(0.0, Color::from_rgb8(0x7b, 0x5c, 0xff))
            .add_stop(1.0, Color::from_rgb8(0x17, 0xa2, 0xc4)),
    ))
}

// --- small parts ------------------------------------------------------------------

fn one_line<'a>(t: widget::Text<'a, cosmic::Theme>) -> widget::Text<'a, cosmic::Theme> {
    t.wrapping(Wrapping::None).ellipsize(Ellipsize::End(EllipsizeHeightLimit::Lines(1)))
}

fn soft<'a>(s: impl Into<std::borrow::Cow<'a, str>> + 'a) -> widget::Text<'a, cosmic::Theme> {
    text::caption(s).class(colored(soft_ink))
}

fn symbol<'a>(name: &'static str, size: u16, color: fn(&cosmic::Theme) -> Color) -> El<'a> {
    icon::from_name(name)
        .symbolic(true)
        .size(size)
        .icon()
        .class(theme::Svg::Custom(std::rc::Rc::new(move |t| widget::svg::Style { color: Some(color(t)) })))
        .into()
}

fn agent_mark<'a>(size: f32) -> El<'a> {
    static STAR: LazyLock<icon::Handle> = LazyLock::new(|| icon::from_svg_bytes(include_bytes!("../data/agent.svg")));
    container(icon(STAR.clone()).size((size * 0.62) as u16))
        .center(size)
        .class(theme::Container::custom(move |_| container::Style {
            background: Some(agent_colours()),
            border: Border { radius: (size * 0.3).into(), ..Default::default() },
            ..Default::default()
        }))
        .into()
}

fn picture<'a>(l: &Launcher, i: &Icon, size: f32) -> El<'a> {
    match i {
        Icon::Agent => agent_mark(size),
        Icon::Tile(name) => container(symbol(name, (size * 0.56) as u16, |t| accent(t, 1.0)))
            .center(size)
            .class(filled(|t| accent(t, 0.16), size * 0.3))
            .into(),
        Icon::Full(name) => match l.icons.get(name) {
            Some(handle) => container(icon(handle.clone()).size(size as u16)).center(size).into(),
            None => space::horizontal().width(size).into(),
        },
    }
}

/// A key, as it looks on a keyboard.
fn key<'a>(name: &'a str) -> El<'a> {
    container(text::caption(name).class(colored(soft_ink)).wrapping(Wrapping::None))
        .padding([1, 7])
        .class(theme::Container::custom(|t| container::Style {
            background: Some(Background::Color(shade(t, 0.08))),
            border: Border { radius: 6.0.into(), width: 1.0, color: shade(t, 0.12) },
            ..Default::default()
        }))
        .into()
}

fn hint<'a>(name: &'a str, what: &'a str) -> El<'a> {
    row![key(name), soft(what).wrapping(Wrapping::None)].spacing(6).align_y(Alignment::Center).into()
}

fn line<'a>() -> El<'a> {
    container(space::horizontal()).width(Length::Fill).height(1).class(filled(|t| shade(t, 0.09), 0.0)).into()
}

/// Something in the list that can be chosen and pressed.
fn choice<'a>(content: El<'a>, chosen: bool, radius: f32, press: Message) -> button::Button<'a, Message> {
    let look = move |t: &cosmic::Theme, back: Option<Color>| button::Style {
        background: if chosen { Some(Background::Color(accent(t, 0.22))) } else { back.map(Background::Color) },
        text_color: Some(ink(t)),
        icon_color: Some(ink(t)),
        border_radius: radius.into(),
        ..button::Style::new()
    };
    button::custom(content)
        .padding(0)
        .class(theme::Button::Custom {
            active: Box::new(move |_, t| look(t, None)),
            disabled: Box::new(move |t| look(t, None)),
            hovered: Box::new(move |_, t| look(t, Some(shade(t, 0.06)))),
            pressed: Box::new(move |_, t| look(t, Some(shade(t, 0.1)))),
        })
        .on_press(press)
}

// --- the list ---------------------------------------------------------------------

/// Where something in the list begins and ends, to scroll to it. The heights
/// are those that `list` draws.
pub fn place(items: &[Item], chosen: usize) -> (f32, f32) {
    let tiles = items.iter().take_while(|i| i.section == Section::Often).count();
    let mut y = EDGE;
    let mut section = None;
    for (i, item) in items.iter().enumerate() {
        let mut top = y;
        if section != Some(item.section) {
            section = Some(item.section);
            y += if item.section == Section::More { 0.0 } else { HEADING };
        }
        let tile = i < tiles;
        let height = if tile { TILE } else { ROW };
        if i == chosen {
            // To the very ends when it is the first or the last.
            if i < tiles.max(1) {
                top = 0.0;
            }
            let end = if i + 1 == items.len() { EDGE } else { 0.0 };
            return (top, y + height + end);
        }
        if !tile || i + 1 == tiles {
            y += height;
        }
    }
    (0.0, 0.0)
}

fn heading<'a>(title: &'a str) -> El<'a> {
    container(text::caption_heading(title).class(colored(soft_ink)))
        .padding([0, 12])
        .height(HEADING)
        .align_y(cosmic::iced::alignment::Vertical::Center)
        .into()
}

fn tile<'a>(l: &'a Launcher, i: usize, item: &'a Item) -> El<'a> {
    let inside = column![picture(l, &item.icon, 48.0), one_line(text::caption(item.title.as_str())).center()]
        .spacing(8)
        .align_x(Alignment::Center)
        .width(Length::Fill);
    let inside = container(inside).padding([10, 4]).center_y(TILE);
    let pressed = choice(inside.into(), l.chosen == i, 14.0, Message::Press(i)).width(Length::Fixed(98.0)).height(TILE);
    mouse_area(pressed).on_right_release(Message::More(Some(i))).into()
}

fn entry<'a>(l: &'a Launcher, i: usize, item: &'a Item) -> El<'a> {
    let chosen = l.chosen == i;
    let title = one_line(match item.section {
        Section::Sum => text::title4(item.title.as_str()),
        _ => text::body(item.title.as_str()),
    });
    let mut words = column![title];
    if !item.about.is_empty() {
        words = words.push(one_line(soft(item.about.as_str())));
    }
    let mut inside = row![picture(l, &item.icon, 32.0), container(words).width(Length::Fill)]
        .spacing(12)
        .align_y(Alignment::Center);
    if chosen {
        inside = inside.push(key("↵"));
    } else if i < 9 && matches!(l.mode, Mode::Search) && !l.input.is_empty() {
        inside = inside.push(soft(format!("Ctrl {}", i + 1)));
    }
    let inside = container(inside).padding([0, 12]).center_y(ROW);
    let pressed = choice(inside.into(), chosen, 12.0, Message::Press(i)).width(Length::Fill).height(ROW);
    mouse_area(pressed).on_right_release(Message::More(Some(i))).into()
}

fn list(l: &Launcher) -> El<'_> {
    let tiles = l.items.iter().take_while(|i| i.section == Section::Often).count();
    let mut all = widget::column::with_capacity(l.items.len() + 8);
    let mut section = None;
    for (i, item) in l.items.iter().enumerate() {
        if section != Some(item.section) {
            section = Some(item.section);
            if item.section != Section::More {
                all = all.push(heading(item.section.title()));
            }
        }
        if i < tiles {
            if i == 0 {
                let line = l.items[..tiles].iter().enumerate().map(|(i, item)| tile(l, i, item));
                all = all.push(widget::row::with_children(line.collect::<Vec<_>>()));
            }
        } else {
            all = all.push(entry(l, i, item));
        }
    }
    container(scrollable(all.padding(EDGE)).id(list_id()).on_scroll(|v| Message::Scrolled(v.absolute_offset().y)))
        .max_height(LIST)
        .into()
}

// --- the field --------------------------------------------------------------------

fn field<'a>(l: &'a Launcher, about: &'a str) -> El<'a> {
    fn look(t: &cosmic::Theme) -> text_input::Appearance {
        text_input::Appearance {
            background: Background::Color(Color::TRANSPARENT),
            border_radius: 0.0.into(),
            border_offset: None,
            border_width: 0.0,
            border_color: Color::TRANSPARENT,
            label_color: ink(t),
            placeholder_color: shade(t, 0.5),
            selected_text_color: t.cosmic().on_accent_color().into(),
            icon_color: Some(ink(t)),
            text_color: Some(ink(t)),
            selected_fill: accent(t, 1.0),
        }
    }
    text_input::text_input(about, l.input.as_str())
        .id(l.input_id.clone())
        .on_input(Message::Input)
        .on_paste(Message::Input)
        .on_submit(|_| Message::Submit)
        .always_active()
        .size(20)
        .padding([8, 4])
        .width(Length::Fill)
        .style(theme::TextInput::Custom {
            active: Box::new(look),
            error: Box::new(look),
            hovered: Box::new(look),
            focused: Box::new(look),
            disabled: Box::new(look),
        })
        .into()
}

fn small_button<'a>(name: &'static str, about: &'a str, press: Message) -> El<'a> {
    button::icon(icon::from_name(name).symbolic(true).size(16)).tooltip(about).on_press(press).into()
}

fn head(l: &Launcher) -> El<'_> {
    let inside = match (&l.mode, &l.chat) {
        (Mode::More(item), _) => row![
            small_button("go-previous-symbolic", tr("Tillbaka", "Back"), Message::More(None)),
            picture(l, &item.icon, 32.0),
            column![one_line(text::heading(item.title.as_str())), one_line(soft(item.about.as_str()))].width(Length::Fill),
        ],
        (Mode::Chat, Some(chat)) => {
            let about = if chat.may_ask() { tr("Fråga vidare", "Ask more") } else { tr("Agenten arbetar", "The agent is working") };
            let mut line = row![
                small_button("go-previous-symbolic", tr("Till sökningen", "To the search"), Message::LeaveChat),
                agent_mark(32.0),
                field(l, about),
            ];
            if chat.status == Status::Working {
                line = line.push(button::standard(tr("Stoppa", "Stop")).on_press(Message::Stop));
            }
            line.push(small_button("document-new-symbolic", tr("Avsluta samtalet", "End the conversation"), Message::NewChat))
        }
        _ => row![
            container(symbol("system-search-symbolic", 20, |t| accent(t, 1.0))).center(32),
            field(l, tr("Sök, räkna eller fråga agenten", "Search, calculate or ask the agent")),
        ],
    };
    container(inside.spacing(10).align_y(Alignment::Center)).padding([0, 18]).center_y(64).into()
}

// --- the conversation -------------------------------------------------------------

/// The agent's answers as they are drawn by default, but with code that can be copied.
struct Page;

impl<'a> markdown::Viewer<'a, Message, cosmic::Theme, cosmic::Renderer> for Page {
    fn on_link_click(url: markdown::Uri) -> Message {
        Message::Link(url.to_string())
    }

    fn code_block(&self, _: markdown::Settings, _: Option<&'a str>, code: &'a str, _: &'a [markdown::Text]) -> El<'a> {
        let code = code.trim_end();
        use cosmic::iced::widget::scrollable::{Direction, Scrollbar};
        let shown = scrollable(text::monotext(code).size(13).wrapping(Wrapping::None))
            .direction(Direction::Horizontal(Scrollbar::hidden()));
        container(
            row![
                container(shown).width(Length::Fill),
                small_button("edit-copy-symbolic", tr("Kopiera", "Copy"), Message::CopyText(code.to_string())),
            ]
            .spacing(8)
            .align_y(Alignment::Center),
        )
        .padding([6, 8, 6, 14])
        .width(Length::Fill)
        .class(filled(|t| shade(t, 0.07), 10.0))
        .into()
    }
}

fn said<'a>(entry: &'a Entry) -> El<'a> {
    match entry {
        Entry::You(question) => row![
            space::horizontal().width(Length::FillPortion(1)),
            container(
                container(text::body(question.as_str()).wrapping(Wrapping::WordOrGlyph))
                    .padding([8, 14])
                    .class(filled(|t| accent(t, 0.2), 14.0))
            )
            .width(Length::FillPortion(5))
            .align_x(cosmic::iced::alignment::Horizontal::Right),
        ]
        .into(),
        Entry::Agent(answer) => {
            let t = theme::active();
            let c = t.cosmic();
            let look = markdown::Style {
                font: cosmic::font::default(),
                inline_code_highlight: markdown::Highlight {
                    background: Background::Color(shade(&t, 0.1)),
                    border: Border { radius: 4.0.into(), ..Default::default() },
                },
                inline_code_padding: [0, 3].into(),
                inline_code_color: ink(&t),
                inline_code_font: cosmic::font::mono(),
                code_block_font: cosmic::font::mono(),
                link_color: c.accent_text_color().into(),
            };
            let sizes = markdown::Settings {
                h1_size: 20.into(),
                h2_size: 18.into(),
                h3_size: 16.into(),
                h4_size: 14.into(),
                h5_size: 14.into(),
                h6_size: 14.into(),
                code_size: 13.into(),
                spacing: 10.into(),
                ..markdown::Settings::with_text_size(14, look)
            };
            markdown::view_with(answer.items(), sizes, &Page)
        }
        Entry::Tool { title, failed } => {
            let name = if *failed { "dialog-error-symbolic" } else { "system-run-symbolic" };
            let title = if *failed { format!("{title} – {}", tr("misslyckades", "failed")) } else { title.clone() };
            row![symbol(name, 14, soft_ink), one_line(soft(title))].spacing(8).align_y(Alignment::Center).into()
        }
        Entry::Note(note) => soft(note.as_str()).wrapping(Wrapping::WordOrGlyph).into(),
        Entry::Problem(problem) => row![
            symbol("dialog-warning-symbolic", 16, |t| t.cosmic().warning_color().into()),
            text::body(problem.as_str()).wrapping(Wrapping::WordOrGlyph).width(Length::Fill),
        ]
        .spacing(8)
        .into(),
    }
}

fn approval(chat: &Chat) -> Option<El<'_>> {
    let p = chat.permission.as_ref()?;
    let mut buttons = row![
        button::suggested(tr("Tillåt en gång", "Allow once")).on_press(Message::Answer(Choice::Once)),
        key("Ctrl Y"),
    ]
    .spacing(8)
    .align_y(Alignment::Center);
    if p.allow_always.is_some() {
        buttons = buttons.push(button::standard(tr("Tillåt alltid", "Always allow")).on_press(Message::Answer(Choice::Always)));
    }
    buttons = buttons
        .push(space::horizontal().width(Length::Fill))
        .push(key("Ctrl D"))
        .push(button::destructive(tr("Neka", "Deny")).on_press(Message::Answer(Choice::Deny)));
    let mut card = column![soft(tr("Agenten vill köra", "The agent wants to run")), text::heading(p.title.as_str())].spacing(4);
    if !p.arguments.is_empty() {
        card = card.push(text::monotext(p.arguments.as_str()).size(12).wrapping(Wrapping::WordOrGlyph));
    }
    let card = card.push(space::vertical().height(6)).push(buttons);
    let card = container(card).padding(14).width(Length::Fill).class(theme::Container::custom(|t| container::Style {
        background: Some(Background::Color(shade(t, 0.06))),
        border: Border { radius: 14.0.into(), width: 1.0, color: accent(t, 0.7) },
        ..Default::default()
    }));
    Some(container(card).padding([0, 18, 14, 18]).into())
}

fn conversation(chat: &Chat) -> El<'_> {
    let mut all: Vec<El<'_>> = chat.entries.iter().map(said).collect();
    if chat.permission.is_none() {
        match chat.status {
            Status::Connecting => all.push(soft(tr("Ansluter till agenten…", "Connecting to the agent…")).into()),
            Status::Working if !matches!(chat.entries.last(), Some(Entry::Agent(_))) => {
                all.push(soft(tr("Tänker…", "Thinking…")).into());
            }
            _ => {}
        }
    }
    let all = widget::column::with_children(all).spacing(12).padding([14, 24, 14, 18]).width(Length::Fill);
    let mut whole = column![container(scrollable(all).anchor_bottom()).max_height(LIST - 60.0)];
    if let Some(card) = approval(chat) {
        whole = whole.push(card);
    }
    whole.into()
}

// --- Alt+Tab ----------------------------------------------------------------------

fn switcher(l: &Launcher) -> El<'_> {
    const SIDE: usize = 6;
    let mut all = column![].spacing(4).align_x(Alignment::Center);
    for (r, part) in l.items.chunks(SIDE).enumerate() {
        let part = part.iter().enumerate().map(|(c, item)| {
            let i = r * SIDE + c;
            let inside = column![picture(l, &item.icon, 64.0), one_line(text::caption(item.about.as_str())).center()]
                .spacing(8)
                .align_x(Alignment::Center)
                .width(Length::Fill);
            choice(container(inside).padding([12, 6]).into(), l.chosen == i, 16.0, Message::Press(i))
                .width(Length::Fixed(112.0))
                .into()
        });
        all = all.push(widget::row::with_children(part.collect::<Vec<El<'_>>>()).spacing(4));
    }
    let title = l.items.get(l.chosen).map_or(tr("Inga öppna fönster", "No open windows"), |i| i.title.as_str());
    let title = container(one_line(text::heading(title)).center()).padding([4, 16]).center_x(Length::Fill);
    container(column![scrollable(all).height(Length::Shrink), title].spacing(8).align_x(Alignment::Center))
        .padding(14)
        .center_x(Length::Fixed((l.items.len().clamp(3, SIDE) * 116 + 24) as f32))
        .into()
}

// --- all of it --------------------------------------------------------------------

fn foot(l: &Launcher) -> Option<El<'_>> {
    let mut hints = row![].spacing(18).align_y(Alignment::Center);
    match (&l.mode, &l.chat) {
        (Mode::Search, _) => {
            let item = l.items.get(l.chosen)?;
            hints = hints.push(hint("↵", match item.act {
                Do::Ask(_) => tr("Fråga", "Ask"),
                Do::Window(_) => tr("Växla till", "Switch to"),
                Do::Copy(_) => tr("Kopiera", "Copy"),
                Do::Chat => tr("Fortsätt", "Go on"),
                Do::Power(_) | Do::InTerminal(_) => tr("Kör", "Run"),
                _ => tr("Öppna", "Open"),
            }));
            if !matches!(item.act, Do::Copy(_) | Do::Chat | Do::Power(_) | Do::InTerminal(_)) {
                hints = hints.push(hint("Tab", tr("Mer", "More")));
            }
            let esc = if l.input.is_empty() { tr("Stäng", "Close") } else { tr("Rensa", "Clear") };
            hints = hints.push(hint("Esc", esc));
        }
        (Mode::More(_), _) => {
            hints = hints.push(hint("↵", tr("Välj", "Choose"))).push(hint("Esc", tr("Tillbaka", "Back")));
        }
        (Mode::Chat, Some(chat)) => {
            if chat.may_ask() {
                hints = hints.push(hint("↵", tr("Skicka", "Send")));
            }
            hints = hints.push(hint("Esc", tr("Stäng, samtalet finns kvar", "Close, the conversation stays")));
        }
        _ => return None,
    }
    Some(container(hints).padding([0, 18]).center_y(38).into())
}

pub fn launcher(l: &Launcher) -> El<'_> {
    let mut all = column![];
    if matches!(l.mode, Mode::Switch) {
        all = all.push(switcher(l));
    } else {
        all = all.push(head(l)).width(WIDTH);
        match (&l.mode, &l.chat) {
            (Mode::Chat, Some(chat)) => all = all.push(line()).push(conversation(chat)),
            _ if !l.items.is_empty() => all = all.push(line()).push(list(l)),
            _ => {}
        }
        if let Some(foot) = foot(l) {
            all = all.push(line()).push(foot);
        }
    }
    let panel = container(all).class(theme::Container::custom(|t| container::Style {
        text_color: Some(ink(t)),
        icon_color: Some(ink(t)),
        background: Some(Background::Color(t.cosmic().background(t.transparent).base.into())),
        border: Border { radius: ROUND.into(), width: 1.0, color: shade(t, 0.14) },
        shadow: Shadow { color: Color::TRANSPARENT, offset: Vector::ZERO, blur_radius: 0.0 },
        snap: true,
    }));
    autosize::autosize(panel, AUTOSIZE.clone()).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(section: Section) -> Item {
        Item { act: Do::Chat, title: String::new(), about: String::new(), icon: Icon::Agent, section, score: 0 }
    }

    #[test]
    fn places() {
        let items = [Section::Often, Section::Often, Section::Windows, Section::Windows, Section::Files].map(item);
        assert_eq!(place(&items, 1), (0.0, EDGE + HEADING + TILE));
        let windows = EDGE + HEADING + TILE;
        assert_eq!(place(&items, 2), (windows, windows + HEADING + ROW));
        assert_eq!(place(&items, 3), (windows + HEADING + ROW, windows + HEADING + 2.0 * ROW));
        let files = windows + HEADING + 2.0 * ROW;
        assert_eq!(place(&items, 4), (files, files + HEADING + ROW + EDGE));
        assert_eq!(place(&[], 0), (0.0, 0.0));
    }
}
