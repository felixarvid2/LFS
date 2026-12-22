//! What each page shows.

use cosmic::{
    Apply, theme,
    iced::{
        Alignment, Color, Length,
        widget::{column, mouse_area, opaque, row, stack},
    },
    widget::{self, button, container, flex_row, icon, space, text, text_input, toaster},
};

use crate::{
    access::{self, Reach},
    app::{APPLETS, Message, Order, Page, Question, Store, symbol},
    catalog::{App, Link, Para, Shot, Verified},
    color::{self, Look},
    flathub::List,
    flatpak::{Details, Installed, Opened, Update, programs},
    pictures::Source,
    shelves::Shelf,
    style::{
        CARD, El, GAP, app_icon, banner, bar, bare, card, card_button, chip, colored, columns, dark, faint, filled,
        grid, lines, look, on_banner, one, picture, round_icon, short, sideways, soft, soft_one, soft_two, tile_button,
    },
    words::{count, date, size, sv, tr},
};

pub const SEARCH: &str = "search";
pub const PAGE: &str = "page";
pub const SHOTS: &str = "shots";
/// Wider than this is only harder to read.
const WIDTH: f32 = 1240.0;
const SHOT: f32 = 300.0;
const HERO: f32 = 296.0;

fn edge(s: &Store) -> f32 {
    if s.width() < 600.0 { 12.0 } else { 24.0 }
}

/// The width that the page's content has.
fn inner(s: &Store) -> f32 {
    (s.width().min(WIDTH) - 2.0 * edge(s)).max(200.0)
}

pub fn view(s: &Store) -> El<'_> {
    let content: El = match (&s.catalog, &s.page) {
        // These need no catalogue.
        (_, Page::Installed) => installed(s),
        (_, Page::Updates) => updates(s),
        (None, _) => empty(s),
        (_, Page::Explore) => explore(s),
        (_, Page::Shelf(shelf)) => shelf_page(s, *shelf),
        (_, Page::List(l)) => list_page(s, *l),
        (_, Page::Search(q)) => search_page(s, q),
        (_, Page::Opens(m)) => opens_page(s, m),
        (_, Page::Program(id, remote)) => match s.app(id, remote.as_deref()) {
            Some(a) => program(s, a),
            None => unknown(s, id),
        },
    };
    let side = edge(s);
    let page = widget::scrollable(
        container(container(content).max_width(WIDTH).padding([0.0, side, 32.0, side])).center_x(Length::Fill),
    )
    .id(widget::Id::new(PAGE))
    .on_scroll(|v| Message::Scrolled(v.absolute_offset().y))
    .height(Length::Fill);
    let page = toaster(&s.toasts, page);
    match s.shot.and_then(|i| shown_shot(s, i)) {
        Some(over) => stack![page, over].into(),
        None => page,
    }
}

// --- the frame --------------------------------------------------------------------

pub fn header_start(s: &Store) -> Vec<El<'_>> {
    if !s.can_go_back() {
        return Vec::new();
    }
    let back = button::icon(icon::from_name("go-previous-symbolic"))
        .tooltip(tr("Tillbaka", "Back"))
        .on_press(Message::Back);
    vec![back.into()]
}

pub fn header_end() -> Vec<El<'static>> {
    vec![
        button::icon(icon::from_name("emblem-system-symbolic"))
            .tooltip(tr("Källor", "Sources"))
            .on_press(Message::Sources(true))
            .into(),
    ]
}

pub fn search_field(s: &Store) -> El<'_> {
    let mut field = text_input::search_input(tr("Sök program", "Search programs"), s.search.as_str())
        .id(widget::Id::new(SEARCH))
        .width(Length::Fixed((s.window.0 * 0.32).clamp(150.0, 400.0)))
        .on_input(Message::Search);
    if !s.search.is_empty() {
        field = field.on_clear(Message::Search(String::new()));
    }
    field.into()
}

/// What is being done, below every page.
pub fn footer(s: &Store) -> Option<El<'_>> {
    let w = s.work.first()?;
    let (part, line) = w.progress.as_ref().map_or((0.0, ""), |p| (p.part, p.line.as_str()));
    let line = if w.cancelled { tr("Avbryter…", "Cancelling…") } else { line };
    let t = theme::active();
    let c = t.cosmic();
    let mut empty: Color = c.on_bg_component_color().into();
    empty.a = 0.14;
    let waiting = match s.work.len() - 1 {
        0 => String::new(),
        n => format!("{n} {}", tr("väntar", "waiting")),
    };
    let app = s.app(&w.id, None);
    let mut top = row![
        one(text::heading(w.title.as_str())),
        soft_one(line),
        space::horizontal(),
        soft(waiting),
    ]
    .spacing(12)
    .align_y(Alignment::Center);
    if app.is_none() && w.id.is_empty() {
        top = top.width(Length::Fill);
    }
    let mut all = row![].spacing(14).align_y(Alignment::Center);
    if !w.id.is_empty() {
        all = all.push(app_icon(s, app, &w.id, 36.0, dark()));
    }
    all = all.push(column![top, bar(part, c.accent_color().into(), empty)].spacing(6).width(Length::Fill));
    if !w.cancelled {
        all = all.push(button::standard(tr("Avbryt", "Cancel")).on_press(Message::Cancel(w.number)));
    }
    Some(container(all).padding([10, 16]).width(Length::Fill).class(theme::Container::Card).apply(container).padding([0, 8, 8, 8]).into())
}

// --- pieces -----------------------------------------------------------------------

fn section<'a>(title: &str, more: Option<Message>, content: impl Into<El<'a>>) -> El<'a> {
    let mut head = row![text::title3(title.to_string()).width(Length::Fill)].align_y(Alignment::Center);
    if let Some(m) = more {
        head = head.push(
            button::text(tr("Visa alla", "Show all"))
                .trailing_icon(icon::from_name("go-next-symbolic").size(16))
                .on_press(m),
        );
    }
    column![head, content.into()].spacing(10).into()
}

fn message<'a>(title: impl Into<String>, below: impl Into<String>, action: Option<El<'a>>) -> El<'a> {
    let mut c = column![text::title3(title.into()), text::body(below.into()).align_x(Alignment::Center)]
        .spacing(10)
        .align_x(Alignment::Center);
    if let Some(a) = action {
        c = c.push(a);
    }
    container(c.max_width(520)).center_x(Length::Fill).padding([96, 24]).into()
}

