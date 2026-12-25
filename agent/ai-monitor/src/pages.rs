//! What each page shows.

use cosmic::{
    Apply, Element, theme,
    iced::{Alignment, Background, Border, Color, Length, core::text::Wrapping, widget::column, widget::row},
    widget::{self, button, container, icon, segmented_control, settings, space, text, text_input},
};

use crate::{
    app::{Column, Message, Monitor, Page, Question, Row, about_service, real, service_of},
    gpu_mode::{self, Mode},
    graph::{Cores, History, Line, Scale},
    health::{Finding, Severity},
    procs,
    sample::{Battery, Gpu, NetKind, Reading, Snapshot},
    services::{self, Action, Service, State},
    words::{disk, duration, memory, number, percent, rate, sv, tr},
};

pub const SEARCH: &str = "search";
/// Whatever is scrolled on the page; there is only one of them.
pub const PAGE: &str = "page";
const WIDTH: f32 = 960.0;
/// Every line in the list of programs is this high, so that only the
/// visible ones need to be built.
const LINE: f32 = 40.0;
/// Below this the overview has its cards in one column.
const TWO_COLUMNS: f32 = 620.0;

type El<'a> = Element<'a, Message>;

pub fn view(m: &Monitor) -> El<'_> {
    let Some(snap) = &m.snap else {
        return container(text::body(tr("Läser…", "Reading…"))).center(Length::Fill).into();
    };
    // These two have a list with its own scrolling.
    let page: El<'_> = match m.page {
        Page::Programs => programs(m),
        Page::Services => services(m),
        _ => {
            let content = match m.page {
                Page::Health => health(m),
                Page::Cpu => cpu(m, snap),
                Page::Memory => mem(m, snap),
                Page::Gpu => gpu(m, snap),
                Page::Disk => disks(m, snap),
                Page::Network => network(m, snap),
                Page::Heat => heat(snap),
                _ => overview(m, snap),
            };
            widget::scrollable(
                container(container(content).max_width(WIDTH).padding([0, 24, 24, 24])).center_x(Length::Fill),
            )
            .id(widget::Id::new(PAGE))
            .height(Length::Fill)
            .into()
        }
    };
    let mut all = column![].spacing(12);
    if let Some(n) = &m.notice {
        let bar = row![
            status_icon(Severity::Problem),
            text::body(n.as_str()).width(Length::Fill),
            button::text(tr("Stäng", "Close")).on_press(Message::CloseNotice),
        ]
        .spacing(12)
        .align_y(Alignment::Center);
        all = all.push(container(container(bar).padding(12).class(theme::Container::Card)).padding([0, 24]));
    }
    all.push(page).height(Length::Fill).into()
}

// --- pieces -------------------------------------------------------------------

fn title(page: Page) -> El<'static> {
    text::title3(page.title()).into()
}

fn soft_style(t: &cosmic::Theme) -> cosmic::iced::widget::text::Style {
    let mut color: Color = t.cosmic().on_bg_component_color().into();
    color.a *= 0.75;
    cosmic::iced::widget::text::Style { color: Some(color), ..Default::default() }
}

fn soft<'a>(s: impl Into<std::borrow::Cow<'a, str>> + 'a) -> El<'a> {
    text::caption(s).class(theme::Text::Custom(soft_style)).into()
}

/// The same on one line, cut where it does not fit.
fn soft_line(s: &str) -> El<'_> {
    text::caption(s).class(theme::Text::Custom(soft_style)).wrapping(Wrapping::None).into()
}

/// The state is always written beside it as well: never the colour alone.
fn colored_icon(name: &'static str, color: fn(&cosmic::Theme) -> Color) -> El<'static> {
    icon::from_name(name)
        .symbolic(true)
        .size(16)
        .icon()
        .class(theme::Svg::Custom(std::rc::Rc::new(move |t| widget::svg::Style { color: Some(color(t)) })))
        .into()
}

fn status_icon(s: Severity) -> El<'static> {
    match s {
        Severity::Problem => colored_icon("dialog-error-symbolic", |t| t.cosmic().destructive_text_color().into()),
        Severity::Warning => colored_icon("dialog-warning-symbolic", |t| t.cosmic().warning_text_color().into()),
        Severity::Info => colored_icon("dialog-information-symbolic", |t| t.cosmic().on_bg_component_color().into()),
    }
}

fn ok_icon() -> El<'static> {
    colored_icon("emblem-ok-symbolic", |t| t.cosmic().success_text_color().into())
}

fn card<'a>(content: impl Into<El<'a>>) -> El<'a> {
    container(content).padding(16).width(Length::Fill).class(theme::Container::Card).into()
}

fn line(history: &History, scale: Scale) -> El<'_> {
    widget::canvas(Line { history, scale, small: false }).width(Length::Fill).height(180).into()
}

fn meter(value: f32) -> El<'static> {
    const ALL: u16 = 1000;
    let part = ((value * 10.0).round() as i32).clamp(0, i32::from(ALL)) as u16;
    let fill = |color: fn(&cosmic::Theme) -> Color| {
        theme::Container::custom(move |t| container::Style {
            background: Some(Background::Color(color(t))),
            border: Border { radius: 4.0.into(), ..Default::default() },
            ..Default::default()
        })
    };
    let bar = |part: u16| space::horizontal().width(Length::FillPortion(part)).height(8);
    let mut full = row![];
    if part > 0 {
        full = full.push(container(space::horizontal().width(Length::Fill).height(8))
            .width(Length::FillPortion(part))
            .class(fill(|t| t.cosmic().accent_color().into())));
    }
    if part < ALL {
        full = full.push(bar(ALL - part));
    }
    container(full).width(Length::Fill).class(fill(|t| {
        let ink: Color = t.cosmic().on_bg_component_color().into();
        Color { a: ink.a * 0.12, ..ink }
    })).into()
}

