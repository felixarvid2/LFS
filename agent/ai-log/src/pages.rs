//! What each page shows.

use cosmic::{
    Element, theme,
    iced::{Alignment, Background, Border, Color, Length, core::text::Wrapping, widget::column, widget::row},
    widget::{self, button, container, icon, segmented_control, settings, text},
};

use crate::{
    admin::{Choice, Failure, Tool},
    app::{Diff, Log, Message, Page, Question},
    calls::Call,
    changes::{Change, Mark, State, What, lines},
    tools,
    words::{clock, day, local, sv, today, tr},
};

/// What is scrolled on the page; there is only one of them.
pub const PAGE: &str = "page";
const WIDTH: f32 = 880.0;
/// Below this the buttons go under the words.
const NARROW: f32 = 560.0;
/// So many calls are drawn: the page builds them all.
const CALLS: usize = 300;
/// And so many lines of a diff.
const DIFF: usize = 400;

type El<'a> = Element<'a, Message>;

pub fn view(m: &Log) -> El<'_> {
    let content = match m.page {
        Page::Changes => changes(m),
        Page::Calls => calls(m),
        Page::Approvals => approvals(m),
    };
    let mut all = column![].spacing(12);
    if let Some(n) = &m.notice {
        let bar = row![
            colored_icon("dialog-error-symbolic", |t| t.cosmic().destructive_text_color().into()),
            text::body(n.as_str()).width(Length::Fill),
            button::text(tr("Stäng", "Close")).on_press(Message::CloseNotice),
        ]
        .spacing(12)
        .align_y(Alignment::Center);
        all = all.push(container(card(bar)).padding([0, 24]));
    }
    all = all.push(
        widget::scrollable(
            container(container(content).max_width(WIDTH).padding([0, 24, 24, 24])).center_x(Length::Fill),
        )
        .id(widget::Id::new(PAGE))
        .height(Length::Fill),
    );
    // Always in sight while there is something to save.
    let n = m.unsaved().len();
    if m.page == Page::Approvals && n > 0 {
        let words = match (n, sv()) {
            (1, true) => "Ett val är inte sparat".to_string(),
            (_, true) => format!("{n} val är inte sparade"),
            (1, false) => "One choice is not saved".to_string(),
            (_, false) => format!("{n} choices are not saved"),
        };
        let bar = row![
            text::heading(if m.working { tr("Sparar…", "Saving…").to_string() } else { words }).width(Length::Fill),
            button::text(tr("Släng", "Discard")).on_press_maybe((!m.working).then_some(Message::Forget)),
            button::suggested(tr("Spara…", "Save…")).on_press_maybe((!m.working).then_some(Message::Save)),
        ]
        .spacing(8)
        .align_y(Alignment::Center);
        all = all.push(container(container(card(bar)).max_width(WIDTH).padding([0, 24, 16, 24])).center_x(Length::Fill));
    }
    all.height(Length::Fill).into()
}

// --- pieces -------------------------------------------------------------------

fn soft_style(t: &cosmic::Theme) -> cosmic::iced::widget::text::Style {
    let mut color: Color = t.cosmic().on_bg_component_color().into();
    color.a *= 0.75;
    cosmic::iced::widget::text::Style { color: Some(color), ..Default::default() }
}

fn soft<'a>(s: impl Into<std::borrow::Cow<'a, str>> + 'a) -> El<'a> {
    text::caption(s).class(theme::Text::Custom(soft_style)).into()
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

fn card<'a>(content: impl Into<El<'a>>) -> El<'a> {
    container(content).padding(16).width(Length::Fill).class(theme::Container::Card).into()
}

fn head<'a>(page: Page, about: &'a str) -> El<'a> {
    column![text::title3(page.title()), soft(about)].spacing(4).into()
}

/// When there is nothing in the list, and why.
fn empty<'a>(heading: &'a str, about: &'a str) -> El<'a> {
    card(column![text::heading(heading), text::body(about)].spacing(4))
}

