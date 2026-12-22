//! What the computer is doing right now, read from /proc and /sys as an
//! ordinary user. Rates (CPU, disk, network) are the difference between two
//! samples, so the first sample has none.
//!
//! Nothing here may wake a sleeping graphics card: a card that is runtime
//! suspended is only asked for its state, which the kernel answers itself.

use std::{
    collections::HashMap,
    fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};

use crate::procs::{self, Proc};

/// How long an idle NVIDIA card is left alone, so that it can fall asleep:
/// nvidia-smi keeps it awake.
const NVIDIA_REST: Duration = Duration::from_secs(30);

#[derive(Debug, Clone, Default)]
pub struct Snapshot {
    /// There was a sample before this one, so the rates are real.
    pub rates: bool,
    pub cpu: Cpu,
    pub mem: Memory,
    pub disks: Vec<Disk>,
    pub mounts: Vec<Mount>,
    pub nets: Vec<Net>,
    pub gpus: Vec<Gpu>,
    pub sensors: Vec<Sensor>,
    pub batteries: Vec<Battery>,
    pub on_ac: Option<bool>,
    pub procs: Vec<Proc>,
    pub uptime: u64,
}

#[derive(Debug, Clone, Default)]
pub struct Cpu {
    pub model: String,
    /// Percent of the whole processor.
    pub total: f32,
    pub cores: Vec<f32>,
    pub mhz: Option<u32>,
    pub temp: Option<f32>,
    pub load: [f32; 3],
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Memory {
    pub total: u64,
    pub available: u64,
    pub cached: u64,
    pub swap_total: u64,
    pub swap_free: u64,
    /// Compressed swap in memory: bytes stored and bytes they take.
    pub zram: Option<(u64, u64)>,
    /// Percent of the last 10 seconds that something waited for memory.
    pub pressure: Option<f32>,
}

impl Memory {
    pub fn used(&self) -> u64 {
        self.total.saturating_sub(self.available)
    }
    pub fn used_percent(&self) -> f32 {
        percent(self.used(), self.total)
    }
    pub fn swap_used(&self) -> u64 {
        self.swap_total.saturating_sub(self.swap_free)
    }
    pub fn swap_percent(&self) -> f32 {
        percent(self.swap_used(), self.swap_total)
    }
}

#[derive(Debug, Clone, Default)]
pub struct Disk {
    pub name: String,
    pub model: String,
    pub size: u64,
    pub read: f64,
    pub write: f64,
    /// Percent of the time the disk had something to do.
    pub busy: f32,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Mount {
    pub path: String,
    pub fstype: String,
    pub size: u64,
    pub free: u64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum NetKind {
    Wifi,
    Wired,
    Virtual,
}

#[derive(Debug, Clone)]
pub struct Net {
    pub name: String,
    pub kind: NetKind,
    pub up: bool,
    pub rx: f64,
    pub tx: f64,
    pub rx_total: u64,
    pub tx_total: u64,
}

#[derive(Debug, Clone, Default)]
pub struct Gpu {
    pub slot: String,
    pub name: String,
    pub driver: String,
    pub suspended: bool,
    pub usage: Option<f32>,
    pub vram_used: Option<u64>,
    pub vram_total: Option<u64>,
    pub temp: Option<f32>,
    pub watts: Option<f32>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Sensor {
    pub chip: String,
    pub label: String,
    pub reading: Reading,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Reading {
    Celsius(f32, Option<f32>),
    Rpm(u32),
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Battery {
    pub name: String,
    pub percent: u32,
    pub status: String,
    pub watts: Option<f32>,
    /// Full capacity in percent of what it was new.
    pub health: Option<f32>,
    pub cycles: Option<u32>,
    pub limit: Option<u32>,
    /// Seconds until empty or full at the present rate.
    pub left: Option<u64>,
}

fn percent(part: u64, whole: u64) -> f32 {
    if whole == 0 { 0.0 } else { (part as f64 / whole as f64 * 100.0) as f32 }
}

pub fn read(path: impl AsRef<Path>) -> Option<String> {
    fs::read_to_string(path).ok().map(|s| s.trim().to_string())
}

fn read_num<T: std::str::FromStr>(path: impl AsRef<Path>) -> Option<T> {
    read(path)?.parse().ok()
}

/// The entries of a directory, sorted; none when it is missing.
fn entries(dir: impl AsRef<Path>) -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> =
        fs::read_dir(dir).into_iter().flatten().flatten().map(|e| e.path()).collect();
    out.sort();
    out
}

fn file_name(path: &Path) -> String {
    path.file_name().unwrap_or_default().to_string_lossy().into_owned()
}

fn link_name(path: impl AsRef<Path>) -> Option<String> {
    fs::read_link(path).ok().map(|p| file_name(&p))
}

struct NvidiaRead {
    at: Instant,
    gpu: Gpu,
}

pub struct Sampler {
    proc_dir: PathBuf,
    sys_dir: PathBuf,
    last: Option<Instant>,
    cpu_before: Vec<(u64, u64)>,
    disk_before: HashMap<String, [u64; 3]>,
    net_before: HashMap<String, (u64, u64)>,
    cpu_model: String,
    gpu_names: HashMap<String, String>,
    nvidia: HashMap<String, NvidiaRead>,
    procs: procs::Table,
}

impl Sampler {
    /// AI_MONITOR_PROC and AI_MONITOR_SYS: other directories than /proc and
    /// /sys, for tests.
    pub fn from_env() -> Self {
        let dir = |key, default: &str| std::env::var_os(key).map_or(default.into(), PathBuf::from);
        Self::new(dir("AI_MONITOR_PROC", "/proc"), dir("AI_MONITOR_SYS", "/sys"))
    }

    pub fn new(proc_dir: PathBuf, sys_dir: PathBuf) -> Self {
        Self {
            procs: procs::Table::new(proc_dir.clone()),
            proc_dir,
            sys_dir,
            last: None,
            cpu_before: Vec::new(),
            disk_before: HashMap::new(),
            net_before: HashMap::new(),
            cpu_model: String::new(),
            gpu_names: HashMap::new(),
            nvidia: HashMap::new(),
        }
    }

    /// `gpu_details`: also ask an NVIDIA card that is awake, through
    /// nvidia-smi, and look for the programs that keep it awake.
    pub fn sample(&mut self, gpu_details: bool) -> Snapshot {
        let now = Instant::now();
        // Rates need the time between the samples.
        let seconds = self.last.map(|t| now.duration_since(t).as_secs_f64()).filter(|s| *s > 0.0);
        self.last = Some(now);
        let cpu = self.cpu();
        let (batteries, on_ac) = self.batteries();
        Snapshot {
            rates: seconds.is_some(),
            procs: self.procs.read(seconds, cpu.cores.len().max(1), gpu_details),
            cpu,
            mem: self.memory(),
            disks: self.disks(seconds),
            mounts: self.mounts(),
            nets: self.nets(seconds),
            gpus: self.gpus(gpu_details),
            sensors: self.sensors(),
            batteries,
            on_ac,
            uptime: read(self.proc_dir.join("uptime"))
                .and_then(|s| s.split('.').next().and_then(|s| s.parse().ok()))
                .unwrap_or(0),
        }
    }

    fn cpu(&mut self) -> Cpu {
        if self.cpu_model.is_empty() {
            self.cpu_model = read(self.proc_dir.join("cpuinfo"))
                .and_then(|t| {
                    t.lines()
                        .find(|l| l.starts_with("model name"))
                        .and_then(|l| l.split_once(':'))
                        .map(|(_, v)| v.trim().to_string())
                })
                .unwrap_or_default();
        }
        let times = cpu_times(&read(self.proc_dir.join("stat")).unwrap_or_default());
        let mut shares = times.iter().enumerate().map(|(i, &(busy, all))| {
            let (busy0, all0) = self.cpu_before.get(i).copied().unwrap_or((busy, all));
            percent(busy.saturating_sub(busy0), all.saturating_sub(all0)).min(100.0)
        });
        let total = shares.next().unwrap_or(0.0);
        let cores = shares.collect();
        self.cpu_before = times;
        let freqs: Vec<u64> = entries(self.sys_dir.join("devices/system/cpu"))
            .iter()
            .filter_map(|c| read_num(c.join("cpufreq/scaling_cur_freq")))
            .collect();
        let mhz = freqs.iter().max().map(|khz| (khz / 1000) as u32);
        let mut load = [0.0; 3];
        for (slot, word) in
            load.iter_mut().zip(read(self.proc_dir.join("loadavg")).unwrap_or_default().split(' '))
        {
            *slot = word.parse().unwrap_or(0.0);
        }
        Cpu { model: self.cpu_model.clone(), total, cores, mhz, temp: self.cpu_temp(), load }
    }

    fn cpu_temp(&self) -> Option<f32> {
        entries(self.sys_dir.join("class/hwmon"))
            .iter()
            .find(|h| {
                read(h.join("name")).is_some_and(|n| ["k10temp", "zenpower", "coretemp"].contains(&n.as_str()))
            })
            .and_then(|h| read_num::<f32>(h.join("temp1_input")))
            .map(|m| m / 1000.0)
    }

    fn memory(&self) -> Memory {
        let mut mem = parse_meminfo(&read(self.proc_dir.join("meminfo")).unwrap_or_default());
        for dev in entries(self.sys_dir.join("block")) {
            if file_name(&dev).starts_with("zram")
                && let Some((stored, taken)) = read(dev.join("mm_stat")).and_then(|t| {
                    let mut f = t.split_whitespace().map(|w| w.parse::<u64>().ok());
                    let stored = f.next()??;
                    f.next()?;
                    Some((stored, f.next()??))
                })
            {
                let (s, t) = mem.zram.unwrap_or((0, 0));
                mem.zram = Some((s + stored, t + taken));
            }
        }
        mem.pressure = read(self.proc_dir.join("pressure/memory")).and_then(|t| {
            t.lines()
                .find_map(|l| l.strip_prefix("some avg10="))
                .and_then(|l| l.split(' ').next().and_then(|v| v.parse().ok()))
        });
        mem
    }

    fn disks(&mut self, seconds: Option<f64>) -> Vec<Disk> {
        let mut out = Vec::new();
        for dev in entries(self.sys_dir.join("block")) {
            // Real disks have a device behind them; zram, loop and dm have not.
            if !dev.join("device").exists() {
                continue;
            }
            let name = file_name(&dev);
            let stat: Vec<u64> = read(dev.join("stat"))
                .unwrap_or_default()
                .split_whitespace()
                .map(|w| w.parse().unwrap_or(0))
                .collect();
            if stat.len() < 10 {
                continue;
            }
            // Sectors are always 512 bytes here (Documentation/block/stat.rst).
            let now = [stat[2] * 512, stat[6] * 512, stat[9]];
            let before = self.disk_before.insert(name.clone(), now).unwrap_or(now);
            let rate = |i: usize| {
                seconds.map_or(0.0, |s| now[i].saturating_sub(before[i]) as f64 / s)
            };
            out.push(Disk {
                model: read(dev.join("device/model")).unwrap_or_default(),
                size: read_num::<u64>(dev.join("size")).unwrap_or(0) * 512,
                read: rate(0),
                write: rate(1),
                busy: (rate(2) / 10.0).min(100.0) as f32,
                name,
            });
        }
        out
    }

    fn mounts(&self) -> Vec<Mount> {
        let text = read(self.proc_dir.join("self/mounts")).unwrap_or_default();
        parse_mounts(&text)
            .into_iter()
            .filter_map(|(path, fstype)| {
                let st = rustix::fs::statvfs(path.as_str()).ok()?;
                Some(Mount {
                    path,
                    fstype,
                    size: st.f_blocks * st.f_frsize,
                    free: st.f_bavail * st.f_frsize,
                })
            })
            .filter(|m| m.size > 0)
            .collect()
    }

    fn nets(&mut self, seconds: Option<f64>) -> Vec<Net> {
        let mut out = Vec::new();
        for dev in entries(self.sys_dir.join("class/net")) {
            let name = file_name(&dev);
            if name == "lo" {
                continue;
            }
            let count = |f: &str| read_num::<u64>(dev.join("statistics").join(f)).unwrap_or(0);
            let now = (count("rx_bytes"), count("tx_bytes"));
            let before = self.net_before.insert(name.clone(), now).unwrap_or(now);
            let rate = |a: u64, b: u64| seconds.map_or(0.0, |s| a.saturating_sub(b) as f64 / s);
            let kind = if dev.join("wireless").exists() || dev.join("phy80211").exists() {
                NetKind::Wifi
            } else if dev.join("device").exists() {
                NetKind::Wired
            } else {
                NetKind::Virtual
            };
            out.push(Net {
                kind,
                up: read(dev.join("operstate")).is_some_and(|s| s == "up"),
                rx: rate(now.0, before.0),
                tx: rate(now.1, before.1),
                rx_total: now.0,
                tx_total: now.1,
                name,
            });
        }
        // Connected ones first, then real cards before virtual ones.
        out.sort_by_key(|n| (!n.up, n.kind == NetKind::Virtual));
        out
    }

    fn gpus(&mut self, details: bool) -> Vec<Gpu> {
        let mut out = Vec::new();
        for dev in entries(self.sys_dir.join("bus/pci/devices")) {
            if !read(dev.join("class")).is_some_and(|c| c.starts_with("0x03")) {
                continue;
            }
            let slot = file_name(&dev);
            let name = self.gpu_name(&slot, &dev);
            let mut gpu = Gpu {
                driver: link_name(dev.join("driver")).unwrap_or_default(),
                suspended: suspended(&dev),
                name,
                slot,
                ..Default::default()
            };
            if gpu.suspended {
                self.nvidia.remove(&gpu.slot);
            } else if gpu.driver == "nvidia" {
                if details {
                    self.ask_nvidia(&mut gpu);
                }
            } else {
                gpu.usage = read_num(dev.join("gpu_busy_percent"));
                gpu.vram_used = read_num(dev.join("mem_info_vram_used"));
                gpu.vram_total = read_num(dev.join("mem_info_vram_total"));
                if let Some(h) = entries(dev.join("hwmon")).first() {
                    gpu.temp = read_num::<f32>(h.join("temp1_input")).map(|m| m / 1000.0);
                    gpu.watts = read_num::<f32>(h.join("power1_average"))
                        .or_else(|| read_num(h.join("power1_input")))
                        .map(|u| u / 1e6);
                }
            }
            out.push(gpu);
        }
        out
    }

    fn gpu_name(&mut self, slot: &str, dev: &Path) -> String {
        if let Some(n) = self.gpu_names.get(slot) {
            return n.clone();
        }
        let id = |f: &str| read(dev.join(f)).unwrap_or_default().trim_start_matches("0x").to_string();
        let (vendor, device) = (id("vendor"), id("device"));
        let name = ["/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids"]
            .iter()
            .find_map(|p| fs::read(p).ok())
            .and_then(|t| pci_name(&String::from_utf8_lossy(&t), &vendor, &device))
            .unwrap_or_else(|| format!("{vendor}:{device}"));
        self.gpu_names.insert(slot.to_string(), name.clone());
        name
    }

    fn ask_nvidia(&mut self, gpu: &mut Gpu) {
        if let Some(old) = self.nvidia.get(&gpu.slot)
            && old.gpu.usage.unwrap_or(0.0) == 0.0
            && old.at.elapsed() < NVIDIA_REST
        {
            fill(gpu, &old.gpu);
            return;
        }
        let answer = Command::new("nvidia-smi")
            .arg(format!("--id={}", gpu.slot))
            .arg("--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,name")
            .arg("--format=csv,noheader,nounits")
            .stdin(Stdio::null())
            .output()
            .ok()
            .filter(|o| o.status.success())
            .map(|o| parse_nvidia(&String::from_utf8_lossy(&o.stdout)))
            .unwrap_or_default();
        fill(gpu, &answer);
        // The card keeps its name while it sleeps too.
        self.gpu_names.insert(gpu.slot.clone(), gpu.name.clone());
        self.nvidia.insert(gpu.slot.clone(), NvidiaRead { at: Instant::now(), gpu: answer });
    }

    fn sensors(&self) -> Vec<Sensor> {
        let mut out = Vec::new();
        for h in entries(self.sys_dir.join("class/hwmon")) {
            // Reading a sleeping card's sensors would wake it.
            if suspended(&h.join("device")) {
                continue;
            }
            let chip = read(h.join("name")).unwrap_or_default();
            for f in entries(&h) {
                let file = file_name(&f);
                let Some(base) = file.strip_suffix("_input") else { continue };
                let reading = if base.starts_with("temp") {
                    let limit = read_num::<f32>(h.join(format!("{base}_crit")))
                        .map(|m| m / 1000.0)
                        .filter(|c| *c > 0.0 && *c < 200.0);
                    read_num::<f32>(&f).map(|m| Reading::Celsius(m / 1000.0, limit))
                } else if base.starts_with("fan") {
                    read_num(&f).map(Reading::Rpm)
                } else {
                    None
                };
                if let Some(reading) = reading {
                    let label = read(h.join(format!("{base}_label"))).unwrap_or_else(|| base.to_string());
                    out.push(Sensor { chip: chip.clone(), label, reading });
                }
            }
        }
        out
    }

    fn batteries(&self) -> (Vec<Battery>, Option<bool>) {
        let (mut out, mut ac) = (Vec::new(), None);
        for ps in entries(self.sys_dir.join("class/power_supply")) {
            match read(ps.join("type")).as_deref() {
                Some("Mains") => ac = read(ps.join("online")).map(|v| v == "1"),
                // Mice and headsets report their own batteries with this scope.
                Some("Battery") if read(ps.join("scope")).as_deref() != Some("Device") => {
                    out.push(battery(&ps))
                }
                _ => {}
            }
        }
        (out, ac)
    }
}

fn battery(ps: &Path) -> Battery {
    let get = |f: &str| read_num::<f64>(ps.join(f));
    let either = |a: &str, b: &str| get(a).or_else(|| get(b));
    let status = read(ps.join("status")).unwrap_or_default();
    let full = either("energy_full", "charge_full");
    let now = either("energy_now", "charge_now");
    // energy_* in µWh with power_now in µW, or charge_* in µAh with current_now in µA.
    let flow = either("power_now", "current_now").map(f64::abs).filter(|f| *f > 0.0);
    let left = match (status.as_str(), now, full, flow) {
        ("Discharging", Some(n), _, Some(f)) => Some(n / f * 3600.0),
        ("Charging", Some(n), Some(full), Some(f)) => Some((full - n).max(0.0) / f * 3600.0),
        _ => None,
    };
    Battery {
        name: file_name(ps),
        percent: read_num(ps.join("capacity")).unwrap_or(0),
        watts: get("power_now")
            .or_else(|| Some(get("current_now")? * get("voltage_now")? / 1e6))
            .map(|u| (u.abs() / 1e6) as f32),
        health: full
            .zip(either("energy_full_design", "charge_full_design"))
            .filter(|(_, d)| *d > 0.0)
            .map(|(f, d)| (f / d * 100.0) as f32),
        cycles: read_num(ps.join("cycle_count")).filter(|c| *c > 0),
        limit: read_num(ps.join("charge_control_end_threshold")).filter(|l| *l < 100),
        left: left.map(|s| s as u64).filter(|s| *s < 100 * 3600),
        status,
    }
}

fn suspended(dev: &Path) -> bool {
    read(dev.join("power/runtime_status")).is_some_and(|s| s == "suspended" || s == "suspending")
}

fn fill(gpu: &mut Gpu, from: &Gpu) {
    gpu.usage = from.usage;
    gpu.vram_used = from.vram_used;
    gpu.vram_total = from.vram_total;
    gpu.temp = from.temp;
    gpu.watts = from.watts;
    if !from.name.is_empty() {
        gpu.name = from.name.clone();
    }
}

/// One line of nvidia-smi's answer: "0, 12, 8151, 40, 5.12, NVIDIA GeForce
/// RTX 5060 Laptop GPU"; a value the card does not have is written "[N/A]".
fn parse_nvidia(text: &str) -> Gpu {
    let v: Vec<Option<f32>> =
        text.lines().next().unwrap_or("").split(',').map(|w| w.trim().parse().ok()).collect();
    let at = |i: usize| v.get(i).copied().flatten();
    let mib = |i: usize| at(i).map(|m| (f64::from(m) * 1_048_576.0) as u64);
    Gpu {
        usage: at(0),
        vram_used: mib(1),
        vram_total: mib(2),
        temp: at(3),
        watts: at(4),
        name: text.lines().next().and_then(|l| l.splitn(6, ',').nth(5)).unwrap_or("").trim().to_string(),
        ..Default::default()
    }
}

/// (busy, all) of the whole processor and then of each core.
fn cpu_times(stat: &str) -> Vec<(u64, u64)> {
    stat.lines()
        .take_while(|l| l.starts_with("cpu"))
        .map(|l| {
            // user nice system idle iowait irq softirq steal; the guest times
            // after them are already counted in user and nice.
            let f: Vec<u64> =
                l.split_whitespace().skip(1).take(8).map(|w| w.parse().unwrap_or(0)).collect();
            let all: u64 = f.iter().sum();
            let idle: u64 = f.iter().skip(3).take(2).sum();
            (all - idle, all)
        })
        .collect()
}

fn parse_meminfo(text: &str) -> Memory {
    let mut mem = Memory::default();
    for line in text.lines() {
        let Some((key, rest)) = line.split_once(':') else { continue };
        let bytes = rest.split_whitespace().next().and_then(|w| w.parse::<u64>().ok()).unwrap_or(0) * 1024;
        match key {
            "MemTotal" => mem.total = bytes,
            "MemAvailable" => mem.available = bytes,
            "Cached" | "Buffers" | "SReclaimable" => mem.cached += bytes,
            "SwapTotal" => mem.swap_total = bytes,
            "SwapFree" => mem.swap_free = bytes,
            _ => {}
        }
    }
    mem
}

/// The mounted disks, one line per file system: the subvolumes of a btrfs
/// share its space, so only the first mount (/) is listed.
fn parse_mounts(text: &str) -> Vec<(String, String)> {
    let mut seen = Vec::new();
    let mut out = Vec::new();
    for line in text.lines() {
        let mut w = line.split(' ');
        let (Some(dev), Some(path), Some(fstype)) = (w.next(), w.next(), w.next()) else { continue };
        // Read-only images are always full, which says nothing.
        let image = ["squashfs", "erofs", "iso9660"].contains(&fstype);
        if !dev.starts_with("/dev/") || dev.starts_with("/dev/loop") || image || seen.contains(&dev) {
            continue;
        }
        seen.push(dev);
        // Spaces and tabs are written as octal (proc_pid_mounts(5)).
        let path = path.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\");
        out.push((path, fstype.to_string()));
    }
    out
}

/// "GeForce RTX 5060 Max-Q / Mobile" from hwdata's pci.ids, or the vendor's
/// name when the device is too new for the list.
fn pci_name(ids: &str, vendor: &str, device: &str) -> Option<String> {
    let mut lines = ids.lines().skip_while(|l| !(l.starts_with(vendor) && l[vendor.len()..].starts_with("  ")));
    let vendor_name = lines.next()?.split_once("  ")?.1.to_string();
    let found = lines
        .take_while(|l| l.starts_with('\t') || l.starts_with('#') || l.is_empty())
        .filter(|l| !l.starts_with("\t\t"))
        .find_map(|l| l.trim_start().strip_prefix(device)?.strip_prefix("  ").map(str::to_string));
    let Some(name) = found else { return Some(vendor_name) };
    // "GB206M [GeForce RTX 5060 ...]": the name people know is in brackets.
    Some(match (name.find('['), name.rfind(']')) {
        (Some(a), Some(b)) if a < b => name[a + 1..b].to_string(),
        _ => name,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("ai-monitor-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn put(path: PathBuf, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    #[test]
    fn cpu_time_without_double_counting_guests() {
        let t = cpu_times("cpu  100 0 50 800 50 0 0 0 40 0\ncpu0 1 0 1 8 0 0 0 0 0 0\nintr 5\n");
        assert_eq!(t, vec![(150, 1000), (2, 10)]);
    }

    #[test]
    fn cpu_and_disk_rates_between_two_samples() {
        let d = dir("rates");
        let (p, s) = (d.join("proc"), d.join("sys"));
        put(p.join("stat"), "cpu  0 0 0 100\ncpu0 0 0 0 50\ncpu1 0 0 0 50\n");
        put(s.join("block/nvme0n1/stat"), "0 0 0 0 0 0 0 0 0 0 0");
        put(s.join("block/nvme0n1/size"), "1000215216");
        put(s.join("block/nvme0n1/device/model"), "SKHynix  ");
        put(s.join("block/zram0/stat"), "0 0 9 0 0 0 9 0 0 9 9");
        put(s.join("block/zram0/mm_stat"), "4000 1000 1200 0 0 0 0 0 0");
        let mut m = Sampler::new(p.clone(), s.clone());
        let first = m.sample(false);
        assert!(!first.rates);
        assert_eq!(first.cpu.total, 0.0);
        assert_eq!(first.disks.len(), 1);
        assert_eq!(first.disks[0].read, 0.0);
        assert_eq!(first.disks[0].model, "SKHynix");
        assert_eq!(first.mem.zram, Some((4000, 1200)));
        put(p.join("stat"), "cpu  50 0 0 150\ncpu0 50 0 0 50\ncpu1 0 0 0 100\n");
        put(s.join("block/nvme0n1/stat"), "0 0 2000 0 0 0 0 0 0 0 0");
        m.last = Instant::now().checked_sub(Duration::from_secs(2));
        let next = m.sample(false);
        assert!(next.rates);
        assert_eq!(next.cpu.total, 50.0);
        assert_eq!(next.cpu.cores, vec![100.0, 0.0]);
        assert!((next.disks[0].read - 512_000.0).abs() < 5_000.0, "{}", next.disks[0].read);
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn a_sleeping_card_is_left_alone() {
        let d = dir("gpu");
        let s = d.join("sys");
        let pci = s.join("bus/pci/devices");
        put(pci.join("0000:01:00.0/class"), "0x030000");
        put(pci.join("0000:01:00.0/power/runtime_status"), "suspended");
        put(pci.join("0000:01:00.0/gpu_busy_percent"), "77");
        put(pci.join("0000:05:00.0/class"), "0x030000");
        put(pci.join("0000:05:00.0/power/runtime_status"), "active");
        put(pci.join("0000:05:00.0/gpu_busy_percent"), "12");
        put(pci.join("0000:05:00.0/hwmon/hwmon3/power1_average"), "8000000");
        put(pci.join("0000:06:00.0/class"), "0x040300");
        put(s.join("class/hwmon/hwmon1/name"), "amdgpu");
        put(s.join("class/hwmon/hwmon1/temp1_input"), "40000");
        put(s.join("class/hwmon/hwmon1/device/power/runtime_status"), "suspended");
        put(s.join("class/hwmon/hwmon2/name"), "k10temp");
        put(s.join("class/hwmon/hwmon2/temp1_input"), "51500");
        put(s.join("class/hwmon/hwmon2/temp1_label"), "Tctl");
        let snap = Sampler::new(d.join("proc"), s).sample(true);
        assert_eq!(snap.gpus.len(), 2);
        assert!(snap.gpus[0].suspended);
        assert_eq!(snap.gpus[0].usage, None);
        assert_eq!(snap.gpus[1].usage, Some(12.0));
        assert_eq!(snap.gpus[1].watts, Some(8.0));
        assert_eq!(snap.cpu.temp, Some(51.5));
        assert_eq!(snap.sensors, vec![Sensor {
            chip: "k10temp".into(),
            label: "Tctl".into(),
            reading: Reading::Celsius(51.5, None),
        }]);
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn nvidia_smi_answers() {
        let g = parse_nvidia("3, 512, 8151, 41, 5.12, NVIDIA GeForce RTX 5060 Laptop GPU\n");
        assert_eq!(g.name, "NVIDIA GeForce RTX 5060 Laptop GPU");
        assert_eq!((g.usage, g.temp, g.watts), (Some(3.0), Some(41.0), Some(5.12)));
        assert_eq!(g.vram_used, Some(512 * 1024 * 1024));
        let g = parse_nvidia("[N/A], 1, 2, 40, [N/A]");
        assert_eq!((g.usage, g.watts, g.temp), (None, None, Some(40.0)));
        assert_eq!(parse_nvidia("").usage, None);
    }

    #[test]
    fn one_line_per_file_system() {
        let text = "/dev/nvme0n1p3 / btrfs rw 0 0\nproc /proc proc rw 0 0\n\
                    /dev/nvme0n1p3 /home btrfs rw 0 0\n/dev/nvme0n1p1 /boot/efi vfat rw 0 0\n\
                    /dev/loop0 /mnt ext4 ro 0 0\n/dev/sr0 /cd iso9660 ro 0 0\n/dev/sda1 /run/media/me/My\\040disk ext4 rw 0 0\n";
        let paths: Vec<String> = parse_mounts(text).into_iter().map(|m| m.0).collect();
        assert_eq!(paths, ["/", "/boot/efi", "/run/media/me/My disk"]);
    }

    #[test]
    fn card_names() {
        let ids = "1002  AMD\n\t150e  Strix [Radeon 880M / 890M]\n\t\t1002 0124  Board\n\
                   10de  NVIDIA Corporation\n\t2d19  GB206M [GeForce RTX 5060 Max-Q / Mobile]\n";
        assert_eq!(pci_name(ids, "10de", "2d19").unwrap(), "GeForce RTX 5060 Max-Q / Mobile");
        assert_eq!(pci_name(ids, "1002", "ffff").unwrap(), "AMD");
        assert_eq!(pci_name(ids, "8086", "1"), None);
    }

    #[test]
    fn battery_time_left_and_health() {
        let d = dir("bat");
        for (f, v) in [
            ("type", "Battery"), ("status", "Discharging"), ("capacity", "50"),
            ("energy_now", "30000000"), ("energy_full", "60000000"),
            ("energy_full_design", "80000000"), ("power_now", "15000000"), ("cycle_count", "12"),
        ] {
            put(d.join("class/power_supply/BAT0").join(f), v);
        }
        put(d.join("class/power_supply/mouse/type"), "Battery");
        put(d.join("class/power_supply/mouse/scope"), "Device");
        put(d.join("class/power_supply/AC/type"), "Mains");
        put(d.join("class/power_supply/AC/online"), "0");
        let snap = Sampler::new(d.join("proc"), d.clone()).sample(false);
        assert_eq!(snap.on_ac, Some(false));
        assert_eq!(snap.batteries.len(), 1);
        let b = &snap.batteries[0];
        assert_eq!((b.left, b.health, b.watts, b.limit), (Some(7200), Some(75.0), Some(15.0), None));
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn memory_figures() {
        let m = parse_meminfo("MemTotal: 1000 kB\nMemAvailable: 250 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n");
        assert_eq!(m.used_percent(), 75.0);
        assert_eq!(m.swap_percent(), 0.0);
    }
}