/// A drawing with its name and the value now.
fn chart<'a>(name: &'a str, now: String, drawing: El<'a>) -> El<'a> {
    card(column![
        row![text::heading(name).width(Length::Fill), text::heading(now)].spacing(12),
        drawing,
    ].spacing(8))
}

fn facts<'a>(name: &'a str, list: Vec<(String, String)>) -> El<'a> {
    let mut s = settings::section();
    if !name.is_empty() {
        s = s.title(name);
    }
    for (label, value) in list {
        s = s.add(settings::item(label, text::body(value)));
    }
    s.into()
}

fn fact(label: &str, value: String) -> (String, String) {
    (label.to_string(), value)
}

fn ask_button<'a>(question: String) -> El<'a> {
    button::standard(tr("Fråga agenten", "Ask the agent")).on_press(Message::Ask(question)).into()
}

fn degrees(c: f32) -> String {
    format!("{} °C", number(f64::from(c), 0))
}

fn watts(w: f32) -> String {
    format!("{} W", number(f64::from(w), 1))
}

// --- overview -------------------------------------------------------------------

fn overview<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let small = |h: &'a History, scale| -> El<'a> {
        widget::canvas(Line { history: h, scale, small: true }).width(Length::Fill).height(48).into()
    };
    let busiest = |by: fn(&procs::Group) -> f64| {
        m.groups.iter().max_by(|a, b| by(a).total_cmp(&by(b))).map(|g| g.title.clone())
    };
    let most = |name: Option<String>| {
        name.map_or(String::new(), |n| format!("{} {n}", tr("Mest:", "Most:")))
    };
    let mut cpu_note = vec![most(busiest(|g| f64::from(g.cpu)))];
    cpu_note.extend(s.cpu.temp.map(degrees));

    let mut cards: Vec<(Page, String, String, El<'a>)> = vec![
        (Page::Cpu, percent(s.cpu.total), cpu_note.join("  ·  "), small(&m.hist.cpu, Scale::Percent)),
        (Page::Memory, memory(s.mem.used()),
         format!("{} {}  ·  {}", tr("av", "of"), memory(s.mem.total), most(busiest(|g| g.mem as f64))),
         small(&m.hist.mem, Scale::Percent)),
    ];
    // The card that draws the desktop is the one with figures.
    if let Some(g) = s.gpus.iter().find(|g| g.usage.is_some()).or(s.gpus.first()) {
        let others: Vec<String> = s.gpus.iter().map(gpu_state).collect();
        cards.push((Page::Gpu, g.usage.map_or_else(|| tr("Vilar", "Asleep").into(), percent),
                    others.join("  ·  "), small(m.hist.gpus.get(&g.slot).unwrap_or(&m.hist.swap), Scale::Percent)));
    }
    if let Some(root) = s.mounts.iter().find(|d| d.path == "/").or(s.mounts.first()) {
        let used = root.size.saturating_sub(root.free) as f32 / root.size as f32 * 100.0;
        let busy = s.disks.iter().fold((0.0, 0.0), |a, d| (a.0 + d.read, a.1 + d.write));
        cards.push((Page::Disk, format!("{} {}", disk(root.free), tr("ledigt", "free")),
                    format!("{} {}  ·  {} {}", tr("läser", "reading"), rate(busy.0), tr("skriver", "writing"), rate(busy.1)),
                    container(meter(used)).height(48).align_y(Alignment::Center).into()));
    }
    let (rx, tx) = real(s).fold((0.0, 0.0), |a, n| (a.0 + n.rx, a.1 + n.tx));
    cards.push((Page::Network, format!("{} {}", tr("ned", "down"), rate(rx)),
                format!("{} {}", tr("upp", "up"), rate(tx)), small(&m.hist.rx, Scale::Rate)));
    if let Some(b) = s.batteries.first() {
        cards.push((Page::Heat, percent(b.percent as f32), battery_state(b, s.on_ac),
                    container(meter(b.percent as f32)).height(48).align_y(Alignment::Center).into()));
    } else if let Some(t) = hottest(s) {
        cards.push((Page::Heat, degrees(t.1), t.0, space::vertical().height(48).into()));
    }

    let wide = m.width() >= TWO_COLUMNS;
    let mut grid = column![].spacing(12);
    let mut left = cards.into_iter().map(overview_card);
    while let Some(first) = left.next() {
        let mut r = row![first].spacing(12);
        if wide {
            r = r.push(left.next().unwrap_or_else(|| space::horizontal().width(Length::Fill).into()));
        }
        grid = grid.push(r);
    }
    column![
        title(Page::Overview),
        summary(m),
        grid,
        soft(format!("{} {}", tr("Datorn har varit igång i", "The computer has been on for"), duration(s.uptime))),
    ]
    .spacing(16)
    .into()
}

const CARD: f32 = 164.0;