/// No catalogue: it is being read or fetched, or it could not be.
fn empty(s: &Store) -> El<'_> {
    if !s.loaded {
        return space::vertical().height(1).into();
    }
    if s.refreshing {
        let line = container(widget::progress_bar::indeterminate_linear()).width(260);
        return message(
            tr("Hämtar katalogen", "Fetching the catalogue"),
            tr("Det tar en liten stund första gången.", "It takes a little while the first time."),
            Some(line.into()),
        );
    }
    let again = button::suggested(tr("Försök igen", "Try again")).on_press(Message::CheckUpdates);
    match &s.problem {
        Some(p) => message(tr("Katalogen kunde inte hämtas", "The catalogue could not be fetched"), p.clone(), Some(again.into())),
        None => message(
            tr("Ingen källa är tillagd", "No source is added"),
            tr("Öppna en .flatpakrepo-fil med programbutiken, till exempel Flathubs från flathub.org.",
               "Open a .flatpakrepo file with the store, for example Flathub's from flathub.org."),
            Some(again.into()),
        ),
    }
}

fn unknown<'a>(s: &Store, id: &str) -> El<'a> {
    if let Some(i) = s.state.program(id) {
        let open = button::suggested(tr("Öppna", "Open")).on_press(Message::Launch(i.id.clone()));
        let remove = button::standard(tr("Avinstallera", "Uninstall")).on_press(Message::AskRemove(i.id.clone()));
        return message(
            i.name.clone(),
            tr("Programmet är installerat, men finns inte i någon källas katalog.",
               "The program is installed, but is in no source's catalogue."),
            Some(row![open, remove].spacing(8).into()),
        );
    }
    message(
        tr("Programmet finns inte här", "The program is not here"),
        format!("{id}: {}", tr("ingen av dina källor har det.", "none of your sources has it.")),
        None,
    )
}

/// A program among others.
fn app_card<'a>(s: &Store, a: &App, width: f32) -> El<'a> {
    let room = width - 134.0;
    let mut line = row![
        app_icon(s, Some(a), &a.id, 56.0, dark()),
        column![one(text::heading(a.name.clone())), soft_two(&a.summary, room)]
            .spacing(2)
            .width(Length::Fill),
    ]
    .spacing(14)
    .align_y(Alignment::Center);
    if s.state.program(&a.id).is_some() {
        line = line.push(colored("object-select-symbolic", 16, |t| t.cosmic().success_text_color().into()));
    }
    card_button(line, 16, CARD, Message::Go(Page::Program(a.id.clone(), None)))
}

fn cards<'a>(s: &Store, ids: &[String], columns: usize) -> El<'a> {
    let n = columns as f32;
    let width = (inner(s) - GAP * (n - 1.0)) / n;
    grid(ids.iter().filter_map(|id| s.app(id, None)).map(|a| app_card(s, a, width)).collect(), columns)
}

/// Any number of programs: only the rows near the window are built.
/// `above` is about how much of the page comes before them.
fn many<'a>(s: &Store, above: f32) -> El<'a> {
    let n = columns(inner(s));
    let step = CARD + GAP;
    let rows = s.ids.len().div_ceil(n);
    let first = (((s.scroll - above) / step) as usize).saturating_sub(3).min(rows);
    let last = (first + (s.window.1 / step) as usize + 8).min(rows);
    let shown = &s.ids[(first * n).min(s.ids.len())..(last * n).min(s.ids.len())];
    column![
        space::vertical().height(first as f32 * step),
        cards(s, shown, n),
        space::vertical().height((rows - last) as f32 * step),
    ]
    .into()
}

// --- the first page ---------------------------------------------------------------

fn explore(s: &Store) -> El<'_> {
    let width = inner(s);
    let n = columns(width);
    let few = |ids: &'_ [String]| ids[..ids.len().min(if n == 1 { 5 } else { n * 3 })].to_vec();
    let row_of = |i: usize| {
        let (list, ids) = &s.rows[i];
        (!ids.is_empty())
            .then(|| section(&Page::List(*list).title(), Some(Message::Go(Page::List(*list))), cards(s, &few(ids), n)))
    };
    let mut all = column![].spacing(34);
    if let Some(id) = s.picks.get(s.hero)
        && let Some(a) = s.app(id, None)
    {
        all = all.push(hero(s, a, width));
    }
    all = all.push_maybe(row_of(0));
    all = all.push(section(tr("Avdelningar", "Departments"), None, tiles(n)));
    if !s.rows[1].1.is_empty() {
        all = all.push(section(
            &Page::List(List::Popular).title(),
            Some(Message::Go(Page::List(List::Popular))),
            chart(s, &few(&s.rows[1].1), n),
        ));
    }
    all.push_maybe(row_of(2)).push_maybe(row_of(3)).into()
}

/// One of the week's picks, in its own colours.
fn hero<'a>(s: &Store, a: &App, width: f32) -> El<'a> {
    let look = look(s, a);
    let wide = width >= 640.0;
    let shot = a.shots.first().filter(|_| wide);
    let open = Message::Go(Page::Program(a.id.clone(), None));
    let tag = text::caption_heading(tr("VECKANS VAL", "THIS WEEK'S PICKS")).class(faint(look));
    let name = row![app_icon(s, Some(a), &a.id, 72.0, look.is_dark()), lines(text::title2(a.name.clone()), 2, 43.0)]
        .spacing(16)
        .align_y(Alignment::Center);
    let press = if s.state.program(&a.id).is_some() {
        on_banner(look, tr("Öppna", "Open"), true, Message::Launch(a.id.clone()))
    } else {
        on_banner(look, tr("Visa", "Show"), true, open.clone())
    };
    let mut below = row![press].spacing(10).align_y(Alignment::Center);
    if s.picks.len() > 1 {
        let turn = |by: usize| Message::Hero((s.hero + by) % s.picks.len());
        let dots = s.picks.iter().enumerate().map(|(i, _)| {
            let mut c = color::iced(look.ink);
            c.a = if i == s.hero { 1.0 } else { 0.35 };
            let dot = container(space::horizontal())
                .width(if i == s.hero { 18.0 } else { 8.0 })
                .height(8)
                .class(filled(c, 4.0));
            mouse_area(dot).on_press(Message::Hero(i)).into()
        });
        below = below
            .push(space::horizontal())
            .push(round_icon("go-previous-symbolic", look.ink, tr("Föregående", "Previous"), turn(s.picks.len() - 1)))
            .push(row(dots.collect::<Vec<El>>()).spacing(6).align_y(Alignment::Center))
            .push(round_icon("go-next-symbolic", look.ink, tr("Nästa", "Next"), turn(1)));
    }
    let words = column![
        tag,
        space::vertical().height(14),
        name,
        space::vertical().height(12),
        lines(text::body(a.summary.clone()).class(faint(look)), 3, 21.0),
        space::vertical(),
        below,
    ]
    .width(Length::FillPortion(9))
    .height(Length::Fill)
    .padding([26, 0, 24, 0]);
    let mut all = row![words].spacing(32).padding([0, 32]);
    if let Some(shot) = shot {
        // Its lower edge goes below the banner's, as a page in a drawer.
        let w = (width - 96.0) * 11.0 / 20.0;
        let source = shot.at((w * s.scale) as u32).map(|p| Source::Web(p.url.clone()));
        let pic = source.map(|src| picture(s, &src, (w, w), 12.0));
        let pic = container(row![pic.unwrap_or_else(|| space::horizontal().into())])
            .padding([34, 0, 0, 0])
            .width(Length::FillPortion(11))
            .height(HERO)
            .align_x(Alignment::Center)
            .clip(true);
        all = all.push(mouse_area(pic).on_press(open));
    }
    container(all).width(Length::Fill).height(HERO).class(banner(look)).clip(true).into()
}