/// Small words in a rounded box.
fn tag(words: &'static str, color: fn(&cosmic::Theme) -> Color) -> El<'static> {
    container(text::caption(words))
        .padding([2, 8])
        .class(theme::Container::custom(move |t| container::Style {
            text_color: Some(color(t)),
            background: Some(Background::Color(Color { a: 0.14, ..color(t) })),
            border: Border { radius: 8.0.into(), ..Default::default() },
            ..Default::default()
        }))
        .into()
}

fn ink(t: &cosmic::Theme) -> Color {
    t.cosmic().on_bg_component_color().into()
}

fn good(t: &cosmic::Theme) -> Color {
    t.cosmic().success_text_color().into()
}

fn bad(t: &cosmic::Theme) -> Color {
    t.cosmic().destructive_text_color().into()
}

// --- changes -------------------------------------------------------------------

fn changes(m: &Log) -> El<'_> {
    let mut page = column![head(
        Page::Changes,
        tr("Varje inställningsfil agenten har ändrat, med vad som skiljer och en knapp som ångrar.",
           "Every settings file the agent has changed, with what differs and a button that undoes it."),
    )]
    .spacing(12);
    match &m.changes {
        None => page = page.push(text::body(tr("Läser…", "Reading…"))),
        Some(Err(e)) => page = page.push(empty(tr("Ändringarna kunde inte läsas", "The changes could not be read"), e)),
        Some(Ok(all)) if all.is_empty() => {
            page = page.push(empty(
                tr("Inga ändringar än", "No changes yet"),
                tr("När agenten ändrar en inställning, efter ditt godkännande, syns det här.",
                   "When the agent changes a setting, with your approval, it is shown here."),
            ));
        }
        Some(Ok(all)) => {
            let (today, mut date) = (today(), None);
            for c in all {
                let d = local(c.time).date();
                if date != Some(d) {
                    date = Some(d);
                    page = page.push(container(text::heading(day(d, today))).padding([8, 0, 0, 0]));
                }
                page = page.push(change(m, c));
            }
        }
    }
    page.into()
}

/// The state in words and its colour; nothing where the change simply stands.
fn state(c: &Change) -> Option<El<'static>> {
    match c.state {
        State::Undone => Some(tag(tr("Ångrad", "Undone"), ink)),
        State::ChangedSince => Some(tag(tr("Ändrad sedan dess", "Changed since"), ink)),
        State::Standing | State::Unknown => None,
    }
}

fn who(c: &Change) -> String {
    match (c.by.as_str(), sv()) {
        ("agent", true) => "agenten".into(),
        ("agent", false) => "the agent".into(),
        (user, _) => user.to_string(),
    }
}

fn change<'a>(m: &'a Log, c: &'a Change) -> El<'a> {
    let open = m.picked.as_ref() == Some(&c.id);
    let what = match (c.undoes.is_some(), c.what) {
        (true, _) => tag(tr("Ångrade en ändring", "Undid a change"), ink),
        (_, What::Created) => tag(tr("Ny fil", "New file"), good),
        (_, What::Removed) => tag(tr("Borttagen", "Removed"), bad),
        (_, What::Changed) => tag(tr("Ändrad", "Changed"), |t| t.cosmic().accent_text_color().into()),
    };
    let mut tags = row![what].spacing(6);
    tags = tags.push_maybe(state(c));
    // An undo has no reason of its own: say which change it took back.
    let why = match c.undoes.as_ref().map(|id| m.change(id)) {
        Some(Some(u)) => {
            let when = format!("{} {}", day(local(u.time).date(), today()).to_lowercase(), clock(u.time));
            if sv() { format!("Tog tillbaka ändringen {when}") } else { format!("Took back the change of {when}") }
        }
        Some(None) => tr("Tog tillbaka en äldre ändring", "Took back an older change").to_string(),
        None => c.reason.clone(),
    };
    let words = column![
        text::body(c.path.as_str()),
        soft(why),
        soft(format!("{} · {}", clock(c.time), who(c))),
    ]
    .spacing(2)
    .width(Length::Fill);
    let arrow = icon::from_name(if open { "go-down-symbolic" } else { "go-next-symbolic" }).size(16).icon();
    let line: El<'a> = if m.width() < NARROW {
        row![column![tags, words].spacing(6).width(Length::Fill), arrow].spacing(12).align_y(Alignment::Center).into()
    } else {
        row![words, tags, arrow].spacing(12).align_y(Alignment::Center).into()
    };
    let line = button::custom(line)
        .padding(16)
        .width(Length::Fill)
        .class(theme::Button::ListItem([8.0; 4]))
        .on_press(Message::Pick(c.id.clone()));
    let mut all = column![line];
    if open {
        all = all.push(container(details(m, c)).padding([0, 16, 16, 16]));
    }
    container(all).width(Length::Fill).class(theme::Container::Card).into()
}