fn overview_card(card: (Page, String, String, El<'_>)) -> El<'_> {
    let (page, value, note, drawing) = card;
    let content = column![
        row![page.icon(), text::body(page.title())].spacing(8).align_y(Alignment::Center),
        text::title4(value),
        drawing,
        soft(note),
    ]
    .spacing(6);
    button::custom(content)
        .padding(16)
        .width(Length::Fill)
        .height(CARD)
        .class(card_button())
        .on_press(Message::Go(page))
        .into()
}

/// A card that is also a button: a page is one press away.
fn card_button() -> theme::Button {
    fn style(t: &cosmic::Theme, focused: bool, background: Color) -> button::Style {
        let c = t.cosmic();
        button::Style {
            background: Some(Background::Color(background)),
            text_color: Some(c.on_bg_component_color().into()),
            icon_color: Some(c.on_bg_component_color().into()),
            border_radius: c.corner_radii.radius_s.into(),
            outline_width: if focused { 2.0 } else { 0.0 },
            outline_color: c.accent_color().into(),
            ..button::Style::new()
        }
    }
    let component = |t: &cosmic::Theme| t.cosmic().background(t.transparent).component.clone();
    theme::Button::Custom {
        active: Box::new(move |f, t| style(t, f, component(t).base.into())),
        disabled: Box::new(move |t| style(t, false, component(t).base.into())),
        hovered: Box::new(move |f, t| style(t, f, component(t).hover.into())),
        pressed: Box::new(move |f, t| style(t, f, component(t).pressed.into())),
    }
}

/// What the health check found, in one line.
fn summary(m: &Monitor) -> El<'_> {
    let urgent: Vec<&Finding> = m.report.iter().flat_map(|r| r.urgent()).collect();
    let (mark, head, below): (El<'_>, String, String) = match (&m.report, urgent.first()) {
        (None, _) => (
            status_icon(Severity::Info),
            tr("Ingen hälsokoll än", "No health check yet").into(),
            tr("Den körs varje timme (ai-health.timer).", "It runs every hour (ai-health.timer).").into(),
        ),
        (Some(r), _) if r.stale => (
            status_icon(Severity::Warning),
            tr("Hälsokollen har slutat köras", "The health check has stopped running").into(),
            checked(r.age),
        ),
        (Some(r), None) => (ok_icon(), tr("Allt ser bra ut", "Everything looks good").into(), checked(r.age)),
        (Some(_), Some(first)) => (
            status_icon(first.severity),
            match urgent.len() {
                1 => tr("En sak att titta på", "One thing to look at").into(),
                n if sv() => format!("{n} saker att titta på"),
                n => format!("{n} things to look at"),
            },
            urgent.iter().take(3).map(|f| f.title.as_str()).collect::<Vec<_>>().join("  ·  "),
        ),
    };
    card(
        row![
            mark,
            column![text::heading(head), soft(below)].spacing(2).width(Length::Fill),
            button::standard(tr("Visa", "Show")).on_press(Message::Go(Page::Health)),
        ]
        .spacing(12)
        .align_y(Alignment::Center),
    )
}

fn checked(age: u64) -> String {
    let ago = duration(age);
    if sv() { format!("Kontrollerat för {ago} sedan") } else { format!("Checked {ago} ago") }
}

// --- health -------------------------------------------------------------------

fn health(m: &Monitor) -> El<'_> {
    let now = button::standard(if m.acting { tr("Kontrollerar…", "Checking…") } else { tr("Kontrollera nu", "Check now") })
        .on_press_maybe((!m.acting).then_some(Message::CheckHealth));
    let mut page = column![
        row![text::title3(Page::Health.title()).width(Length::Fill), now].align_y(Alignment::Center),
    ]
    .spacing(12);
    let Some(r) = &m.report else {
        return page
            .push(text::body(tr(
                "Det finns ingen rapport än. Hälsokollen körs varje timme av ai-health.timer, som system/install-agent.sh sätter igång.",
                "There is no report yet. The health check runs every hour from ai-health.timer, which system/install-agent.sh turns on.",
            )))
            .into();
    };
    page = page.push(soft(checked(r.age)));
    if r.stale {
        page = page.push(card(row![
            status_icon(Severity::Warning),
            text::body(tr(
                "Rapporten är gammal: ai-health.timer verkar inte vara igång.",
                "The report is old: ai-health.timer does not seem to be running.",
            )),
        ].spacing(12)));
    }
    if r.findings.is_empty() {
        page = page.push(card(row![ok_icon(), text::body(tr("Inget att titta på.", "Nothing to look at."))].spacing(12)));
    }
    for f in &r.findings {
        let word = match f.severity {
            Severity::Problem => tr("Problem", "Problem"),
            Severity::Warning => tr("Varning", "Warning"),
            Severity::Info => tr("Bra att veta", "Good to know"),
        };
        let mut words = column![soft(word), text::heading(f.title.as_str())].spacing(2).width(Length::Fill);
        if !f.detail.is_empty() {
            words = words.push(text::body(f.detail.as_str()));
        }
        let mut r = row![status_icon(f.severity), words].spacing(12).align_y(Alignment::Center);
        if !f.ask.is_empty() {
            r = r.push(ask_button(f.ask.clone()));
        }
        page = page.push(card(r));
    }
    for e in &r.errors {
        page = page.push(soft(format!("{} {e}", tr("En kontroll kunde inte köras:", "A check could not run:"))));
    }
    page.into()
}

// --- programs -------------------------------------------------------------------

fn programs(m: &Monitor) -> El<'_> {
    let tools = row![
        container(segmented_control::horizontal(&m.view).on_activate(Message::View)).width(260),
        text_input::search_input(tr("Sök", "Search"), m.search.as_str())
            .id(widget::Id::new(SEARCH))
            .on_input(Message::Search)
            .width(Length::Fill)
            .apply(|i| if m.search.is_empty() { i } else { i.on_clear(Message::Search(String::new())) }),
    ]
    .spacing(12)
    .align_y(Alignment::Center);

    let narrow = m.width() < TWO_COLUMNS;
    let head = |name: &'static str, column: Column, width: Length| -> El<'_> {
        let mut label = row![text::caption_heading(name)].spacing(4).align_y(Alignment::Center);
        if m.sort.0 == column {
            label = label.push(
                icon::from_name(if m.sort.1 { "pan-down-symbolic" } else { "pan-up-symbolic" }).size(12),
            );
        }
        let align = if column == Column::Name { Alignment::Start } else { Alignment::End };
        button::custom(container(label).width(Length::Fill).align_x(align))
            .padding([4, 8])
            .width(width)
            .class(theme::Button::Text)
            .on_press(Message::Sort(column))
            .into()
    };
    let number_name = if m.single() { "PID" } else { tr("Antal", "Count") };
    let mut heads = row![head(tr("Namn", "Name"), Column::Name, Length::Fill)];
    if !narrow {
        heads = heads.push(head(number_name, Column::Number, Length::Fixed(NUMBER)));
    }
    heads = heads
        .push(head(tr("Processor", "Processor"), Column::Cpu, Length::Fixed(NUMBER)))
        .push(head(tr("Minne", "Memory"), Column::Memory, Length::Fixed(NUMBER)));
    if !narrow {
        heads = heads.push(head("Disk", Column::Disk, Length::Fixed(NUMBER)));
    }

    // Only the lines in sight, and a few above and below for the scrolling.
    let (from, to) = in_sight(m.rows.len(), m.scroll);
    let mut lines = column![space::vertical().height(from as f32 * LINE)];
    for r in &m.rows[from..to] {
        lines = lines.push(program_line(r, m.picked.as_ref() == Some(&r.key), narrow));
    }
    lines = lines.push(space::vertical().height((m.rows.len() - to) as f32 * LINE));
    let list: El<'_> = if m.rows.is_empty() {
        container(text::body(tr("Inget hittades.", "Nothing was found."))).padding(16).height(Length::Fill).into()
    } else {
        widget::scrollable(container(lines).padding([0, 12, 0, 0]))
            .id(widget::Id::new(PAGE))
            .on_scroll(|v| Message::Scrolled(v.absolute_offset().y, v.bounds().height))
            .height(Length::Fill)
            .into()
    };
    let mut page = column![title(Page::Programs), tools, container(heads).padding([0, 12, 0, 0]), list]
        .spacing(8)
        .padding([0, 24, 16, 24]);
    if let Some(details) = program_details(m) {
        page = page.push(details);
    }
    container(page.max_width(WIDTH)).center_x(Length::Fill).height(Length::Fill).into()
}