fn tiles<'a>(n: usize) -> El<'a> {
    let tiles = Shelf::ALL.into_iter().map(|shelf| {
        let look = Look::new(shelf.colour());
        let mut words = column![one(text::title4(shelf.title()))].width(Length::Fill);
        if n > 1 {
            words = words.push(one(text::caption(shelf.about()).class(faint(look))));
        }
        let svg = symbol(shelf.icon(), if n > 1 { 32 } else { 24 }).class(ink(look));
        let line = row![svg, words].spacing(if n > 1 { 18 } else { 12 }).align_y(Alignment::Center);
        button::custom(container(line).center_y(Length::Fill))
            .padding([0, if n > 1 { 22 } else { 14 }])
            .width(Length::Fill)
            .height(if n > 1 { 84 } else { 60 })
            .class(tile_button(look))
            .on_press(Message::Go(Page::Shelf(shelf)))
            .into()
    });
    grid(tiles.collect(), n.max(2))
}

fn ink(look: Look) -> theme::Svg {
    let c = color::iced(look.ink);
    theme::Svg::Custom(std::rc::Rc::new(move |_| widget::svg::Style { color: Some(c) }))
}

/// The most installed, with their places.
fn chart<'a>(s: &Store, ids: &[String], n: usize) -> El<'a> {
    let rows = ids.len().div_ceil(n);
    let line = |i: usize| -> Option<El<'a>> {
        let a = s.app(ids.get(i)?, None)?;
        let installs = format!("{} {}", count(s.lists.installs(&a.id)), tr("i månaden", "a month"));
        let place = text::title3((i + 1).to_string()).width(34).align_x(Alignment::Center);
        let content = row![
            place,
            app_icon(s, Some(a), &a.id, 44.0, dark()),
            column![one(text::heading(a.name.clone())), soft_one(installs)].width(Length::Fill),
        ]
        .spacing(12)
        .align_y(Alignment::Center);
        Some(card_button(content, 12, 68.0, Message::Go(Page::Program(a.id.clone(), None))))
    };
    // Downwards and then to the next column, as a list is read.
    let columns = (0..n).map(|c| {
        let lines = (0..rows).filter_map(|r| line(c * rows + r));
        container(column(lines.collect::<Vec<El>>())).width(Length::FillPortion(1)).into()
    });
    card(row(columns.collect::<Vec<El>>()).spacing(GAP))
}

// --- many programs ----------------------------------------------------------------

fn how_many(n: usize) -> String {
    match n {
        1 => tr("1 program", "1 program").into(),
        n => format!("{} {}", count(n as u64), tr("program", "programs")),
    }
}

fn shelf_page(s: &Store, shelf: Shelf) -> El<'_> {
    let look = Look::new(shelf.colour());
    let head = row![
        symbol(shelf.icon(), 48).class(ink(look)),
        column![
            text::title2(shelf.title()),
            text::body(shelf.about()).class(faint(look)),
        ]
        .spacing(2)
        .width(Length::Fill),
    ]
    .spacing(22)
    .align_y(Alignment::Center);
    let head = container(head).padding([24, 30]).width(Length::Fill).class(banner(look));

    let mut above = 116.0 + 20.0;
    let mut all = column![head].spacing(20);
    if shelf == Shelf::Applets && s.lacks_applets() {
        return all.push(no_applets(s)).into();
    }
    if !shelf.parts().is_empty() {
        let first = chip(tr("Alla", "All"), s.part.is_none(), Message::Part(None));
        let rest = shelf
            .parts()
            .iter()
            .enumerate()
            .map(|(i, p)| chip(p.0, s.part == Some(i), Message::Part((s.part != Some(i)).then_some(i))));
        let chips = std::iter::once(first).chain(rest).collect();
        all = all.push(flex_row(chips).row_spacing(8).column_spacing(8).width(Length::Fill));
        above += 52.0;
    }
    let order = |o: Order, label| chip(label, s.order == o, Message::Order(o));
    let mut sort = row![soft(how_many(s.ids.len())), space::horizontal()].spacing(6).align_y(Alignment::Center);
    // Nobody counts how often the applets are installed.
    if shelf != Shelf::Applets {
        sort = sort.push(order(Order::Popular, tr("Populärast", "Most popular")));
    }
    sort = sort.push(order(Order::New, tr("Nyast", "Newest"))).push(order(Order::Name, tr("A–Ö", "A–Z")));
    all.push(sort).push(many(s, above + 52.0)).into()
}

fn no_applets(s: &Store) -> El<'_> {
    let adding = s.work.iter().any(|w| matches!(&w.job, crate::flatpak::Job::AddRepo { name, .. } if name == APPLETS));
    let add = button::suggested(tr("Lägg till källan", "Add the source"))
        .on_press_maybe((!adding).then_some(Message::AskApplets));
    message(
        tr("Fler appletar till panelen", "More applets for the panel"),
        tr("Appletarna finns i en egen källa från System76, som gör COSMIC. Lägg till den, så visas de här.",
           "The applets are in a source of their own from System76, who make COSMIC. Add it, and they are shown here."),
        Some(add.into()),
    )
}

fn list_page(s: &Store, list: List) -> El<'_> {
    column![text::title2(Page::List(list).title()), many(s, 60.0)].spacing(16).into()
}

fn ask_card<'a>(title: &'a str, below: &'a str, question: String) -> El<'a> {
    let words = column![text::heading(title), soft(below)].spacing(2).width(Length::Fill);
    let ask = button::standard(tr("Fråga agenten", "Ask the agent")).on_press(Message::Ask(question));
    card(row![words, ask].spacing(16).align_y(Alignment::Center))
}