fn details<'a>(m: &'a Log, c: &'a Change) -> El<'a> {
    let diff: El<'a> = match m.diffs.get(&c.id) {
        Some(Diff::Is(d)) => diff(d),
        Some(Diff::Fetching) => text::body(tr("Väntar på lösenordet…", "Waiting for the password…")).into(),
        _ => row![
            text::body(tr("Filen är inte läsbar för alla, så innehållet visas bara med ditt lösenord.",
                          "The file is not readable for everyone, so its content is only shown with your password."))
                .width(Length::Fill),
            button::standard(tr("Visa…", "Show…")).on_press(Message::FetchDiff(c.id.clone())),
        ]
        .spacing(12)
        .align_y(Alignment::Center)
        .into(),
    };
    let note = match (c.state, &c.snapshot) {
        (State::Undone, _) => tr("Filen är tillbaka som den var innan.", "The file is back as it was before.").to_string(),
        (State::ChangedSince, _) => tr(
            "Filen har ändrats igen efter det här, så ändringen går inte att ångra för sig. Ångra den senare först, eller fråga agenten.",
            "The file has been changed again after this, so the change cannot be undone on its own. Undo the later one first, or ask the agent.",
        )
        .to_string(),
        (_, Some(s)) if sv() => format!("En ögonblicksbild av systemet togs innan: {s}"),
        (_, Some(s)) => format!("A snapshot of the system was taken before: {s}"),
        _ => String::new(),
    };
    let mut buttons = row![].spacing(8);
    buttons = buttons.push(button::text(tr("Fråga agenten", "Ask the agent")).on_press(Message::Ask(about(c))));
    if c.can_undo() {
        let words = if m.working { tr("Ångrar…", "Undoing…") } else { tr("Ångra…", "Undo…") };
        buttons = buttons.push(button::standard(words).on_press_maybe((!m.working).then(|| Message::Undo(c.id.clone()))));
    }
    let foot: El<'a> = if m.width() < NARROW {
        column![soft(note), buttons].spacing(8).into()
    } else {
        row![container(soft(note)).width(Length::Fill), buttons].spacing(12).align_y(Alignment::Center).into()
    };
    column![diff, foot].spacing(12).into()
}

fn about(c: &Change) -> String {
    if sv() {
        format!("Förklara ändringen {} i {}: vad gör den, och behövs den fortfarande?", c.id, c.path)
    } else {
        format!("Explain the change {} in {}: what does it do, and is it still needed?", c.id, c.path)
    }
}

fn diff(d: &str) -> El<'_> {
    let all = lines(d);
    if all.is_empty() {
        return text::body(tr("Bara filens rättigheter skiljer.", "Only the file's permissions differ.")).into();
    }
    let more = all.len().saturating_sub(DIFF);
    let mut list = column![];
    for (mark, line) in all.into_iter().take(DIFF) {
        let (sign, color): (_, Option<fn(&cosmic::Theme) -> Color>) = match mark {
            Mark::Old => ("−", Some(bad)),
            Mark::New => ("+", Some(good)),
            Mark::Same => (" ", None),
            Mark::Gap => ("⋯", None),
        };
        list = list.push(
            container(
                row![
                    text::monotext(sign).size(13).width(14),
                    text::monotext(line).size(13).wrapping(Wrapping::WordOrGlyph).width(Length::Fill),
                ]
                .spacing(6),
            )
            .padding([1, 10])
            .width(Length::Fill)
            .class(theme::Container::custom(move |t| container::Style {
                background: color.map(|c| Background::Color(Color { a: 0.16, ..c(t) })),
                ..Default::default()
            })),
        );
    }
    if more > 0 {
        let words = if sv() { format!("… och {more} rader till") } else { format!("… and {more} more lines") };
        list = list.push(container(soft(words)).padding([4, 10]));
    }
    container(list)
        .padding([8, 0])
        .width(Length::Fill)
        .class(theme::Container::custom(|t| container::Style {
            background: Some(Background::Color(Color { a: 0.06, ..ink(t) })),
            border: Border { radius: 8.0.into(), ..Default::default() },
            ..Default::default()
        }))
        .into()
}