const NUMBER: f32 = 104.0;

fn in_sight(count: usize, (at, height): (f32, f32)) -> (usize, usize) {
    let shown = (height / LINE).ceil() as usize + 8;
    let from = ((at / LINE) as usize).saturating_sub(4).min(count.saturating_sub(shown));
    (from, (from + shown).min(count))
}

fn program_line(r: &Row, picked: bool, narrow: bool) -> El<'_> {
    let cell = |s: String| container(text::body(s).wrapping(Wrapping::None)).width(NUMBER).padding([0, 8]).align_x(Alignment::End);
    let mut name = row![].spacing(8).align_y(Alignment::Center);
    if let Some(i) = &r.icon {
        name = name.push(icon::from_name(i.as_str()).size(20));
    }
    name = name.push(text::body(r.title.as_str()).wrapping(Wrapping::None));
    if !narrow {
        name = name.push(soft_line(r.note.as_str()));
    }
    let mut line = row![container(name).width(Length::Fill).padding([0, 8]).clip(true)].align_y(Alignment::Center);
    if !narrow {
        line = line.push(cell(r.number.to_string()));
    }
    line = line
        .push(cell(format!("{} %", number(f64::from(r.cpu), 1))))
        .push(cell(memory(r.mem)));
    if !narrow {
        // Another user's reading and writing is not shown to us.
        line = line.push(cell(r.disk.map_or_else(|| "–".into(), |d| if d < 1.0 { "0".into() } else { rate(d) })));
    }
    button::custom(container(line).center_y(Length::Fill))
        .padding(0)
        .width(Length::Fill)
        .height(LINE)
        .class(theme::Button::ListItem([4.0; 4]))
        .selected(picked)
        .on_press(Message::Pick(r.key.clone()))
        .into()
}

fn program_details(m: &Monitor) -> Option<El<'_>> {
    let (name, members, mine) = m.target()?;
    let mut words = column![text::heading(name.clone())].spacing(2).width(Length::Fill);
    let mut buttons = row![].spacing(8).align_y(Alignment::Center);
    let group = m.groups.iter().find(|g| Some(&g.key) == m.picked.as_ref());
    if let Some(p) = m.process() {
        let age = procs::age(p.start, m.snap.as_ref().map_or(0, |s| s.uptime));
        let run = if sv() { format!("{}  ·  igång i {}", p.user, duration(age)) } else { format!("{}  ·  running for {}", p.user, duration(age)) };
        words = words.push(soft(run));
        // Cut, not wrapped: a browser's command line fills a page.
        let command: String = procs::command(p.pid).chars().take(160).collect();
        if !command.is_empty() {
            words = words.push(soft(command));
        }
    } else {
        let n = members.len();
        words = words.push(soft(match n {
            1 => tr("En process", "One process").to_string(),
            n if sv() => format!("{n} processer"),
            n => format!("{n} processes"),
        }));
    }
    if let Some((service, user)) = group.and_then(service_of) {
        // A service is stopped as one, or systemd just starts it again.
        buttons = buttons.push(
            button::standard(tr("Visa tjänsten", "Show the service")).on_press(Message::ShowService(service, user)),
        );
    } else if mine {
        buttons = buttons
            .push(button::standard(tr("Avsluta", "End")).on_press(Message::End(false)))
            .push(button::text(tr("Tvinga", "Force")).on_press(Message::End(true)));
    } else {
        words = words.push(soft(tr(
            "Körs av en annan användare och kan inte avslutas härifrån.",
            "Runs as another user and cannot be ended from here.",
        )));
    }
    if let Some(q) = m.about() {
        buttons = buttons.push(ask_button(q));
    }
    Some(details(m, words.into(), buttons.into()))
}

/// The bar below a list, about the picked line.
fn details<'a>(m: &Monitor, words: El<'a>, buttons: El<'a>) -> El<'a> {
    if m.width() < TWO_COLUMNS {
        card(column![words, buttons].spacing(12))
    } else {
        card(row![words, buttons].spacing(12).align_y(Alignment::Center))
    }
}