fn search_page<'a>(s: &'a Store, q: &'a str) -> El<'a> {
    let q = q.trim();
    let title = if sv() { format!("Sökresultat för ”{q}”") } else { format!("Results for “{q}”") };
    let question = if sv() {
        format!("Jag letar efter ett program: \"{q}\". Vilket på Flathub passar bäst, och varför? Installera inget än.")
    } else {
        format!("I am looking for a program: \"{q}\". Which one on Flathub fits best, and why? Do not install anything yet.")
    };
    let ask = ask_card(
        tr("Hittar du inte rätt?", "Not what you are looking for?"),
        tr("Agenten kan föreslå ett program efter vad du vill göra.",
           "The agent can suggest a program from what you want to do."),
        question,
    );
    let below = if s.ids.is_empty() {
        tr("Inget program stämmer med det.", "No program matches that.").to_string()
    } else {
        how_many(s.ids.len())
    };
    column![column![text::title2(title), soft(below)].spacing(2), many(s, 80.0), ask].spacing(16).into()
}

fn opens_page<'a>(s: &'a Store, mime: &'a str) -> El<'a> {
    let below = if s.ids.is_empty() {
        format!("{} {mime}.", tr("Inget program säger att det öppnar", "No program says that it opens"))
    } else {
        format!("{} · {mime}", how_many(s.ids.len()))
    };
    let title = text::title2(tr("Program som öppnar filen", "Programs that open the file"));
    column![column![title, soft(below)].spacing(2), many(s, 80.0)].spacing(16).into()
}

// --- a program --------------------------------------------------------------------

fn program<'a>(s: &'a Store, a: &'a App) -> El<'a> {
    let width = inner(s);
    let details = s.details.get(&a.full_ref).and_then(Option::as_ref);
    let mut all = column![program_banner(s, a, width), facts(s, a, details, width)].spacing(20);
    if let Some(Err(e)) = details {
        all = all.push(notice("dialog-warning-symbolic", e));
    }
    let ended = s.state.program(&a.id).and_then(|i| i.ended.as_ref());
    let ended = ended.or(details.and_then(|d| d.as_ref().ok()?.ended.as_ref()));
    if let Some(why) = ended {
        let what = tr("Programmet får inga fler uppdateringar.", "The program gets no more updates.");
        all = all.push(notice("dialog-warning-symbolic", &format!("{what} {why}")));
    }
    if !a.shots.is_empty() {
        all = all.push_maybe(shots(s, a, width));
    }
    let wide = width >= 860.0;
    let main = column![about(s, a)].push_maybe(news(s, a)).push_maybe(addons(s, a, details)).spacing(28);
    let side = column![]
        .push_maybe(details.and_then(|d| d.as_ref().ok()).map(|d| reach(a, d)))
        .push(more(a))
        .spacing(16);
    if wide {
        let main = main.width(Length::FillPortion(5));
        all.push(row![main, side.width(Length::FillPortion(3))].spacing(32)).into()
    } else {
        all.push(main).push(side).into()
    }
}

fn notice<'a>(icon: &'static str, s: &str) -> El<'a> {
    let mark = colored(icon, 16, |t| t.cosmic().warning_text_color().into());
    card(row![mark, text::body(s.to_string()).width(Length::Fill)].spacing(12).align_y(Alignment::Center))
}

fn program_banner<'a>(s: &'a Store, a: &'a App, width: f32) -> El<'a> {
    let look = look(s, a);
    let wide = width >= 640.0;
    let mut maker = row![].spacing(6).align_y(Alignment::Center);
    if !a.developer.is_empty() {
        maker = maker.push(one(text::body(a.developer.as_str())).class(faint(look)));
    }
    if a.verified == Verified::Yes {
        let mark = symbol(include_bytes!("../data/icons/verified.svg"), 16).class(ink(look));
        maker = maker.push(widget::tooltip(
            mark,
            text::caption(tr("Flathub har kontrollerat vem som ger ut programmet",
                             "Flathub has checked who publishes the program")),
            widget::tooltip::Position::Bottom,
        ));
    }
    let name = match a.name.chars().count() {
        _ if !wide => lines(text::title3(a.name.as_str()), 2, 36.0),
        0..=20 => lines(text::title1(a.name.as_str()), 2, 52.0),
        _ => lines(text::title2(a.name.as_str()), 2, 43.0),
    };
    let words = column![
        name,
        maker,
        lines(text::body(a.summary.as_str()).class(faint(look)), 3, 21.0),
    ]
    .spacing(6)
    .width(Length::Fill);
    let head = row![app_icon(s, Some(a), &a.id, if wide { 116.0 } else { 72.0 }, look.is_dark()), words]
        .spacing(if wide { 26 } else { 16 })
        .align_y(Alignment::Center);
    let buttons = actions(s, a, look);
    let content: El = if width >= 860.0 && s.working(&a.id).is_none() {
        row![head.width(Length::Fill), buttons].spacing(24).align_y(Alignment::Center).into()
    } else {
        column![head, buttons].spacing(22).into()
    };
    container(content).padding(if wide { 30 } else { 18 }).width(Length::Fill).class(banner(look)).into()
}

/// What can be done with the program just now.
fn actions<'a>(s: &Store, a: &App, look: Look) -> El<'a> {
    let remove = || on_banner(look, tr("Avinstallera", "Uninstall"), false, Message::AskRemove(a.id.clone()));
    if let Some(w) = s.working(&a.id) {
        let (part, line) = w.progress.clone().map_or((0.0, tr("Väntar på sin tur", "Waiting its turn").to_string()), |p| (p.part, p.line));
        let line = if w.cancelled { tr("Avbryter…", "Cancelling…").to_string() } else { line };
        let mut empty = color::iced(look.ink);
        empty.a = 0.25;
        let percent = text::heading(format!("{} %", (part * 100.0) as u32));
        let words = row![percent, text::body(line).class(faint(look))].spacing(10);
        let mut all = row![column![words, bar(part, color::iced(look.ink), empty)].spacing(8).width(Length::Fill)]
            .spacing(20)
            .align_y(Alignment::Center);
        if !w.cancelled {
            all = all.push(on_banner(look, tr("Avbryt", "Cancel"), false, Message::Cancel(w.number)));
        }
        return all.into();
    }
    if s.state.program(&a.id).is_none() {
        return on_banner(look, tr("Installera", "Install"), true, Message::Install(a.id.clone(), a.remote.clone()));
    }
    if a.applet {
        let hint = tr("Lägg till den under Inställningar → Skrivbord → Panel.",
                      "Add it in Settings → Desktop → Panel.");
        return row![text::caption(hint).class(faint(look)), remove()].spacing(12).align_y(Alignment::Center).into();
    }
    let mut all = row![on_banner(look, tr("Öppna", "Open"), true, Message::Launch(a.id.clone()))].spacing(10);
    if let Some(u) = waiting(s).find(|u| u.app && u.id == a.id) {
        all = all.push(on_banner(look, tr("Uppdatera", "Update"), false, Message::Update(vec![u.full_ref.clone()])));
    }
    all.push(remove()).into()
}

