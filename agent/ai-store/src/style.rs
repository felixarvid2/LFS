//! What the pages are built of: banners, cards, buttons and pictures.

use cosmic::{
    Element,
    iced::{
        Alignment, Background, Border, Color, ContentFit, Degrees, Gradient, Length,
        core::text::{Ellipsize, EllipsizeHeightLimit, Wrapping},
        gradient,
        widget::{row, scrollable},
    },
    theme,
    widget::{self, button, column, container, icon, space, text},
};

use crate::{
    app::{Message, Store},
    catalog::App,
    color::{self, Look, Rgb},
    pictures::Source,
    shelves::Shelf,
};

pub type El<'a> = Element<'a, Message>;

pub const GAP: f32 = 12.0;
pub const CARD: f32 = 92.0;
const ROUND: f32 = 18.0;
const CORNER: f32 = 14.0;

pub fn dark() -> bool {
    theme::active().cosmic().is_dark
}

// --- text -------------------------------------------------------------------------

fn soft_style(t: &cosmic::Theme) -> cosmic::iced::widget::text::Style {
    let mut color: Color = t.cosmic().on_bg_component_color().into();
    color.a *= 0.72;
    cosmic::iced::widget::text::Style { color: Some(color), ..Default::default() }
}

pub fn soft<'a>(s: impl Into<std::borrow::Cow<'a, str>> + 'a) -> El<'a> {
    text::caption(s).class(theme::Text::Custom(soft_style)).into()
}

/// On one line, with three dots where it is cut.
pub fn one<'a>(t: widget::Text<'a, cosmic::Theme>) -> widget::Text<'a, cosmic::Theme> {
    t.wrapping(Wrapping::None).ellipsize(Ellipsize::End(EllipsizeHeightLimit::Lines(1)))
}

/// At most so many lines of this height. (With the dots the library puts a
/// space first on every line but the first.)
pub fn lines<'a>(t: widget::Text<'a, cosmic::Theme>, n: u8, height: f32) -> El<'a> {
    container(t.wrapping(Wrapping::WordOrGlyph)).max_height(f32::from(n) * height).clip(true).into()
}

pub fn soft_one<'a>(s: impl Into<std::borrow::Cow<'a, str>> + 'a) -> El<'a> {
    one(text::caption(s).class(theme::Text::Custom(soft_style))).into()
}

/// Two lines of small text in this width, with three dots if there is more.
pub fn soft_two<'a>(s: &str, width: f32) -> El<'a> {
    // An average letter is about 6.2 wide, and lines are seldom full.
    let fits = (2.0 * width / 6.1) as usize;
    lines(text::caption(short(s, fits)).class(theme::Text::Custom(soft_style)), 2, 17.0)
}

/// The first words, about so many letters.
pub fn short(s: &str, letters: usize) -> String {
    let Some((end, _)) = s.char_indices().nth(letters) else { return s.to_string() };
    let cut = s[..end].rfind(' ').filter(|c| *c > end / 2).unwrap_or(end);
    format!("{}…", s[..cut].trim_end_matches([' ', ',', '.', '-', '–']))
}

/// In a banner's colour, a little weaker than its headings.
pub fn faint(look: Look) -> theme::Text {
    let mut c = color::iced(look.ink);
    c.a = 0.86;
    theme::Text::Color(c)
}

// --- surfaces ---------------------------------------------------------------------

fn slope(look: Look) -> Background {
    Background::Gradient(Gradient::Linear(
        gradient::Linear::new(Degrees(120.0))
            .add_stop(0.0, color::iced(look.from))
            .add_stop(1.0, color::iced(look.to)),
    ))
}

pub fn banner(look: Look) -> theme::Container<'static> {
    theme::Container::custom(move |_| container::Style {
        background: Some(slope(look)),
        text_color: Some(color::iced(look.ink)),
        icon_color: Some(color::iced(look.ink)),
        border: Border { radius: ROUND.into(), ..Default::default() },
        ..Default::default()
    })
}

/// One colour on the inside, for bars and dots.
pub fn filled(c: Color, radius: f32) -> theme::Container<'static> {
    theme::Container::custom(move |_| container::Style {
        background: Some(Background::Color(c)),
        border: Border { radius: radius.into(), ..Default::default() },
        ..Default::default()
    })
}