pub fn question(q: &Question) -> El<'_> {
    let (title, body, yes) = match q {
        Question::End { title, members, force, session } => {
            let head = match (force, sv()) {
                (false, true) => format!("Avsluta {title}?"),
                (true, true) => format!("Tvinga {title} att avslutas?"),
                (false, false) => format!("End {title}?"),
                (true, false) => format!("Force {title} to end?"),
            };
            let mut body = if *force {
                tr("Programmet får ingen chans att spara. Det du inte har sparat försvinner.",
                   "The program gets no chance to save. What you have not saved is lost.").to_string()
            } else {
                tr("Programmet ombeds avsluta sig. Spara först det du vill behålla.",
                   "The program is asked to end. First save what you want to keep.").to_string()
            };
            if *session {
                body = format!("{} {body}", tr("Det här är en del av skrivbordet: du kan loggas ut.",
                                               "This is part of the desktop: you may be logged out."));
            } else if members.len() > 1 {
                let n = members.len();
                body = if sv() { format!("{body} Det gäller {n} processer.") } else { format!("{body} It has {n} processes.") };
            }
            (head, body, if *force { tr("Tvinga", "Force") } else { tr("Avsluta", "End") })
        }
        Question::Service { name, action, .. } => {
            let head = format!("{} {name}?", action.label());
            let body = if services::ends_session(name) {
                tr("Skrivbordet hänger på den här tjänsten: du loggas ut och osparat arbete försvinner.",
                   "The desktop depends on this service: you are logged out and unsaved work is lost.")
            } else if *action == Action::Stop {
                tr("Det som använder tjänsten slutar fungera tills den startas igen. Den startar som vanligt nästa gång datorn startas.",
                   "What uses the service stops working until it is started again. It starts as usual the next time the computer starts.")
            } else {
                tr("Det som använder tjänsten kan avbrytas en kort stund.",
                   "What uses the service may be interrupted for a moment.")
            };
            (head, body.to_string(), action.label())
        }
        Question::Graphics(mode) => (
            if sv() { format!("Byta till {}?", mode.name()) } else { format!("Change to {}?", mode.name()) },
            format!("{} {}", mode.warning(), tr("Läget börjar gälla när datorn har startats om.",
                                                "The mode takes effect when the computer has been restarted.")),
            tr("Byt läge", "Change mode"),
        ),
        Question::Restart => (
            tr("Starta om datorn?", "Restart the computer?").to_string(),
            tr("Alla program avslutas. Spara först det du vill behålla.",
               "Every program is ended. First save what you want to keep.").to_string(),
            tr("Starta om", "Restart"),
        ),
    };
    // Choosing a mode loses nothing yet.
    let yes = if matches!(q, Question::Graphics(_)) { button::suggested(yes) } else { button::destructive(yes) };
    widget::dialog()
        .title(title)
        .body(body)
        .primary_action(yes.on_press(Message::Yes))
        .secondary_action(button::standard(tr("Avbryt", "Cancel")).on_press(Message::No))
        .into()
}

// --- services -------------------------------------------------------------------

fn services(m: &Monitor) -> El<'_> {
    let tools = row![
        container(segmented_control::horizontal(&m.scope).on_activate(Message::Scope)).width(260),
        space::horizontal().width(Length::Fill),
        text::body(tr("Visa avstängda", "Show those that are off")),
        widget::toggler(m.show_off).on_toggle(Message::ShowOff),
    ]
    .spacing(12)
    .align_y(Alignment::Center);
    let list: El<'_> = match &m.services {
        None => text::body(tr("Läser tjänsterna…", "Reading the services…")).into(),
        Some(Err(e)) => column![
            text::body(tr("Tjänsterna kunde inte läsas:", "The services could not be read:")),
            soft(e.as_str()),
        ]
        .spacing(4)
        .into(),
        Some(Ok(all)) => {
            let mut lines = column![];
            for s in all.iter().filter(|s| m.show_off || s.state != State::Inactive || m.service.as_ref() == Some(&s.name)) {
                lines = lines.push(service_line(m, s));
            }
            widget::scrollable(container(lines).padding([0, 12, 0, 0])).id(widget::Id::new(PAGE)).into()
        }
    };
    let mut page = column![title(Page::Services), tools, container(list).height(Length::Fill)]
        .spacing(12)
        .padding([0, 24, 16, 24]);
    if let Some(s) = m.picked_service() {
        let idle = |a| (!m.acting).then_some(Message::Act(a));
        let mut buttons = row![].spacing(8).align_y(Alignment::Center);
        if m.acting {
            buttons = buttons.push(soft(tr("Väntar på systemd…", "Waiting for systemd…")));
        }
        if s.state == State::Inactive || s.state == State::Failed {
            buttons = buttons.push(button::standard(Action::Start.label()).on_press_maybe(idle(Action::Start)));
        } else {
            buttons = buttons
                .push(button::standard(Action::Restart.label()).on_press_maybe(idle(Action::Restart)))
                .push(button::text(Action::Stop.label()).on_press_maybe(idle(Action::Stop)));
        }
        buttons = buttons
            .push(button::text(tr("Logg", "Log")).on_press(Message::OpenLog))
            .push(ask_button(about_service(s, m.user_scope())));
        let words = column![text::heading(s.name.as_str()), soft(s.description.as_str())].spacing(2).width(Length::Fill);
        page = page.push(details(m, words.into(), buttons.into()));
    }
    container(page.max_width(WIDTH)).center_x(Length::Fill).height(Length::Fill).into()
}

fn service_line<'a>(m: &'a Monitor, s: &'a Service) -> El<'a> {
    let mark = match s.state {
        State::Failed => status_icon(Severity::Problem),
        State::Changing => status_icon(Severity::Info),
        State::Active => ok_icon(),
        State::Inactive => space::horizontal().width(16).into(),
    };
    let key = format!("{}:{}", if m.user_scope() { "user" } else { "system" }, s.name);
    let used = m.groups.iter().find(|g| g.key == key);
    // "active (exited)" is a job that is done, not something running.
    let state = if s.state == State::Active && s.sub == "exited" { tr("Klar", "Done") } else { s.state.label() };
    let mut line = row![
        mark,
        column![
            text::body(s.name.trim_end_matches(".service")).wrapping(Wrapping::None),
            soft_line(s.description.as_str()),
        ]
        .width(Length::Fill)
        .clip(true),
    ]
    .spacing(12)
    .align_y(Alignment::Center);
    if m.width() >= TWO_COLUMNS {
        line = line.push(container(soft(used.map_or(String::new(), |g| memory(g.mem)))).width(80).align_x(Alignment::End));
    }
    line = line.push(container(text::body(state)).width(96).align_x(Alignment::End));
    button::custom(line)
        .padding([6, 12])
        .width(Length::Fill)
        .class(theme::Button::ListItem([4.0; 4]))
        .selected(m.service.as_ref() == Some(&s.name))
        .on_press(Message::PickService(s.name.clone()))
        .into()
}

