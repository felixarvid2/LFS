//! The window's state and what happens in it. The pages are in pages.rs.

use std::{collections::HashMap, time::Duration};

use cosmic::{
    ApplicationExt, Element, Task, app,
    iced::{Subscription, widget::scrollable},
    widget::{self, icon, nav_bar, segmented_button},
};

use crate::{
    admin::{self, Approvals, Choice, Failure},
    ask,
    calls::{self, Call},
    changes::{self, Change},
    words::tr,
};

pub const APP_ID: &str = "lfs.ainative.Log";
/// The files are looked at again this often; the journal every sixth time.
const EVERY: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Page {
    Changes,
    Calls,
    Approvals,
}

impl Page {
    pub const ALL: [Page; 3] = [Page::Changes, Page::Calls, Page::Approvals];

    /// On the command line.
    pub fn word(self) -> &'static str {
        match self {
            Page::Changes => "changes",
            Page::Calls => "calls",
            Page::Approvals => "approvals",
        }
    }

    pub fn title(self) -> &'static str {
        match self {
            Page::Changes => tr("Ändringar", "Changes"),
            Page::Calls => tr("Verktyg den använt", "Tools it has used"),
            Page::Approvals => tr("Godkännanden", "Approvals"),
        }
    }

    pub fn icon(self) -> icon::Icon {
        let svg: &'static [u8] = match self {
            Page::Changes => include_bytes!("../data/icons/changes.svg"),
            Page::Calls => include_bytes!("../data/icons/calls.svg"),
            Page::Approvals => include_bytes!("../data/icons/approvals.svg"),
        };
        let mut handle = icon::from_svg_bytes(svg);
        handle.symbolic = true;
        icon::icon(handle).size(16)
    }
}

#[derive(Debug, Clone)]
pub enum Message {
    Tick,
    Changes(Result<Vec<Change>, String>),
    Calls(Result<Vec<Call>, String>),
    Approvals(Result<Approvals, Failure>),
    Go(Page),
    /// Unfold a change, or fold it.
    Pick(String),
    Diff(String, Result<String, Failure>),
    /// Fetch a diff only root may read.
    FetchDiff(String),
    Undo(String),
    Yes,
    No,
    Undone(Result<(), Failure>),
    Ask(String),
    Reading(segmented_button::Entity),
    Choose(String, Choice),
    ShowReading,
    Save,
    Saved(Result<(), Failure>),
    Forget,
    LoadApprovals,
    CloseNotice,
}

/// What is waiting for a yes.
#[derive(Debug, Clone)]
pub enum Question {
    Undo(Change),
    Save,
}

/// A change's diff.
#[derive(Debug, Clone, PartialEq)]
pub enum Diff {
    /// Only root may read it: a button asks for the password.
    Locked,
    Fetching,
    Is(String),
}

pub struct Log {
    core: app::Core,
    nav: nav_bar::Model,
    pub page: Page,
    ticks: u32,
    pub changes: Option<Result<Vec<Change>, String>>,
    pub picked: Option<String>,
    pub diffs: HashMap<String, Diff>,
    /// A change is being undone, or approvals saved.
    pub working: bool,

    pub calls: Option<Result<Vec<Call>, String>>,
    /// Only what changes something, or everything.
    pub which: segmented_button::SingleSelectModel,

    pub approvals: Option<Result<Approvals, Failure>>,
    /// Chosen here but not saved yet.
    pub wanted: HashMap<String, Choice>,
    pub show_reading: bool,

    window: f32,
    pub question: Option<Question>,
    pub notice: Option<String>,
}

fn act<T: Send + 'static>(
    work: impl Future<Output = T> + Send + 'static,
    message: impl Fn(T) -> Message + Send + 'static,
) -> app::Task<Message> {
    Task::perform(work, move |r| cosmic::Action::App(message(r)))
}

impl Log {
    /// The width of the page, without the menu beside it.
    pub fn width(&self) -> f32 {
        let menu = if self.core.nav_bar_active() && !self.core.is_condensed() { 288.0 } else { 0.0 };
        self.window - menu
    }