fn waiting(s: &Store) -> impl Iterator<Item = &Update> {
    s.updates.iter().filter_map(|u| u.as_ref().ok()).flatten()
}

type Asked<'a> = Option<&'a Result<Details, String>>;

/// The most important, in a row.
fn facts<'a>(s: &'a Store, a: &'a App, details: Asked<'a>, width: f32) -> El<'a> {
    let fact = |value: String, label: String| -> El<'a> {
        column![one(text::title4(value)), soft_one(label)].align_x(Alignment::Center).width(Length::Fill).into()
    };
    let mut all = Vec::new();
    let known = details.and_then(|d| d.as_ref().ok());
    let reading = if details.is_none() { "…" } else { "–" };
    if let Some(i) = s.state.program(&a.id) {
        all.push(fact(size(i.size), tr("på disken", "on the disk").into()));
    } else {
        let (value, label) = match known {
            Some(d) => match &d.runtime {
                Some(name) => (size(d.download), format!("{} {name}", tr("att hämta, med", "to fetch, with"))),
                None => (size(d.download), tr("att hämta", "to fetch").into()),
            },
            None => (reading.into(), tr("att hämta", "to fetch").into()),
        };
        all.push(fact(value, label));
    }
    let safe = known.map(|d| access::read(&d.metadata).first().map_or(Reach::Little, |r| r.reach));
    let safe = match safe {
        Some(Reach::Wide) => tr("Vid", "Wide"),
        Some(Reach::Some) => tr("Viss", "Some"),
        Some(Reach::Little) => tr("Liten", "Little"),
        None => reading,
    };
    all.push(fact(safe.into(), tr("åtkomst till datorn", "access to the computer").into()));
    if let Some(r) = a.releases.first() {
        let when = if r.time > 0 { date(r.time) } else { tr("version", "version").into() };
        all.push(fact(r.version.clone(), when));
    }
    let free = match a.free() {
        Some(true) => tr("Fri", "Free"),
        Some(false) => tr("Sluten", "Proprietary"),
        None => tr("Okänd", "Unknown"),
    };
    all.push(fact(free.into(), tr("programvara", "software").into()));
    let installs = s.lists.installs(&a.id);
    if installs > 0 {
        all.push(fact(count(installs), tr("installerar i månaden", "install it each month").into()));
    }
    let n = if width >= 760.0 { all.len() } else { 2 };
    container(grid(all, n)).padding([14, 8]).width(Length::Fill).class(theme::Container::Card).into()
}

/// How wide the picture is when it has the strip's height.
fn shot_width(shot: &Shot, width: f32) -> f32 {
    let ratio = shot
        .sizes
        .iter()
        .find(|p| p.width > 0 && p.height > 0)
        .map_or(16.0 / 9.0, |p| p.width as f32 / p.height as f32);
    (SHOT * ratio).clamp(120.0, width)
}

fn shots<'a>(s: &Store, a: &'a App, width: f32) -> Option<El<'a>> {
    let pictures: Vec<El> = a.shots.iter().enumerate().filter_map(|(i, shot)| {
        let w = shot_width(shot, width);
        let source = Source::Web(shot.at((w * s.scale) as u32)?.url.clone());
        // One that cannot be fetched leaves no hole.
        if s.pictures.failed(&source) {
            return None;
        }
        Some(
            button::custom(picture(s, &source, (w, SHOT), 12.0))
                .padding(0)
                .class(bare())
                .on_press(Message::Shot(Some(i)))
                .into(),
        )
    }).collect();
    // Without a network there are none.
    if pictures.is_empty() {
        return None;
    }
    let strip = sideways(row(pictures).spacing(GAP), SHOTS);
    let total: f32 = a.shots.iter().map(|s| shot_width(s, width) + GAP).sum();
    let mut head = row![text::title3(tr("Bilder", "Pictures")).width(Length::Fill)].spacing(8).align_y(Alignment::Center);
    if total > width + GAP {
        let ink = if dark() { [255; 3] } else { [24; 3] };
        let by = width * 0.8;
        head = head
            .push(round_icon("go-previous-symbolic", ink, tr("Föregående", "Previous"), Message::Shots(-by)))
            .push(round_icon("go-next-symbolic", ink, tr("Nästa", "Next"), Message::Shots(by)));
    }
    Some(column![head, strip].spacing(10).into())
}

/// A screenshot as large as the window allows, over the page.
fn shown_shot(s: &Store, i: usize) -> Option<El<'_>> {
    let Page::Program(id, remote) = &s.page else { return None };
    let a = s.app(id, remote.as_deref())?;
    let shot = a.shots.get(i)?;
    let n = a.shots.len();
    let room = ((s.width() - 150.0).max(200.0), (s.window.1 - 170.0).max(150.0));
    let source = Source::Web(shot.at((room.0 * s.scale) as u32)?.url.clone());
    let ink = [255; 3];
    let arrow = |to: usize, name, label| -> El<'_> {
        if n > 1 { round_icon(name, ink, label, Message::Shot(Some(to % n))) } else { space::horizontal().width(36).into() }
    };
    let shown = container(picture(s, &source, room, 10.0)).center(Length::Fill);
    let close = row![space::horizontal(), round_icon("window-close-symbolic", ink, tr("Stäng", "Close"), Message::Shot(None))];
    let caption = if shot.caption.is_empty() { format!("{} / {n}", i + 1) } else { format!("{}  ·  {} / {n}", shot.caption, i + 1) };
    let caption = container(text::body(caption).class(theme::Text::Color(Color::WHITE))).center_x(Length::Fill);
    let middle = row![
        arrow(i + n - 1, "go-previous-symbolic", tr("Föregående", "Previous")),
        shown,
        arrow(i + 1, "go-next-symbolic", tr("Nästa", "Next")),
    ]
    .spacing(12)
    .align_y(Alignment::Center);
    let all = container(column![close, middle, caption].spacing(8))
        .padding(16)
        .width(Length::Fill)
        .height(Length::Fill)
        .class(filled(Color::from_rgba8(8, 8, 12, 0.9), 0.0));
    Some(opaque(mouse_area(all).on_press(Message::Shot(None))))
}