pub fn log(answer: Option<&Result<String, String>>) -> El<'_> {
    match answer {
        None => text::body(tr("Läser loggen…", "Reading the log…")).into(),
        Some(Err(e)) => text::body(e.as_str()).into(),
        Some(Ok(t)) if t.trim().is_empty() => text::body(tr(
            "Inga rader. Systemets logg kan bara läsas av grupperna systemd-journal, adm och wheel.",
            "No lines. The system's log can only be read by the groups systemd-journal, adm and wheel.",
        ))
        .into(),
        Some(Ok(t)) => text::monotext(t.as_str()).size(12).into(),
    }
}

// --- resources -------------------------------------------------------------------

fn cpu<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let c = &s.cpu;
    let mut list = vec![fact(tr("Modell", "Model"), c.model.clone())];
    list.extend(c.mhz.map(|f| fact(tr("Högsta klockfrekvens just nu", "Highest clock speed right now"),
                                   format!("{} GHz", number(f64::from(f) / 1000.0, 2)))));
    list.extend(c.temp.map(|t| fact(tr("Temperatur", "Temperature"), degrees(t))));
    let load = c.load.map(|l| number(f64::from(l), 2)).join("   ");
    list.push(fact(tr("Belastning senaste 1, 5 och 15 min", "Load, last 1, 5 and 15 min"), load));
    list.push(fact(tr("Processer", "Processes"), s.procs.iter().filter(|p| !p.kernel).count().to_string()));
    column![
        title(Page::Cpu),
        chart(tr("Hela processorn", "The whole processor"), percent(c.total), line(&m.hist.cpu, Scale::Percent)),
        chart(tr("Varje kärna", "Each core"), format!("{}", c.cores.len()),
              widget::canvas(Cores(&c.cores)).width(Length::Fill).height(110).into()),
        facts(tr("Om processorn", "About the processor"), list),
    ]
    .spacing(16)
    .into()
}

fn mem<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let v = &s.mem;
    let mut page = column![
        title(Page::Memory),
        chart(tr("Använt minne", "Memory in use"),
              format!("{} {} {}", memory(v.used()), tr("av", "of"), memory(v.total)), line(&m.hist.mem, Scale::Percent)),
    ]
    .spacing(16);
    if v.swap_total > 0 {
        page = page.push(chart(tr("Växlingsminne", "Swap"),
                               format!("{} {} {}", memory(v.swap_used()), tr("av", "of"), memory(v.swap_total)),
                               line(&m.hist.swap, Scale::Percent)));
    }
    let mut list = vec![
        fact(tr("Ledigt för program", "Available to programs"), memory(v.available)),
        fact(tr("Filer som hålls kvar i minnet", "Files kept in memory"), memory(v.cached)),
    ];
    if let Some((stored, taken)) = v.zram {
        list.push(fact(tr("Komprimerat i minnet (zram)", "Compressed in memory (zram)"),
                       if sv() { format!("{} på {}", memory(stored), memory(taken)) }
                       else { format!("{} in {}", memory(stored), memory(taken)) }));
    }
    if let Some(p) = v.pressure {
        list.push(fact(tr("Tid som program väntat på minne, senaste 10 s", "Time programs waited for memory, last 10 s"),
                       format!("{} %", number(f64::from(p), 1))));
    }
    page.push(facts(tr("Om minnet", "About the memory"), list)).into()
}

fn gpu_state(g: &Gpu) -> String {
    let who = match g.driver.as_str() {
        "nvidia" => "NVIDIA".to_string(),
        "amdgpu" => "AMD".to_string(),
        "i915" | "xe" => "Intel".to_string(),
        _ => g.name.clone(),
    };
    format!("{who} {}", if g.suspended { tr("vilar", "asleep") } else { tr("vaken", "awake") })
}

fn gpu<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let mut page = column![title(Page::Gpu)].spacing(16);
    if let Some(g) = &m.graphics {
        page = page.push(graphics_mode(g, m.acting));
    }
    if s.gpus.is_empty() {
        page = page.push(text::body(tr("Inget grafikkort hittades.", "No graphics card was found.")));
    }
    for g in &s.gpus {
        if g.suspended {
            page = page.push(card(column![
                row![text::heading(g.name.as_str()).width(Length::Fill), text::heading(tr("Vilar", "Asleep"))].spacing(12),
                soft(tr("Kortet sover för att spara ström. Det mäts inte, eftersom en mätning skulle väcka det.",
                        "The card is asleep to save energy. It is not measured, as that would wake it.")),
            ].spacing(8)));
            continue;
        }
        let now = g.usage.map_or_else(|| tr("Vaken", "Awake").to_string(), percent);
        if let (Some(h), Some(_)) = (m.hist.gpus.get(&g.slot), g.usage) {
            page = page.push(chart(g.name.as_str(), now, line(h, Scale::Percent)));
        } else {
            page = page.push(card(column![
                row![text::heading(g.name.as_str()).width(Length::Fill), text::heading(now)].spacing(12),
                soft(tr("Drivrutinen lämnar inga mätvärden.", "The driver gives no figures.")),
            ].spacing(8)));
        }
        let mut list = vec![fact(tr("Drivrutin", "Driver"), g.driver.clone())];
        if let (Some(used), Some(all)) = (g.vram_used, g.vram_total) {
            list.push(fact(tr("Grafikminne", "Graphics memory"), format!("{} {} {}", memory(used), tr("av", "of"), memory(all))));
        }
        list.extend(g.temp.map(|t| fact(tr("Temperatur", "Temperature"), degrees(t))));
        list.extend(g.watts.map(|w| fact(tr("Effekt", "Power"), watts(w))));
        if g.driver == "nvidia" {
            let mut users: Vec<&str> = s.procs.iter().filter(|p| p.nvidia).map(|p| p.name.as_str()).collect();
            users.sort_unstable();
            users.dedup();
            list.push(fact(tr("Dina program som håller kortet vaket", "Your programs that keep the card awake"),
                           if users.is_empty() { tr("Inga", "None").into() } else { users.join(", ") }));
        }
        page = page.push(facts("", list));
        if g.driver == "nvidia" {
            page = page.push(soft(tr(
                "När kortet inte gör något mäts det bara var 30:e sekund, så att det kan somna.",
                "While the card is idle it is only measured every 30 seconds, so that it can fall asleep.",
            )));
        }
    }
    page.into()
}