    fn load_changes(&self) -> app::Task<Message> {
        act(
            async {
                tokio::task::spawn_blocking(changes::load).await.unwrap_or_else(|e| Err(e.to_string()))
            },
            Message::Changes,
        )
    }

    fn load_calls(&self) -> app::Task<Message> {
        act(calls::load(), Message::Calls)
    }

    fn go(&mut self, page: Page) -> app::Task<Message> {
        self.page = page;
        let id = self.nav.iter().find(|id| self.nav.data::<Page>(*id) == Some(&page));
        if let Some(id) = id {
            self.nav.activate(id);
        }
        self.notice = None;
        let top = scrollable::scroll_to(
            widget::Id::new(crate::pages::PAGE),
            scrollable::AbsoluteOffset { x: Some(0.0), y: Some(0.0) },
        );
        let load = match page {
            Page::Changes => self.load_changes(),
            Page::Calls => self.load_calls(),
            Page::Approvals if matches!(self.approvals, Some(Ok(_))) => Task::none(),
            Page::Approvals => act(admin::approvals(), Message::Approvals),
        };
        Task::batch([top, load])
    }

    pub fn everything(&self) -> bool {
        self.which.active_data::<bool>().copied().unwrap_or(false)
    }

    pub fn change(&self, id: &str) -> Option<&Change> {
        self.changes.as_ref()?.as_ref().ok()?.iter().find(|c| c.id == id)
    }

    /// The tools whose choice differs from the saved one, in the list's order.
    pub fn unsaved(&self) -> Vec<(String, Choice)> {
        let Some(Ok(a)) = &self.approvals else { return Vec::new() };
        a.tools
            .iter()
            .filter_map(|t| self.wanted.get(&t.name).filter(|w| **w != t.choice).map(|w| (t.name.clone(), *w)))
            .collect()
    }

    fn fail(&mut self, what: &str, why: Failure) {
        self.notice = match why {
            Failure::Dismissed => None,
            Failure::Because(e) => Some(format!("{what} {e}")),
        };
    }
}

impl cosmic::Application for Log {
    type Executor = cosmic::SingleThreadExecutor;
    type Flags = Page;
    type Message = Message;
    const APP_ID: &'static str = APP_ID;

    fn core(&self) -> &app::Core {
        &self.core
    }

    fn core_mut(&mut self) -> &mut app::Core {
        &mut self.core
    }

    fn init(core: app::Core, page: Page) -> (Self, app::Task<Message>) {
        let mut nav = nav_bar::Model::default();
        for p in Page::ALL {
            nav.insert().text(p.title()).icon(p.icon()).data(p);
        }
        let which = segmented_button::Model::builder()
            .insert(|b| b.text(tr("Det som ändrar något", "What changes something")).data(false).activate())
            .insert(|b| b.text(tr("Allt", "Everything")).data(true))
            .build();
        let mut app = Self {
            core,
            nav,
            page,
            ticks: 0,
            changes: None,
            picked: None,
            diffs: HashMap::new(),
            working: false,
            calls: None,
            which,
            approvals: None,
            wanted: HashMap::new(),
            show_reading: false,
            window: crate::SIZE.0,
            question: None,
            notice: None,
        };
        let title = match app.core.main_window_id() {
            Some(id) => app.set_window_title(tr("Agentens logg", "Agent Log").into(), id),
            None => Task::none(),
        };
        let go = app.go(page);
        (app, Task::batch([title, go]))
    }

    fn nav_model(&self) -> Option<&nav_bar::Model> {
        Some(&self.nav)
    }

    fn on_nav_select(&mut self, id: nav_bar::Id) -> app::Task<Message> {
        match self.nav.data::<Page>(id).copied() {
            Some(page) => self.go(page),
            None => Task::none(),
        }
    }

    fn on_window_resize(&mut self, _id: cosmic::iced::window::Id, width: f32, _height: f32) {
        self.window = width;
    }

    fn on_escape(&mut self) -> app::Task<Message> {
        if self.question.take().is_none() {
            self.picked = None;
        }
        Task::none()
    }

    fn subscription(&self) -> Subscription<Message> {
        cosmic::iced::time::every(EVERY).map(|_| Message::Tick)
    }

