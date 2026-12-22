//! The open windows, from COSMIC's compositor: a connection of its own in a
//! thread, as the launcher needs them before it has a surface.
//!
//! What is copied goes this way too. libcosmic's clipboard belongs to the
//! panel, and is gone when the panel closes.

use std::{collections::HashSet, fs::File, io::Write, sync::{Arc, Mutex}};

use cosmic::{
    cctk::{
        self,
        cosmic_protocols::{
            toplevel_info::v1::client::zcosmic_toplevel_handle_v1::State,
            toplevel_management::v1::client::zcosmic_toplevel_manager_v1::ZcosmicToplelevelManagementCapabilitiesV1,
        },
        sctk::{
            self,
            reexports::{
                calloop::{self, channel::Sender},
                calloop_wayland_source::WaylandSource,
                client::protocol::wl_seat::WlSeat,
            },
            registry::{ProvidesRegistryState, RegistryState},
            seat::{SeatHandler, SeatState},
        },
        toplevel_info::{ToplevelInfoHandler, ToplevelInfoState},
        toplevel_management::{ToplevelManagerHandler, ToplevelManagerState},
        wayland_client::{Connection, Dispatch, Proxy, QueueHandle, WEnum, event_created_child, globals::registry_queue_init},
        wayland_protocols::ext::{
            data_control::v1::client::{
                ext_data_control_device_v1::{self as device, ExtDataControlDeviceV1 as Device},
                ext_data_control_manager_v1::ExtDataControlManagerV1 as Clipboard,
                ext_data_control_offer_v1::ExtDataControlOfferV1 as Offer,
                ext_data_control_source_v1::{self as source, ExtDataControlSourceV1 as Source},
            },
            foreign_toplevel_list::v1::client::ext_foreign_toplevel_handle_v1::ExtForeignToplevelHandleV1 as Handle,
        },
    },
    iced::{Subscription, stream},
};
use futures::{SinkExt, StreamExt, channel::mpsc};

#[derive(Debug, Clone, PartialEq)]
pub struct Window {
    pub id: u64,
    pub app_id: String,
    pub title: String,
    pub active: bool,
}

#[derive(Debug, Clone)]
enum Order {
    Show(u64),
    Close(u64),
    Copy(String),
}

static ORDERS: Mutex<Option<Sender<Order>>> = Mutex::new(None);

fn order(order: Order) {
    if let Some(tx) = &*ORDERS.lock().unwrap() {
        let _ = tx.send(order);
    }
}

pub fn show(id: u64) {
    self::order(Order::Show(id));
}

pub fn close(id: u64) {
    self::order(Order::Close(id));
}

/// Copies a text, which stays when the panel closes.
pub fn copy(text: String) {
    self::order(Order::Copy(text));
}

/// The windows every time something changes, the last used first.
pub fn subscription() -> Subscription<Vec<Window>> {
    Subscription::run_with("ai-launcher-windows", |_| {
        stream::channel(8, async |mut out: mpsc::Sender<Vec<Window>>| {
            let (tx, mut rx) = mpsc::unbounded();
            std::thread::spawn(move || {
                if let Err(e) = follow(tx) {
                    eprintln!("ai-launcher: open windows cannot be listed: {e}");
                }
            });
            while let Some(windows) = rx.next().await {
                let _ = out.send(windows).await;
            }
            // Without them everything else still works.
            futures::future::pending::<()>().await;
        })
    })
}

struct Known {
    handle: Handle,
    window: Window,
}

struct Data {
    out: mpsc::UnboundedSender<Vec<Window>>,
    registry: RegistryState,
    info: ToplevelInfoState,
    manager: ToplevelManagerState,
    seats: SeatState,
    changed: HashSet<Handle>,
    /// The last used first.
    known: Vec<Known>,
    next: u64,
    clipboard: Option<Clipboard>,
    /// Made at the first copy and then kept: were it to go while the
    /// compositor sends it an offer, the connection would break.
    device: Option<Device>,
    qh: QueueHandle<Data>,
}

fn follow(out: mpsc::UnboundedSender<Vec<Window>>) -> Result<(), Box<dyn std::error::Error>> {
    let conn = Connection::connect_to_env()?;
    let (globals, queue) = registry_queue_init(&conn)?;
    let mut events = calloop::EventLoop::<Data>::try_new()?;
    let qh = queue.handle();
    events.handle().insert_source(WaylandSource::new(conn, queue), |_, q, data| q.dispatch_pending(data))?;
    let (tx, rx) = calloop::channel::channel();
    events.handle().insert_source(rx, |event, _, data| {
        if let calloop::channel::Event::Msg(order) = event {
            data.carry_out(order);
        }
    })?;
    let registry = RegistryState::new(&globals);
    let missing = "the compositor is not COSMIC's";
    let mut data = Data {
        out,
        seats: SeatState::new(&globals, &qh),
        info: ToplevelInfoState::try_new(&registry, &qh).ok_or(missing)?,
        manager: ToplevelManagerState::try_new(&registry, &qh).ok_or(missing)?,
        registry,
        changed: HashSet::new(),
        known: Vec::new(),
        next: 1,
        clipboard: globals.bind(&qh, 1..=1, ()).ok(),
        device: None,
        qh,
    };
    *ORDERS.lock().unwrap() = Some(tx);
    loop {
        events.dispatch(None, &mut data)?;
    }
}