fn graphics_mode<'a>(g: &'a gpu_mode::Status, acting: bool) -> El<'a> {
    let mut list = settings::section().title(tr("Grafikläge", "Graphics mode"));
    for mode in Mode::ALL {
        let refusal = g.refusal(mode);
        let mut words = column![text::body(mode.name()), soft(mode.about())].spacing(2).width(Length::Fill);
        if let Some(why) = refusal {
            words = words.push(soft(format!("{} {why}", tr("Går inte att välja.", "Cannot be chosen."))));
        }
        let now = (mode == g.running && g.problem.is_none())
            .then(|| text::body(tr("Används nu", "In use now")));
        let line = row![words].push(now).spacing(12).align_y(Alignment::Center);
        // The chosen one can be pressed as well; nothing happens then.
        list = list.add(if refusal.is_none() && !acting || mode == g.chosen {
            Element::from(widget::radio(line, mode, Some(g.chosen), Message::PickGraphics).width(Length::Fill))
        } else {
            container(line).padding([0, 0, 0, 28]).width(Length::Fill).into()
        });
    }
    let mut all = column![].spacing(12);
    if let Some(code) = &g.problem {
        all = all.push(card(row![
            status_icon(Severity::Warning),
            text::body(if sv() { format!("Läget {} gäller inte. {}", g.running.name(), gpu_mode::why(code)) }
                       else { format!("The mode {} is not in effect. {}", g.running.name(), gpu_mode::why(code)) })
                .width(Length::Fill),
        ].spacing(12).align_y(Alignment::Center)));
    }
    if g.restart() {
        let restart = button::suggested(tr("Starta om…", "Restart…"));
        all = all.push(card(row![
            status_icon(Severity::Info),
            text::body(if sv() { format!("{} börjar gälla när datorn har startats om.", g.chosen.name()) }
                       else { format!("{} takes effect when the computer has been restarted.", g.chosen.name()) })
                .width(Length::Fill),
            if acting { restart } else { restart.on_press(Message::Restart) },
        ].spacing(12).align_y(Alignment::Center)));
    }
    if let Some(cut) = g.off {
        all = all.push(soft(if cut {
            tr("NVIDIA-kortet är avstängt och strömlöst.", "The NVIDIA card is switched off and has no power.")
        } else {
            tr("NVIDIA-kortet är avstängt, men porten det sitter i drar fortfarande ström.",
               "The NVIDIA card is switched off, but the port it sits in still draws power.")
        }));
    }
    all.push(list).into()
}

fn disks<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let (read, write) = s.disks.iter().fold((0.0, 0.0), |a, d| (a.0 + d.read, a.1 + d.write));
    let mut page = column![title(Page::Disk)].spacing(16);
    for d in &s.mounts {
        let used = d.size.saturating_sub(d.free);
        let part = used as f32 / d.size as f32 * 100.0;
        page = page.push(card(column![
            row![text::heading(d.path.as_str()), soft(d.fstype.as_str()), space::horizontal().width(Length::Fill),
                 text::body(if sv() { format!("{} ledigt av {}", disk(d.free), disk(d.size)) }
                            else { format!("{} free of {}", disk(d.free), disk(d.size)) })]
                .spacing(8).align_y(Alignment::Center),
            meter(part),
        ].spacing(8)));
    }
    page = page
        .push(chart(tr("Läser", "Reading"), rate(read), line(&m.hist.read, Scale::Rate)))
        .push(chart(tr("Skriver", "Writing"), rate(write), line(&m.hist.write, Scale::Rate)));
    for d in &s.disks {
        let mut list = vec![
            fact(tr("Storlek", "Size"), disk(d.size)),
            fact(tr("Upptagen", "Busy"), percent(d.busy)),
        ];
        // The report names NVMe disks without the namespace: /dev/nvme0.
        let health = m.disk_health.iter().find(|h| {
            h.device.strip_prefix("/dev/").is_some_and(|n| {
                d.name == n || d.name.strip_prefix(n).is_some_and(|r| r.starts_with('n') && n.starts_with("nvme"))
            })
        });
        if let Some(h) = health {
            list.push(fact(tr("Diskens egen kontroll (SMART)", "The disk's own check (SMART)"), match h.passed {
                Some(true) => tr("Utan anmärkning", "Passed").into(),
                Some(false) => tr("Disken håller på att gå sönder", "The disk is failing").into(),
                None => tr("Okänt", "Unknown").into(),
            }));
            list.extend(h.worn.map(|w| fact(tr("Slitage", "Wear"), format!("{w} %"))));
            list.extend(h.written_tb.map(|t| fact(tr("Skrivet sedan ny", "Written since new"), format!("{} TB", number(t, 1)))));
            list.extend(h.media_errors.filter(|e| *e > 0).map(|e| fact(tr("Läsfel", "Media errors"), e.to_string())));
        }
        let name = if d.model.is_empty() { d.name.as_str() } else { d.model.as_str() };
        page = page.push(facts(name, list));
    }
    page.into()
}