pub fn card<'a>(content: impl Into<El<'a>>) -> El<'a> {
    container(content).padding(16).width(Length::Fill).class(theme::Container::Card).into()
}

// --- buttons ----------------------------------------------------------------------

/// A whole card that can be pressed. The card is drawn by a container behind
/// the button, which itself shows only that the pointer is on it: a button
/// with a background costs a layer of its own, and that a mask as large as the
/// window for each of the dozens of cards.
pub fn card_button<'a>(content: impl Into<El<'a>>, padding: u16, height: f32, press: Message) -> El<'a> {
    fn style(t: &cosmic::Theme, focused: bool, background: Option<Color>) -> button::Style {
        let c = t.cosmic();
        button::Style {
            background: background.map(Background::Color),
            text_color: Some(c.on_bg_component_color().into()),
            icon_color: Some(c.on_bg_component_color().into()),
            border_radius: CORNER.into(),
            outline_width: if focused { 2.0 } else { 0.0 },
            outline_color: c.accent_color().into(),
            ..button::Style::new()
        }
    }
    let component = |t: &cosmic::Theme| t.cosmic().background(t.transparent).component.clone();
    let pressed = button::custom(container(content).center_y(Length::Fill))
        .padding([0, padding])
        .width(Length::Fill)
        .height(height)
        .class(theme::Button::Custom {
            active: Box::new(move |f, t| style(t, f, None)),
            disabled: Box::new(move |t| style(t, false, None)),
            hovered: Box::new(move |f, t| style(t, f, Some(component(t).hover.into()))),
            pressed: Box::new(move |f, t| style(t, f, Some(component(t).pressed.into()))),
        })
        .on_press(press);
    container(pressed)
        .class(theme::Container::custom(move |t| container::Style {
            background: Some(Background::Color(component(t).base.into())),
            border: Border { radius: CORNER.into(), ..Default::default() },
            ..Default::default()
        }))
        .into()
}

/// A coloured tile that can be pressed.
pub fn tile_button(look: Look) -> theme::Button {
    let style = move |t: &cosmic::Theme, focused: bool, shift: f32| {
        let move_to = |c: Rgb| {
            let mut c = color::iced(c);
            (c.r, c.g, c.b) = ((c.r * shift).min(1.0), (c.g * shift).min(1.0), (c.b * shift).min(1.0));
            c
        };
        let ink = Some(color::iced(look.ink));
        button::Style {
            background: Some(Background::Gradient(Gradient::Linear(
                gradient::Linear::new(Degrees(120.0))
                    .add_stop(0.0, move_to(look.from))
                    .add_stop(1.0, move_to(look.to)),
            ))),
            text_color: ink,
            icon_color: ink,
            border_radius: 14.0.into(),
            outline_width: if focused { 2.0 } else { 0.0 },
            outline_color: t.cosmic().accent_color().into(),
            ..button::Style::new()
        }
    };
    theme::Button::Custom {
        active: Box::new(move |f, t| style(t, f, 1.0)),
        disabled: Box::new(move |t| style(t, false, 1.0)),
        // Darker, so that the text is never harder to read.
        hovered: Box::new(move |f, t| style(t, f, 0.9)),
        pressed: Box::new(move |f, t| style(t, f, 0.8)),
    }
}

/// A button on a banner: filled with the text's colour, or only a shade of it.
pub fn on_banner<'a>(look: Look, label: &'a str, strong: bool, press: Message) -> El<'a> {
    let style = move |t: &cosmic::Theme, focused: bool, alpha: f32| {
        let mut back = color::iced(look.ink);
        back.a = if strong { alpha } else { 0.16 + (1.0 - alpha) };
        let ink = Some(color::iced(if strong { look.from } else { look.ink }));
        button::Style {
            background: Some(Background::Color(back)),
            text_color: ink,
            icon_color: ink,
            border_radius: 20.0.into(),
            outline_width: if focused { 2.0 } else { 0.0 },
            outline_color: t.cosmic().accent_color().into(),
            ..button::Style::new()
        }
    };
    button::custom(text::heading(label).wrapping(Wrapping::None))
        .padding([8, 22])
        .class(theme::Button::Custom {
            active: Box::new(move |f, t| style(t, f, 1.0)),
            disabled: Box::new(move |t| style(t, false, 0.6)),
            hovered: Box::new(move |f, t| style(t, f, 0.92)),
            pressed: Box::new(move |f, t| style(t, f, 0.84)),
        })
        .on_press(press)
        .into()
}