impl Data {
    fn carry_out(&mut self, order: Order) {
        let id = match order {
            Order::Show(id) | Order::Close(id) => id,
            Order::Copy(text) => return self.copy(text),
        };
        let Some(known) = self.known.iter().find(|k| k.window.id == id) else { return };
        let Some(window) = self.info.info(&known.handle).and_then(|i| i.cosmic_toplevel.as_ref()) else { return };
        match order {
            Order::Copy(_) => {}
            Order::Show(_) => self.seats.seats().for_each(|seat| self.manager.manager.activate(window, &seat)),
            Order::Close(_) => self.manager.manager.close(window),
        }
    }

    fn copy(&mut self, text: String) {
        let (Some(clipboard), Some(seat)) = (&self.clipboard, self.seats.seats().next()) else {
            eprintln!("ai-launcher: the compositor has no clipboard to copy to");
            return;
        };
        let source = clipboard.create_data_source(&self.qh, Arc::new(text));
        for kind in ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING", "TEXT"] {
            source.offer(kind.into());
        }
        self.device.get_or_insert_with(|| clipboard.get_data_device(&seat, &self.qh, ())).set_selection(Some(&source));
    }

    fn update(&mut self) {
        let changed: Vec<Handle> = self.changed.drain().collect();
        for handle in changed {
            let at = self.known.iter().position(|k| k.handle == handle);
            let Some(info) = self.info.info(&handle) else {
                if let Some(at) = at {
                    self.known.remove(at);
                }
                continue;
            };
            let id = at.map_or(self.next, |at| self.known[at].window.id);
            let window = Window {
                id,
                app_id: info.app_id.clone(),
                title: info.title.clone(),
                active: info.state.contains(&State::Activated),
            };
            match at {
                Some(at) if window.active => {
                    let mut known = self.known.remove(at);
                    known.window = window;
                    self.known.insert(0, known);
                }
                Some(at) => self.known[at].window = window,
                None => {
                    self.next += 1;
                    let place = if window.active { 0 } else { self.known.len() };
                    self.known.insert(place, Known { handle, window });
                }
            }
        }
        let _ = self.out.unbounded_send(self.known.iter().map(|k| k.window.clone()).collect());
    }
}

impl Dispatch<Clipboard, ()> for Data {
    fn event(_: &mut Self, _: &Clipboard, _: <Clipboard as Proxy>::Event, (): &(), _: &Connection, _: &QueueHandle<Self>) {}
}

impl Dispatch<Offer, ()> for Data {
    fn event(_: &mut Self, _: &Offer, _: <Offer as Proxy>::Event, (): &(), _: &Connection, _: &QueueHandle<Self>) {}
}

impl Dispatch<Device, ()> for Data {
    fn event(_: &mut Self, _: &Device, event: device::Event, (): &(), _: &Connection, _: &QueueHandle<Self>) {
        // What others copy is not looked at.
        if let device::Event::Selection { id: Some(offer) } | device::Event::PrimarySelection { id: Some(offer) } = event {
            offer.destroy();
        }
    }
    event_created_child!(Data, Device, [device::EVT_DATA_OFFER_OPCODE => (Offer, ())]);
}

impl Dispatch<Source, Arc<String>> for Data {
    fn event(_: &mut Self, source: &Source, event: source::Event, text: &Arc<String>, _: &Connection, _: &QueueHandle<Self>) {
        match event {
            source::Event::Send { fd, .. } => {
                // The one that pastes may read slowly.
                let text = text.clone();
                std::thread::spawn(move || File::from(fd).write_all(text.as_bytes()));
            }
            source::Event::Cancelled => source.destroy(),
            _ => {}
        }
    }
}

impl ToplevelInfoHandler for Data {
    fn toplevel_info_state(&mut self) -> &mut ToplevelInfoState {
        &mut self.info
    }
    fn new_toplevel(&mut self, _: &Connection, _: &QueueHandle<Self>, handle: &Handle) {
        self.changed.insert(handle.clone());
    }
    fn update_toplevel(&mut self, _: &Connection, _: &QueueHandle<Self>, handle: &Handle) {
        self.changed.insert(handle.clone());
    }
    fn toplevel_closed(&mut self, _: &Connection, _: &QueueHandle<Self>, handle: &Handle) {
        self.changed.insert(handle.clone());
    }
    fn info_done(&mut self, _: &Connection, _: &QueueHandle<Self>) {
        self.update();
    }
}

impl ToplevelManagerHandler for Data {
    fn toplevel_manager_state(&mut self) -> &mut ToplevelManagerState {
        &mut self.manager
    }
    fn capabilities(&mut self, _: &Connection, _: &QueueHandle<Self>, _: Vec<WEnum<ZcosmicToplelevelManagementCapabilitiesV1>>) {}
}

impl SeatHandler for Data {
    fn seat_state(&mut self) -> &mut SeatState {
        &mut self.seats
    }
    fn new_seat(&mut self, _: &Connection, _: &QueueHandle<Self>, _: WlSeat) {}
    fn new_capability(&mut self, _: &Connection, _: &QueueHandle<Self>, _: WlSeat, _: sctk::seat::Capability) {}
    fn remove_capability(&mut self, _: &Connection, _: &QueueHandle<Self>, _: WlSeat, _: sctk::seat::Capability) {}
    fn remove_seat(&mut self, _: &Connection, _: &QueueHandle<Self>, _: WlSeat) {}
}

impl ProvidesRegistryState for Data {
    fn registry(&mut self) -> &mut RegistryState {
        &mut self.registry
    }
    sctk::registry_handlers!();
}

sctk::delegate_seat!(Data);
sctk::delegate_registry!(Data);
cctk::delegate_toplevel_info!(Data);
cctk::delegate_toplevel_manager!(Data);