fn network<'a>(m: &'a Monitor, s: &'a Snapshot) -> El<'a> {
    let (rx, tx) = real(s).fold((0.0, 0.0), |a, n| (a.0 + n.rx, a.1 + n.tx));
    let mut page = column![
        title(Page::Network),
        chart(tr("Tar emot", "Receiving"), rate(rx), line(&m.hist.rx, Scale::Rate)),
        chart(tr("Skickar", "Sending"), rate(tx), line(&m.hist.tx, Scale::Rate)),
    ]
    .spacing(16);
    for n in &s.nets {
        let kind = match n.kind {
            NetKind::Wifi => "wifi",
            NetKind::Wired => tr("kabel", "wired"),
            NetKind::Virtual => tr("virtuellt", "virtual"),
        };
        let state = if n.up { tr("anslutet", "connected") } else { tr("inte anslutet", "not connected") };
        page = page.push(card(column![
            row![text::heading(n.name.as_str()), soft(format!("{kind}, {state}")), space::horizontal().width(Length::Fill),
                 text::body(format!("{} {}   {} {}", tr("ned", "down"), rate(n.rx), tr("upp", "up"), rate(n.tx)))]
                .spacing(8).align_y(Alignment::Center),
            soft(if sv() { format!("Sedan start: {} mottaget, {} skickat", disk(n.rx_total), disk(n.tx_total)) }
                 else { format!("Since the start: {} received, {} sent", disk(n.rx_total), disk(n.tx_total)) }),
        ].spacing(4)));
    }
    page.into()
}

fn hottest(s: &Snapshot) -> Option<(String, f32)> {
    s.sensors
        .iter()
        .filter_map(|x| match x.reading {
            Reading::Celsius(c, _) => Some((chip_name(&x.chip), c)),
            Reading::Rpm(_) => None,
        })
        .max_by(|a, b| a.1.total_cmp(&b.1))
}

/// What a sensor's driver belongs to, for the ones in this computer.
fn chip_name(chip: &str) -> String {
    match chip {
        "k10temp" | "zenpower" | "coretemp" => tr("Processor", "Processor").into(),
        "amdgpu" | "nouveau" => tr("Grafik", "Graphics").into(),
        "nvme" => tr("Disk (NVMe)", "Disk (NVMe)").into(),
        "acpitz" => tr("Moderkort", "Mainboard").into(),
        "spd5118" | "jc42" => tr("Minne", "Memory").into(),
        c if c.contains("phy") || c.starts_with("rtw") || c.starts_with("iwlwifi") => "Wifi".into(),
        c => c.to_string(),
    }
}

fn battery_state(b: &Battery, on_ac: Option<bool>) -> String {
    let state = match b.status.as_str() {
        "Charging" => tr("Laddar", "Charging"),
        "Discharging" => tr("Drivs av batteriet", "On battery"),
        "Full" => tr("Fulladdat", "Full"),
        "Not charging" => tr("Laddas inte", "Not charging"),
        _ if on_ac == Some(true) => tr("Laddaren är i", "Plugged in"),
        _ => tr("Okänt läge", "Unknown state"),
    };
    match (b.left, b.status.as_str()) {
        (Some(s), "Charging") => format!("{state}, {} {}", tr("fullt om", "full in"), duration(s)),
        (Some(s), _) if sv() => format!("{state}, {} kvar", duration(s)),
        (Some(s), _) => format!("{state}, {} left", duration(s)),
        _ => state.to_string(),
    }
}

fn heat(s: &Snapshot) -> El<'_> {
    let mut page = column![title(Page::Heat)].spacing(16);
    for b in &s.batteries {
        page = page.push(card(column![
            row![text::heading(tr("Batteri", "Battery")).width(Length::Fill), text::heading(percent(b.percent as f32))],
            meter(b.percent as f32),
            soft(battery_state(b, s.on_ac)),
        ].spacing(8)));
        let mut list = Vec::new();
        list.extend(b.watts.map(|w| fact(tr("Effekt", "Power"), watts(w))));
        list.extend(b.health.map(|h| fact(tr("Kapacitet jämfört med nytt", "Capacity compared with new"), percent(h))));
        list.extend(b.cycles.map(|c| fact(tr("Laddningscykler", "Charge cycles"), c.to_string())));
        list.extend(b.limit.map(|l| fact(tr("Laddas till", "Charged to"), format!("{l} %"))));
        if !list.is_empty() {
            page = page.push(facts("", list));
        }
    }
    let mut list = Vec::new();
    for x in &s.sensors {
        let label = format!("{}  {}", chip_name(&x.chip), x.label);
        list.push((label, match x.reading {
            Reading::Celsius(c, Some(limit)) => format!("{}  ({} {})", degrees(c), tr("gräns", "limit"), degrees(limit)),
            Reading::Celsius(c, None) => degrees(c),
            Reading::Rpm(r) => format!("{r} {}", tr("varv/min", "rpm")),
        }));
    }
    if list.is_empty() {
        page = page.push(text::body(tr("Inga sensorer hittades.", "No sensors were found.")));
    } else {
        page = page.push(facts(tr("Sensorer", "Sensors"), list));
    }
    page.into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn builds_only_the_lines_in_sight() {
        assert_eq!(in_sight(5, (0.0, 600.0)), (0, 5));
        assert_eq!(in_sight(400, (0.0, 400.0)), (0, 18));
        assert_eq!(in_sight(400, (4000.0, 400.0)), (96, 114));
        // The list got shorter than where it was scrolled to.
        assert_eq!(in_sight(20, (4000.0, 400.0)), (2, 20));
        assert_eq!(in_sight(0, (4000.0, 400.0)), (0, 0));
    }

    #[test]
    fn battery_words() {
        let b = Battery { status: "Discharging".into(), left: Some(7200), ..Default::default() };
        assert!(battery_state(&b, None).contains("2 h 0 min"));
        let b = Battery { status: "Unknown".into(), ..Default::default() };
        assert_eq!(battery_state(&b, Some(true)), tr("Laddaren är i", "Plugged in"));
    }
}