/// An arrow or a cross on a banner or over a picture.
pub fn round_icon(name: &'static str, ink: Rgb, label: &'static str, press: Message) -> El<'static> {
    let style = move |alpha: f32| {
        let mut back = color::iced(ink);
        back.a = alpha;
        button::Style {
            background: Some(Background::Color(back)),
            icon_color: Some(color::iced(ink)),
            text_color: Some(color::iced(ink)),
            border_radius: 18.0.into(),
            ..button::Style::new()
        }
    };
    let arrow = button::custom(container(icon::from_name(name).size(16).symbolic(true).icon()).center(Length::Fill))
        .width(36)
        .height(36)
        .padding(0)
        .class(theme::Button::Custom {
            active: Box::new(move |_, _| style(0.16)),
            disabled: Box::new(move |_| style(0.05)),
            hovered: Box::new(move |_, _| style(0.28)),
            pressed: Box::new(move |_, _| style(0.36)),
        })
        .on_press(press);
    widget::tooltip(arrow, text::caption(label), widget::tooltip::Position::Bottom).into()
}

/// A choice among a few.
pub fn chip(label: &str, on: bool, press: Message) -> El<'_> {
    let style = move |t: &cosmic::Theme, focused: bool, hover: bool| {
        let c = t.cosmic();
        let part = c.background(t.transparent).component.clone();
        let (back, ink) = match (on, hover) {
            (true, _) => (c.accent_color().into(), c.on_accent_color()),
            // A shade of the text, so that it shows on the page and on a card.
            (false, _) => {
                let mut shade: Color = part.on.into();
                shade.a = if hover { 0.18 } else { 0.1 };
                (shade, part.on)
            }
        };
        button::Style {
            background: Some(Background::Color(back)),
            text_color: Some(ink.into()),
            icon_color: Some(ink.into()),
            border_radius: 16.0.into(),
            outline_width: if focused { 2.0 } else { 0.0 },
            outline_color: c.accent_color().into(),
            ..button::Style::new()
        }
    };
    button::custom(text::body(label).wrapping(Wrapping::None))
        .padding([5, 14])
        .class(theme::Button::Custom {
            active: Box::new(move |f, t| style(t, f, false)),
            disabled: Box::new(move |t| style(t, false, false)),
            hovered: Box::new(move |f, t| style(t, f, true)),
            pressed: Box::new(move |f, t| style(t, f, true)),
        })
        .on_press(press)
        .into()
}

/// Only its content, as a picture that can be pressed.
pub fn bare() -> theme::Button {
    let style = |t: &cosmic::Theme, focused: bool| button::Style {
        border_radius: 12.0.into(),
        outline_width: if focused { 2.0 } else { 0.0 },
        outline_color: t.cosmic().accent_color().into(),
        ..button::Style::new()
    };
    theme::Button::Custom {
        active: Box::new(move |f, t| style(t, f)),
        disabled: Box::new(move |t| style(t, false)),
        hovered: Box::new(move |f, t| style(t, f)),
        pressed: Box::new(move |f, t| style(t, f)),
    }
}