pub fn question<'a>(m: &'a Log, q: &'a Question) -> El<'a> {
    let (title, body, yes) = match q {
        Question::Undo(c) => {
            let gone = c.what == What::Created;
            let body = match (gone, sv()) {
                (true, true) => format!("{} fanns inte innan och tas bort.", c.path),
                (true, false) => format!("{} did not exist before and is removed.", c.path),
                (false, true) => format!("{} blir som den var innan ändringen.", c.path),
                (false, false) => format!("{} becomes as it was before the change.", c.path),
            };
            let more = tr(
                "Program som läser filen kan behöva startas om för att märka det. Det går att ångra igen.",
                "Programs that read the file may have to be restarted to notice. It can be undone again.",
            );
            (tr("Ångra ändringen?", "Undo the change?"), format!("{body} {more}"), tr("Ångra", "Undo"))
        }
        Question::Save => {
            let unsaved = m.unsaved();
            let allowed: Vec<String> =
                unsaved.iter().filter(|u| u.1 == Choice::Allow).map(|u| tools::title(&u.0).to_lowercase()).collect();
            let mut body = String::new();
            if !allowed.is_empty() {
                body = format!(
                    "{} {}.\n\n",
                    tr("Agenten får sedan göra det här utan att fråga dig:", "After this the agent may do this without asking you:"),
                    allowed.join(", "),
                );
            }
            body += tr("Agenten startas om, så ett svar som pågår avbryts.", "The agent is restarted, so an answer under way is cut off.");
            (tr("Spara valen?", "Save the choices?"), body, tr("Spara", "Save"))
        }
    };
    widget::dialog()
        .title(title)
        .body(body)
        .primary_action(button::suggested(yes).on_press(Message::Yes))
        .secondary_action(button::standard(tr("Avbryt", "Cancel")).on_press(Message::No))
        .into()
}

// --- calls -------------------------------------------------------------------

fn calls(m: &Log) -> El<'_> {
    let mut page = column![
        head(
            Page::Calls,
            tr("Det agenten har bett sina verktyg om den senaste månaden. Ett anrop kan ha nekats eller misslyckats.",
               "What the agent has asked its tools for in the last month. A call may have been refused or have failed."),
        ),
        container(segmented_control::horizontal(&m.which).on_activate(Message::Reading)).max_width(420),
    ]
    .spacing(12);
    let all = match &m.calls {
        None => return page.push(text::body(tr("Läser…", "Reading…"))).into(),
        Some(Err(e)) => {
            return page.push(empty(tr("Loggen kunde inte läsas", "The log could not be read"), e)).into();
        }
        Some(Ok(all)) => all,
    };
    if all.is_empty() {
        return page
            .push(empty(
                tr("Inget här", "Nothing here"),
                tr("Agenten har inte använt något verktyg, eller så får du inte läsa systemets logg. Det får grupperna systemd-journal, adm och wheel.",
                   "The agent has not used any tool, or you may not read the system's log. The groups systemd-journal, adm and wheel may."),
            ))
            .into();
    }
    let shown: Vec<&Call> = all.iter().filter(|c| m.everything() || c.changes()).collect();
    if shown.is_empty() {
        return page
            .push(empty(
                tr("Agenten har bara läst", "The agent has only read"),
                tr("Inget anrop den senaste månaden skulle ändra något. Välj Allt för att se dem.",
                   "No call in the last month was to change anything. Choose Everything to see them."),
            ))
            .into();
    }
    let (today, mut date, mut section) = (today(), None, None);
    for c in shown.iter().take(CALLS) {
        let d = local(c.time).date();
        if date != Some(d) {
            date = Some(d);
            if let Some(s) = section.take() {
                page = page.push(s);
            }
            section = Some(settings::section().title(day(d, today)));
        }
        section = section.map(|s| s.add(call(c)));
    }
    if let Some(s) = section {
        page = page.push(s);
    }
    if shown.len() > CALLS {
        page = page.push(soft(tr("Äldre anrop finns i journalen.", "Older calls are in the journal.")));
    }
    page.into()
}