    fn update(&mut self, message: Message) -> app::Task<Message> {
        match message {
            Message::Tick => {
                self.ticks = self.ticks.wrapping_add(1);
                return match self.page {
                    Page::Changes => self.load_changes(),
                    Page::Calls if self.ticks.is_multiple_of(6) => self.load_calls(),
                    _ => Task::none(),
                };
            }
            Message::Changes(r) => {
                #[cfg(feature = "demo")]
                let first = self.changes.is_none();
                self.changes = Some(r);
                #[cfg(feature = "demo")]
                if first {
                    return demo(self);
                }
            }
            Message::Calls(r) => self.calls = Some(r),
            Message::Approvals(r) => {
                self.approvals = Some(r);
                self.wanted.clear();
                #[cfg(feature = "demo")]
                return demo(self);
            }
            Message::LoadApprovals => {
                self.approvals = None;
                return act(admin::approvals(), Message::Approvals);
            }
            Message::Go(page) => return self.go(page),
            Message::Pick(id) => {
                if self.picked.as_ref() == Some(&id) {
                    self.picked = None;
                    return Task::none();
                }
                if !matches!(self.diffs.get(&id), Some(Diff::Is(_) | Diff::Fetching)) {
                    self.diffs.insert(id.clone(), changes::diff(&id).map_or(Diff::Locked, Diff::Is));
                }
                self.picked = Some(id);
            }
            Message::FetchDiff(id) => {
                self.diffs.insert(id.clone(), Diff::Fetching);
                return act(admin::diff(id.clone()), move |r| Message::Diff(id.clone(), r));
            }
            Message::Diff(id, r) => match r {
                Ok(text) => {
                    self.diffs.insert(id, Diff::Is(text));
                }
                Err(e) => {
                    self.diffs.insert(id, Diff::Locked);
                    self.fail(tr("Skillnaden kunde inte läsas:", "The diff could not be read:"), e);
                }
            },
            Message::Undo(id) if !self.working => {
                self.question = self.change(&id).filter(|c| c.can_undo()).cloned().map(Question::Undo);
            }
            Message::Undo(_) => {}
            Message::Save if !self.working && !self.unsaved().is_empty() => self.question = Some(Question::Save),
            Message::Save => {}
            Message::No => self.question = None,
            Message::Yes => match self.question.take() {
                Some(Question::Undo(c)) => {
                    self.working = true;
                    self.notice = None;
                    return act(admin::undo(c.id), Message::Undone);
                }
                Some(Question::Save) => {
                    self.working = true;
                    self.notice = None;
                    return act(admin::approve(self.unsaved()), Message::Saved);
                }
                None => {}
            },
            Message::Undone(r) => {
                self.working = false;
                if let Err(e) = r {
                    self.fail(tr("Ändringen kunde inte ångras:", "The change could not be undone:"), e);
                }
                return self.load_changes();
            }
            Message::Saved(r) => {
                self.working = false;
                match r {
                    // What was chosen stays until the new list is here.
                    Ok(()) => return act(admin::approvals(), Message::Approvals),
                    Err(e) => self.fail(tr("Valen kunde inte sparas:", "The choices could not be saved:"), e),
                }
            }
            Message::Ask(question) => self.notice = ask::ask(&question).err(),
            Message::Reading(id) => self.which.activate(id),
            Message::Choose(tool, choice) if !self.working => {
                self.wanted.insert(tool, choice);
            }
            Message::Choose(..) => {}
            Message::ShowReading => self.show_reading = !self.show_reading,
            Message::Forget => self.wanted.clear(),
            Message::CloseNotice => self.notice = None,
        }
        Task::none()
    }

    fn dialog(&self) -> Option<Element<'_, Message>> {
        self.question.as_ref().map(|q| crate::pages::question(self, q))
    }

    fn view(&self) -> Element<'_, Message> {
        crate::pages::view(self)
    }
}