pub fn colored(name: &'static str, size: u16, color: fn(&cosmic::Theme) -> Color) -> El<'static> {
    icon::from_name(name)
        .symbolic(true)
        .size(size)
        .icon()
        .class(theme::Svg::Custom(std::rc::Rc::new(move |t| widget::svg::Style { color: Some(color(t)) })))
        .into()
}

// --- pictures ---------------------------------------------------------------------

/// A picture that fits within the size, or a quiet place for it until it is there.
pub fn picture<'a>(s: &Store, source: &Source, size: (f32, f32), round: f32) -> El<'a> {
    match s.pictures.get(source, size, round, s.scale) {
        Some(l) => widget::image(l.handle)
            .width(l.width as f32 / s.scale)
            .height(l.height as f32 / s.scale)
            .content_fit(ContentFit::Fill)
            .into(),
        None => container(space::horizontal())
            .width(size.0)
            .height(size.1)
            .class(theme::Container::custom(move |t| {
                let mut c: Color = t.cosmic().on_bg_component_color().into();
                c.a = 0.06;
                container::Style {
                    background: Some(Background::Color(c)),
                    border: Border { radius: round.max(size.0.min(size.1) * 0.2).into(), ..Default::default() },
                    ..Default::default()
                }
            }))
            .into(),
    }
}

/// A program's icon, always as wide as it is high. `dark` is what it lies on.
pub fn app_icon<'a>(s: &Store, a: Option<&App>, id: &str, size: f32, dark: bool) -> El<'a> {
    let source = a.and_then(|a| a.icon.clone()).map(Source::File);
    let Some(source) = source.filter(|src| !s.pictures.failed(src)) else {
        // One that no catalogue has: what the desktop's menu would show.
        let shown = icon::from_name(id.to_string())
            .fallback(Some(icon::IconFallback::Names(vec!["application-x-executable".into()])))
            .size(size as u16)
            .icon();
        return container(shown).center(size).into();
    };
    // A black icon on black cannot be seen: it gets something to lie on.
    let tone = s.pictures.get(&source, (size, size), 0.0, s.scale).and_then(|l| l.tone);
    if tone == Some(dark) {
        let plate = if dark { Color::from_rgb8(232, 232, 236) } else { Color::from_rgb8(44, 44, 50) };
        let inner = (size * 0.66).round();
        return container(picture(s, &source, (inner, inner), 0.0)).center(size).class(filled(plate, size * 0.22)).into();
    }
    container(picture(s, &source, (size, size), 0.0)).center(size).into()
}

/// The colours of a program's banner: its maker's own, or from its icon.
pub fn look(s: &Store, a: &App) -> Look {
    let dark = dark();
    if let Some(c) = a.brand[usize::from(dark)].or(a.brand[usize::from(!dark)]) {
        return Look::new(c);
    }
    let icon = a.icon.clone().map(Source::File);
    let from_icon = icon.and_then(|i| s.pictures.get(&i, (64.0, 64.0), 0.0, 1.0)).and_then(|l| l.color);
    let shelf = Shelf::ALL.into_iter().find(|s| s.holds(a)).unwrap_or(Shelf::Tools);
    Look::quiet(from_icon.unwrap_or(shelf.colour()), dark)
}

// --- layout -----------------------------------------------------------------------

pub fn columns(width: f32) -> usize {
    match width {
        w if w >= 820.0 => 3,
        w if w >= 600.0 => 2,
        _ => 1,
    }
}

/// Equal parts in rows. The last row is filled with nothing.
pub fn grid<'a>(items: Vec<El<'a>>, columns: usize) -> El<'a> {
    let mut rows = column::with_capacity(items.len() / columns + 1).spacing(GAP);
    let mut items = items.into_iter().peekable();
    while items.peek().is_some() {
        let mut line = row![].spacing(GAP);
        for _ in 0..columns {
            let item = items.next().unwrap_or_else(|| space::horizontal().into());
            line = line.push(container(item).width(Length::FillPortion(1)));
        }
        rows = rows.push(line);
    }
    rows.into()
}

/// A bar that is filled so far, from 0 to 1.
pub fn bar<'a>(part: f32, full: Color, empty: Color) -> El<'a> {
    const ALL: u16 = 1000;
    let done = ((part * f32::from(ALL)) as u16).min(ALL);
    let piece = |n: u16, c: Color| {
        container(space::horizontal()).width(Length::FillPortion(n)).height(6).class(filled(c, 3.0))
    };
    let mut line = row![].align_y(Alignment::Center);
    if done > 0 {
        line = line.push(piece(done, full));
    }
    if done < ALL {
        line = line.push(piece(ALL - done, empty));
    }
    line.into()
}

pub fn sideways<'a>(content: impl Into<El<'a>>, id: &'static str) -> El<'a> {
    scrollable(content)
        .id(widget::Id::new(id))
        .direction(scrollable::Direction::Horizontal(scrollable::Scrollbar::hidden()))
        .into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cut_between_words() {
        assert_eq!(short("Kort", 10), "Kort");
        assert_eq!(short("Rita, måla och färglägg", 16), "Rita, måla och…");
        assert_eq!(short("Rita, måla och färglägg", 6), "Rita…");
        assert_eq!(short("åäöåäöåäöåäö", 4), "åäöå…");
    }
}