fn call(c: &Call) -> El<'_> {
    let mut words = column![text::body(tools::title(&c.tool))].spacing(2).width(Length::Fill);
    let note: Vec<&str> = [c.about.as_str(), c.reason.as_str()].into_iter().filter(|s| !s.is_empty()).collect();
    if !note.is_empty() {
        words = words.push(soft(note.join(" · ")));
    }
    let mut line = row![container(soft(clock(c.time))).width(44), words].spacing(12).align_y(Alignment::Center);
    if c.tool.starts_with("changes__") && c.changes() && c.tool != "changes__install_package" {
        line = line.push(button::text(tr("Ändringar", "Changes")).on_press(Message::Go(Page::Changes)));
    }
    line.into()
}

// --- approvals -------------------------------------------------------------------

fn approvals(m: &Log) -> El<'_> {
    let page = column![head(
        Page::Approvals,
        tr("Vad agenten får göra utan att fråga dig först.", "What the agent may do without asking you first."),
    )]
    .spacing(16);
    let a = match &m.approvals {
        None => return page.push(text::body(tr("Läser…", "Reading…"))).into(),
        Some(Err(e)) => {
            let why = match e {
                Failure::Because(e) => e.as_str(),
                Failure::Dismissed => "",
            };
            return page
                .push(empty(tr("Godkännandena kunde inte läsas", "The approvals could not be read"), why))
                .push(button::standard(tr("Försök igen", "Try again")).on_press(Message::LoadApprovals))
                .into();
        }
        Some(Ok(a)) => a,
    };
    let mut page = page;
    if a.mode == "auto" {
        page = page.push(card(
            row![
                colored_icon("dialog-warning-symbolic", |t| t.cosmic().warning_text_color().into()),
                text::body(tr("Agenten körs i läget auto: den frågar bara om det som står på Fråga här.",
                              "The agent runs in auto mode: it only asks about what is set to Ask here."))
                    .width(Length::Fill),
            ]
            .spacing(12)
            .align_y(Alignment::Center),
        ));
    }
    let list = |title: &'static str, reads: bool| {
        let mut s = settings::section().title(title);
        for t in a.tools.iter().filter(|t| t.reads == reads) {
            s = s.add(tool(m, t));
        }
        s
    };
    page = page.push(list(tr("Ändrar något", "Changes something"), false));
    let n = a.tools.iter().filter(|t| t.reads).count();
    let words = match (m.show_reading, sv()) {
        (true, true) => "Dölj det som bara läser".to_string(),
        (true, false) => "Hide what only reads".to_string(),
        (false, true) => format!("Visa {n} verktyg som bara läser"),
        (false, false) => format!("Show {n} tools that only read"),
    };
    page = page.push(button::text(words).on_press(Message::ShowReading));
    if m.show_reading {
        page = page.push(list(tr("Läser bara", "Only reads"), true));
    }
    page.into()
}

fn tool<'a>(m: &'a Log, t: &'a Tool) -> El<'a> {
    let now = m.wanted.get(&t.name).copied().unwrap_or(t.choice);
    let about = match tools::risk(&t.name) {
        // Our own tools that read say it all in their name.
        "" if t.reads => t.name.as_str(),
        "" if t.description.is_empty() => t.name.as_str(),
        "" => t.description.as_str(),
        risk => risk,
    };
    let words = column![text::body(tools::title(&t.name)), soft(about)].spacing(2).width(Length::Fill);
    // In some modes a tool without a choice just runs.
    let ask = if t.asks { tr("Fråga", "Ask") } else { tr("Kör", "Runs") };
    let choice = |words: &'static str, c: Choice| -> El<'a> {
        // What asks is as it should be; only the exceptions are to be seen.
        let b = match (now == c, c) {
            (false, _) => button::text(words),
            (_, Choice::Ask) => button::standard(words),
            (_, Choice::Allow) => button::suggested(words),
            (_, Choice::Never) => button::destructive(words),
        };
        b.on_press(Message::Choose(t.name.clone(), c)).into()
    };
    let choices = row![
        choice(ask, Choice::Ask),
        choice(tr("Tillåt alltid", "Always allow"), Choice::Allow),
        choice(tr("Aldrig", "Never"), Choice::Never),
    ]
    .spacing(4);
    if m.width() < NARROW + 80.0 {
        column![words, choices].spacing(8).into()
    } else {
        row![words, choices].spacing(16).align_y(Alignment::Center).into()
    }
}