fn paras<'a>(all: &'a [Para]) -> El<'a> {
    let mut c = column![].spacing(8);
    for p in all {
        let shown: El = match p {
            Para::Text(t) => text::body(t.as_str()).into(),
            Para::Heading(t) => text::heading(t.as_str()).into(),
            Para::Item(t) => row![text::body("•"), text::body(t.as_str()).width(Length::Fill)].spacing(10).into(),
        };
        c = c.push(shown);
    }
    c.into()
}

/// How many pieces make about this many letters.
fn enough(all: &[Para], letters: usize) -> usize {
    let mut sum = 0;
    for (i, p) in all.iter().enumerate() {
        let (Para::Text(t) | Para::Item(t) | Para::Heading(t)) = p;
        sum += t.len().max(60);
        if sum >= letters {
            // Two lines more are better shown than hidden.
            return if all.len() - i <= 2 { all.len() } else { i + 1 };
        }
    }
    all.len()
}

/// The text, or its beginning and a button.
fn folded<'a>(title: &str, all: &'a [Para], letters: usize, open: bool, press: Message) -> El<'a> {
    let n = enough(all, letters);
    let shown = if open { all } else { &all[..n] };
    let mut c = column![text::title3(title.to_string()), paras(shown)].spacing(10);
    if n < all.len() {
        let label = if open { tr("Visa mindre", "Show less") } else { tr("Visa mer", "Show more") };
        c = c.push(button::text(label).on_press(press));
    }
    c.into()
}

fn about<'a>(s: &Store, a: &'a App) -> El<'a> {
    folded(&format!("{} {}", tr("Om", "About"), a.name), &a.about, 700, s.more, Message::More)
}

fn news<'a>(s: &Store, a: &'a App) -> Option<El<'a>> {
    let r = a.releases.first().filter(|r| !r.notes.is_empty())?;
    let title = format!("{} {}", tr("Nytt i", "New in"), r.version);
    Some(folded(&title, &r.notes, 400, s.more_news, Message::MoreNews))
}

fn addons<'a>(s: &'a Store, a: &'a App, details: Asked<'a>) -> Option<El<'a>> {
    // They are of no use before the program is there.
    let i = s.state.program(&a.id)?;
    let c = s.catalog.as_ref()?;
    let d = details?.as_ref().ok()?;
    let branch = a.full_ref.rsplit('/').next()?;
    let mut list = widget::list_column();
    let mut any = false;
    for x in c.addons(a).filter(|x| x.remote == i.origin && access::takes(&d.metadata, branch, &x.full_ref)) {
        any = true;
        let busy = s.work.iter().any(|w| w.title == x.name);
        let press = if s.state.has(&x.full_ref).is_some() {
            button::standard(tr("Ta bort", "Remove"))
                .on_press_maybe((!busy).then(|| Message::RemoveAddon(x.full_ref.clone(), x.name.clone())))
        } else {
            button::standard(tr("Installera", "Install"))
                .on_press_maybe((!busy).then(|| Message::InstallAddon(Box::new(x.clone()), a.id.clone())))
        };
        let words = column![one(text::body(x.name.as_str())), soft(short(&x.summary, 140))].width(Length::Fill);
        list = list.add(row![words, press].spacing(12).align_y(Alignment::Center));
    }
    any.then(|| column![text::title3(tr("Tillägg", "Add-ons")), list].spacing(10).into())
}

/// What the program reaches outside its sandbox.
fn reach<'a>(a: &App, d: &Details) -> El<'a> {
    let all = access::read(&d.metadata);
    let mut c = column![text::heading(tr("Vad det kommer åt", "What it can reach"))].spacing(12);
    if all.first().is_none_or(|r| r.reach == Reach::Little) {
        c = c.push(line_of(
            colored("object-select-symbolic", 16, |t| t.cosmic().success_text_color().into()),
            tr("Inte dina filer", "Not your files").into(),
            tr("Det får bara dem som du själv väljer.", "It only gets those that you choose yourself.").into(),
        ));
    }
    for r in all {
        let mark = match r.reach {
            Reach::Wide => colored("dialog-warning-symbolic", 16, |t| t.cosmic().warning_text_color().into()),
            Reach::Some => colored("dialog-information-symbolic", 16, |t| t.cosmic().accent_text_color().into()),
            Reach::Little => colored("object-select-symbolic", 16, |t| t.cosmic().success_text_color().into()),
        };
        c = c.push(line_of(mark, r.what, r.why));
    }
    let question = if sv() {
        format!("Är programmet {} ({}) från {} säkert att installera? Vad kommer det åt, och finns det något som passar bättre?", a.name, a.id, a.remote)
    } else {
        format!("Is the program {} ({}) from {} safe to install? What can it reach, and is there something that fits better?", a.name, a.id, a.remote)
    };
    card(c.push(button::standard(tr("Fråga agenten", "Ask the agent")).on_press(Message::Ask(question))))
}

fn line_of<'a>(mark: El<'a>, title: String, below: String) -> El<'a> {
    let mut words = column![text::body(title)].width(Length::Fill);
    if !below.is_empty() {
        words = words.push(soft(below));
    }
    row![container(mark).padding([3, 0]), words].spacing(12).into()
}

/// Licence, source and links.
fn more<'a>(a: &'a App) -> El<'a> {
    let pair = |k: &'a str, v: &'a str| -> El<'a> {
        row![soft(k), text::caption(v).width(Length::Fill).align_x(Alignment::End)].spacing(16).into()
    };
    let mut c = column![text::heading(tr("Mer", "More"))].spacing(8);
    if !a.license.is_empty() {
        // The address of a closed licence says nothing here.
        let l = a.license.split('=').next().unwrap_or("").trim_start_matches("LicenseRef-");
        c = c.push(pair(tr("Licens", "Licence"), l));
    }
    c = c.push(pair(tr("Källa", "Source"), &a.remote)).push(pair("Id", &a.id));
    let mut links = Vec::new();
    for (kind, url) in &a.links {
        let label = match kind {
            Link::Home => tr("Webbplats", "Website"),
            Link::Help => tr("Hjälp", "Help"),
            Link::Bugs => tr("Rapportera fel", "Report a problem"),
            Link::Code => tr("Källkod", "Source code"),
            Link::Donate => tr("Ge ett bidrag", "Donate"),
            Link::Translate => tr("Översätt", "Translate"),
        };
        links.push(chip(label, false, Message::Browse(url.clone())));
    }
    if !links.is_empty() {
        c = c.push(space::vertical().height(4)).push(flex_row(links).row_spacing(8).column_spacing(8));
    }
    card(c)
}

// --- what is installed ------------------------------------------------------------