/// Only for screenshots in a test compositor: AI_LOG_DEMO unfolds a change
/// or opens a dialog, which needs a pointer. Never in the package.
#[cfg(feature = "demo")]
fn demo(app: &mut Log) -> app::Task<Message> {
    use cosmic::Application;
    let first = app.changes.as_ref().and_then(|c| Some(c.as_ref().ok()?.first()?.id.clone()));
    match (std::env::var("AI_LOG_DEMO").unwrap_or_default().as_str(), first) {
        ("pick", Some(id)) => app.update(Message::Pick(id)),
        ("undo", Some(id)) => app.update(Message::Undo(id)),
        ("choose", _) => {
            app.update(Message::Choose("snapshot__create_snapshot".into(), Choice::Allow))
        }
        _ => Task::none(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        admin::Tool,
        changes::{State, What},
    };
    use cosmic::Application;

    fn log(page: Page) -> Log {
        Log::init(app::Core::default(), page).0
    }

    fn change(id: &str, state: State) -> Change {
        Change {
            id: id.into(),
            time: "2026-12-22T10:00:00Z".parse().unwrap(),
            path: "/etc/a.conf".into(),
            reason: "r".into(),
            by: "agent".into(),
            snapshot: None,
            undoes: None,
            what: What::Changed,
            after: None,
            state,
        }
    }

    #[test]
    fn undoing_asks_first_and_only_where_it_can_be_done() {
        let mut a = log(Page::Changes);
        let _ = a.update(Message::Changes(Ok(vec![change("1", State::Standing), change("2", State::ChangedSince)])));
        let _ = a.update(Message::Undo("2".into()));
        assert!(a.question.is_none());
        let _ = a.update(Message::Undo("1".into()));
        assert!(matches!(&a.question, Some(Question::Undo(c)) if c.id == "1") && !a.working);
        let _ = a.update(Message::Yes);
        assert!(a.question.is_none() && a.working);
        // Not twice while the password is waited for
        let _ = a.update(Message::Undo("1".into()));
        assert!(a.question.is_none());
        // Closing the password dialog is not an error
        let _ = a.update(Message::Undone(Err(Failure::Dismissed)));
        assert!(!a.working && a.notice.is_none());
        let _ = a.update(Message::Undone(Err(Failure::Because("x".into()))));
        assert!(a.notice.is_some());
    }

    #[test]
    fn choices_are_saved_together() {
        let mut a = log(Page::Approvals);
        let tool = |name: &str, choice| Tool { name: name.into(), description: String::new(), reads: false, choice, asks: true };
        let list = Approvals { mode: "approve".into(), tools: vec![tool("a__x", Choice::Ask), tool("a__y", Choice::Allow)] };
        let _ = a.update(Message::Approvals(Ok(list)));
        let _ = a.update(Message::Save);
        assert!(a.question.is_none(), "nothing to save");
        let _ = a.update(Message::Choose("a__y".into(), Choice::Never));
        let _ = a.update(Message::Choose("a__x".into(), Choice::Allow));
        assert_eq!(a.unsaved(), [("a__x".to_string(), Choice::Allow), ("a__y".to_string(), Choice::Never)]);
        // Back to what it was: not a change
        let _ = a.update(Message::Choose("a__x".into(), Choice::Ask));
        assert_eq!(a.unsaved().len(), 1);
        let _ = a.update(Message::Save);
        assert!(matches!(a.question, Some(Question::Save)));
        let _ = a.update(Message::Yes);
        assert!(a.working);
        // The password was not given: the choices are still there to save
        let _ = a.update(Message::Saved(Err(Failure::Dismissed)));
        assert!(!a.working && a.unsaved().len() == 1);
        let _ = a.update(Message::Forget);
        assert!(a.unsaved().is_empty());
    }

    #[test]
    fn a_locked_diff_stays_locked_when_the_password_is_not_given() {
        let mut a = log(Page::Changes);
        let _ = a.update(Message::Pick("nosuch".into()));
        assert_eq!(a.diffs["nosuch"], Diff::Locked);
        let _ = a.update(Message::FetchDiff("nosuch".into()));
        assert_eq!(a.diffs["nosuch"], Diff::Fetching);
        let _ = a.update(Message::Diff("nosuch".into(), Err(Failure::Dismissed)));
        assert_eq!(a.diffs["nosuch"], Diff::Locked);
        let _ = a.update(Message::Pick("nosuch".into()));
        assert!(a.picked.is_none());
    }
}