fn installed(s: &Store) -> El<'_> {
    let all = programs(&s.state.installed);
    let total: u64 = s.state.installed.iter().map(|i| i.size).sum();
    let below = format!("{} · {} {}", how_many(all.len()), size(total), tr("med allt de delar", "with all they share"));
    let head = column![text::title2(tr("Installerade", "Installed")), soft(below)].spacing(2);
    if all.is_empty() && s.loaded {
        let go = button::suggested(tr("Utforska", "Explore")).on_press(Message::Go(Page::Explore));
        return message(
            tr("Inga program än", "No programs yet"),
            tr("Program som du installerar här visas på den här sidan. Systemets egna program sköts av lpkg.",
               "Programs that you install here are shown on this page. The system's own programs are managed by lpkg."),
            Some(go.into()),
        );
    }
    let mut c = column![head].spacing(16);
    let mut list = widget::list_column();
    for i in all {
        list = list.add(installed_line(s, i));
    }
    c = c.push(list);
    if s.unused.0 > 0 {
        let below = if sv() {
            format!("{} st som inget program behöver, {}", s.unused.0, size(s.unused.1))
        } else {
            format!("{} that no program needs, {}", s.unused.0, size(s.unused.1))
        };
        let words = column![text::heading(tr("Oanvända delar", "Unused parts")), soft(below)].width(Length::Fill);
        let clean = button::standard(tr("Ta bort", "Remove")).on_press(Message::Clean);
        c = c.push(card(row![words, clean].spacing(16).align_y(Alignment::Center)));
    }
    c.into()
}

fn installed_line<'a>(s: &'a Store, i: &'a Installed) -> El<'a> {
    let a = s.app(&i.id, Some(&i.origin));
    let name = a.map_or(i.name.as_str(), |a| a.name.as_str());
    let mut below = Vec::new();
    if !i.version.is_empty() {
        below.push(i.version.clone());
    }
    below.push(size(i.size));
    if i.origin != "flathub" {
        below.push(i.origin.clone());
    }
    if i.user {
        below.push(tr("bara för dig", "only for you").into());
    }
    let words = column![one(text::heading(name)), soft_one(below.join(" · "))].width(Length::Fill);
    let info = row![app_icon(s, a, &i.id, 44.0, dark()), words].spacing(14).align_y(Alignment::Center);
    let info = button::custom(info)
        .padding(2)
        .width(Length::Fill)
        .class(bare())
        .on_press(Message::Go(Page::Program(i.id.clone(), Some(i.origin.clone()))));
    let mut line = row![info].spacing(8).align_y(Alignment::Center);
    if s.working(&i.id).is_some() {
        return line.push(soft(tr("Arbetar…", "Working…"))).into();
    }
    if !a.is_some_and(|a| a.applet) {
        line = line.push(button::standard(tr("Öppna", "Open")).on_press(Message::Launch(i.id.clone())));
    }
    line.push(
        button::icon(icon::from_name("edit-delete-symbolic"))
            .tooltip(tr("Avinstallera", "Uninstall"))
            .on_press(Message::AskRemove(i.id.clone())),
    )
    .into()
}

// --- updates ----------------------------------------------------------------------

fn updates(s: &Store) -> El<'_> {
    let all: Vec<&Update> = waiting(s).collect();
    let bytes: u64 = all.iter().map(|u| u.download).sum();
    let busy = s.checking || s.refreshing;
    let below = match (&s.updates, busy) {
        (_, true) => tr("Söker efter uppdateringar…", "Looking for updates…").to_string(),
        (Some(Err(e)), _) => e.clone(),
        (Some(Ok(u)), _) if u.is_empty() => String::new(),
        (Some(Ok(_)), _) => format!("{} {}", size(bytes), tr("att hämta", "to fetch")),
        (None, _) => String::new(),
    };
    let updating = s.work.iter().any(|w| matches!(w.job, crate::flatpak::Job::Update(_)));
    let mut head = row![column![text::title2(tr("Uppdateringar", "Updates")), soft(below)].spacing(2).width(Length::Fill)]
        .spacing(8)
        .align_y(Alignment::Center)
        .push(button::standard(tr("Sök igen", "Look again")).on_press_maybe((!busy).then_some(Message::CheckUpdates)));
    if !all.is_empty() {
        head = head.push(
            button::suggested(tr("Uppdatera allt", "Update everything"))
                .on_press_maybe((!updating).then(|| Message::Update(Vec::new()))),
        );
    }
    let mut c = column![head].spacing(16);
    if let Some(v) = &s.state.nvidia {
        let words = column![
            text::heading(tr("Grafikkortets drivrutin saknas i programmen", "The programs lack the graphics card's driver")),
            soft(if sv() {
                format!("Systemet har NVIDIA {v}. Tills programmen har samma version kan de inte använda kortet.")
            } else {
                format!("The system has NVIDIA {v}. Until the programs have the same version they cannot use the card.")
            }),
        ]
        .width(Length::Fill);
        let get = button::suggested(tr("Hämta", "Fetch")).on_press(Message::Nvidia(v.clone()));
        c = c.push(card(row![words, get].spacing(16).align_y(Alignment::Center)));
    }
    if all.is_empty() && !busy && matches!(s.updates, Some(Ok(_))) {
        let mark = colored("object-select-symbolic", 48, |t| t.cosmic().success_text_color().into());
        let words = text::title3(tr("Programmen är uppdaterade", "The programs are up to date"));
        c = c.push(
            container(column![mark, words].spacing(14).align_x(Alignment::Center)).center_x(Length::Fill).padding([56, 0]),
        );
    }
    let apps: Vec<&&Update> = all.iter().filter(|u| u.app).collect();
    if !apps.is_empty() {
        let mut list = widget::list_column();
        for u in apps {
            list = list.add(update_line(s, u));
        }
        c = c.push(list);
    }
    let shared: Vec<&&Update> = all.iter().filter(|u| !u.app).collect();
    if !shared.is_empty() {
        let bytes = shared.iter().map(|u| u.download).sum();
        let words = column![
            text::heading(tr("Delar som programmen har gemensamt", "Parts that the programs share")),
            soft(format!("{} {} · {}", shared.len(), tr("st", "in all"), size(bytes))),
        ]
        .width(Length::Fill);
        let refs = shared.iter().map(|u| u.full_ref.clone()).collect();
        let press = button::standard(tr("Uppdatera", "Update")).on_press_maybe((!updating).then_some(Message::Update(refs)));
        c = c.push(card(row![words, press].spacing(16).align_y(Alignment::Center)));
    }
    c.push(ask_card(
        tr("Systemet självt", "The system itself"),
        tr("Kärnan, skrivbordet och resten uppdateras med lpkg, inte här.",
           "The kernel, the desktop and the rest are updated with lpkg, not here."),
        tr("Finns det uppdateringar till systemet, och är någon av dem viktig för säkerheten? Installera inget än.",
           "Are there updates to the system, and is any of them important for security? Do not install anything yet.").into(),
    ))
    .into()
}

fn update_line<'a>(s: &'a Store, u: &'a Update) -> El<'a> {
    let a = s.app(&u.id, None);
    let mut below = size(u.download);
    let mut what = None;
    if let Some(r) = a.and_then(|a| a.releases.first()) {
        below = format!("{} · {below}", r.version);
        what = r.notes.iter().find_map(|p| match p {
            Para::Text(t) | Para::Item(t) => Some(t.as_str()),
            Para::Heading(_) => None,
        });
    }
    let name = a.map_or(u.name.as_str(), |a| a.name.as_str());
    let mut words = column![one(text::heading(name)), soft_one(below)].width(Length::Fill);
    if let Some(t) = what {
        words = words.push(text::body(short(t, 160)));
    }
    let info = button::custom(row![app_icon(s, a, &u.id, 44.0, dark()), words].spacing(14).align_y(Alignment::Center))
        .padding(2)
        .width(Length::Fill)
        .class(bare())
        .on_press(Message::Go(Page::Program(u.id.clone(), None)));
    let busy = s.work.iter().any(|w| matches!(&w.job, crate::flatpak::Job::Update(r) if r.iter().any(|r| r.0 == u.full_ref)));
    let press: El = if busy {
        soft(tr("Uppdaterar…", "Updating…"))
    } else {
        button::standard(tr("Uppdatera", "Update")).on_press(Message::Update(vec![u.full_ref.clone()])).into()
    };
    row![info, press].spacing(8).align_y(Alignment::Center).into()
}

// --- questions and sources --------------------------------------------------------

pub fn question(q: &Question) -> El<'_> {
    let no = button::standard(tr("Avbryt", "Cancel")).on_press(Message::No);
    let yes = |label: &'static str| button::suggested(label).on_press(Message::Yes);
    let danger = |label: &'static str| button::destructive(label).on_press(Message::Yes);
    let d = widget::dialog();
    match q {
        Question::Remove { title, has_data, data, .. } => {
            let mut d = d
                .title(format!("{} {title}?", tr("Avinstallera", "Uninstall")))
                .body(tr("Du kan installera det igen när du vill.", "You can install it again whenever you like."))
                .primary_action(danger(tr("Avinstallera", "Uninstall")))
                .secondary_action(no);
            if *has_data {
                d = d.control(
                    widget::checkbox(*data)
                        .label(tr("Ta också bort programmets inställningar och sparade filer",
                                  "Also delete the program's settings and saved files"))
                        .on_toggle(Message::RemoveData),
                );
            }
            d.into()
        }
        Question::Open(Opened::Program { title, id, url, .. }) => d
            .title(format!("{} {title}?", tr("Installera", "Install")))
            .body(if sv() {
                format!("{id} kommer från {url}, som också läggs till som källa för uppdateringar. Installera det bara om du litar på avsändaren.")
            } else {
                format!("{id} comes from {url}, which is also added as a source for updates. Only install it if you trust who made it.")
            })
            .primary_action(yes(tr("Installera", "Install")))
            .secondary_action(no)
            .into(),
        Question::Open(Opened::Repo { title, url, .. }) => d
            .title(format!("{} {title}?", tr("Lägg till källan", "Add the source")))
            .body(if sv() {
                format!("Program och uppdateringar kan sedan hämtas från {url}. Lägg bara till den om du litar på den som har den.")
            } else {
                format!("Programs and updates can then be fetched from {url}. Only add it if you trust who runs it.")
            })
            .primary_action(yes(tr("Lägg till", "Add")))
            .secondary_action(no)
            .into(),
        Question::AddApplets => d
            .title(tr("Lägg till COSMIC:s källa?", "Add COSMIC's source?"))
            .body(tr("Appletar och uppdateringar till dem kan sedan hämtas från apt.pop-os.org, som drivs av System76.",
                     "Applets and their updates can then be fetched from apt.pop-os.org, which System76 runs."))
            .primary_action(yes(tr("Lägg till", "Add")))
            .secondary_action(no)
            .into(),
        Question::RemoveRepo { title, .. } => d
            .title(format!("{} {title}?", tr("Ta bort källan", "Remove the source")))
            .body(tr("Dess program visas inte längre här.", "Its programs are no longer shown here."))
            .primary_action(danger(tr("Ta bort", "Remove")))
            .secondary_action(no)
            .into(),
        Question::Close => d
            .title(tr("Avbryta och stänga?", "Cancel and close?"))
            .body(tr("Något håller på att installeras eller tas bort. Det som är klart påverkas inte.",
                     "Something is being installed or removed. What is finished is not affected."))
            .primary_action(danger(tr("Avbryt och stäng", "Cancel and close")))
            .secondary_action(button::standard(tr("Fortsätt", "Continue")).on_press(Message::No))
            .into(),
    }
}

pub fn sources(s: &Store) -> El<'_> {
    let mut c = column![text::body(tr("Härifrån kommer programmen i butiken.", "The programs in the store come from here."))]
        .spacing(16);
    let mut list = widget::list_column();
    for r in &s.state.repos {
        let n = s.catalog.as_ref().map_or(0, |c| c.apps.iter().filter(|a| a.remote == r.name).count());
        let mut below = how_many(n);
        if r.user {
            below = format!("{below} · {}", tr("bara för dig", "only for you"));
        }
        let words = column![text::heading(r.title.as_str()), soft_one(r.url.as_str()), soft(below)].width(Length::Fill);
        let remove = button::icon(icon::from_name("edit-delete-symbolic"))
            .tooltip(tr("Ta bort källan", "Remove the source"))
            .on_press(Message::AskRemoveRepo(r.name.clone(), r.title.clone(), r.user));
        list = list.add(row![words, remove].spacing(8).align_y(Alignment::Center));
    }
    if !s.state.repos.is_empty() {
        c = c.push(list);
    }
    if !s.state.repos.iter().any(|r| r.name == APPLETS) {
        let words = column![
            text::heading("COSMIC"),
            soft(tr("Appletar till panelen, från System76", "Applets for the panel, from System76")),
        ]
        .width(Length::Fill);
        let add = button::standard(tr("Lägg till", "Add")).on_press(Message::AskApplets);
        c = c.push(card(row![words, add].spacing(12).align_y(Alignment::Center)));
    }
    c.push(soft(tr("Öppna en .flatpakrepo-fil för att lägga till en annan källa.",
                   "Open a .flatpakrepo file to add another source.")))
        .into()
}
