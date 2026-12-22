//! The agent's tools in words. The list itself comes from ai-log-admin; one
//! that is not here is shown by its own name and description.

use crate::words::tr;

/// Name, Swedish, English; the first nine change something.
const WORDS: [(&str, &str, &str); 47] = [
    ("actions__restart_service", "Starta om en tjänst", "Restart a service"),
    ("actions__connect_network", "Ansluta till ett sparat nätverk", "Connect to a saved network"),
    ("actions__disconnect_network", "Koppla från ett nätverk", "Disconnect a network"),
    ("actions__set_power_profile", "Byta energiprofil", "Change the power profile"),
    ("changes__edit_config", "Ändra i en inställningsfil", "Change a settings file"),
    ("changes__create_config", "Skapa en inställningsfil", "Create a settings file"),
    ("changes__undo_change", "Ångra en ändring", "Undo a change"),
    ("changes__install_package", "Installera ett paket", "Install a package"),
    ("snapshot__create_snapshot", "Ta en ögonblicksbild av systemet", "Take a snapshot of the system"),
    ("actions__rescan_wifi", "Söka efter wifi", "Scan for wifi"),
    ("systemd__list_units", "Se tjänsterna", "See the services"),
    ("systemd__failed_units", "Se tjänster som misslyckats", "See services that failed"),
    ("systemd__unit_status", "Se hur en tjänst mår", "See how a service is doing"),
    ("systemd__journal", "Läsa systemets logg", "Read the system's log"),
    ("systemd__boot_performance", "Se hur lång tid starten tog", "See how long the start took"),
    ("systemd__system_state", "Se systemets tillstånd", "See the state of the system"),
    ("systemd__health_check", "Köra hälsokollen", "Run the health check"),
    ("packages__list_packages", "Se installerade paket", "See installed packages"),
    ("packages__package_info", "Läsa om ett paket", "Read about a package"),
    ("packages__package_files", "Se ett pakets filer", "See a package's files"),
    ("packages__file_owner", "Se vilket paket en fil hör till", "See which package has a file"),
    ("packages__verify_package", "Kontrollera ett pakets filer", "Check a package's files"),
    ("packages__needs_rebuild", "Se paket som behöver byggas om", "See packages to rebuild"),
    ("packages__available_updates", "Se uppdateringar", "See updates"),
    ("packages__upstream_versions", "Se nya versioner uppströms", "See new upstream versions"),
    ("packages__security_advisories", "Läsa säkerhetsmeddelanden", "Read security advisories"),
    ("packages__flatpak_apps", "Se Flatpak-program", "See Flatpak programs"),
    ("network__network_status", "Se nätverkets tillstånd", "See the state of the network"),
    ("network__device_details", "Läsa om ett nätverkskort", "Read about a network card"),
    ("network__connections", "Se sparade nätverk", "See saved networks"),
    ("network__connection_details", "Läsa om ett sparat nätverk", "Read about a saved network"),
    ("network__wifi_networks", "Se wifi i närheten", "See nearby wifi"),
    ("network__firewall", "Se brandväggen", "See the firewall"),
    ("hardware__pci_devices", "Se datorns kort", "See the computer's cards"),
    ("hardware__gpus", "Se grafikkorten", "See the graphics cards"),
    ("hardware__usb_devices", "Se usb-enheter", "See USB devices"),
    ("hardware__temperatures", "Se temperaturer och fläktar", "See temperatures and fans"),
    ("hardware__battery", "Se batteriet", "See the battery"),
    ("hardware__disk_health", "Se hur diskarna mår", "See the health of the disks"),
    ("hardware__radios", "Se wifi- och Bluetooth-radio", "See wifi and Bluetooth radios"),
    ("hardware__power", "Se energiinställningar", "See power settings"),
    ("hardware__memory_and_disk", "Se minne och diskutrymme", "See memory and disk space"),
    ("hardware__printers", "Se skrivare", "See printers"),
    ("snapshot__list_snapshots", "Se ögonblicksbilder", "See snapshots"),
    ("snapshot__snapshot_changes", "Jämföra med en ögonblicksbild", "Compare with a snapshot"),
    ("snapshot__backup_status", "Se säkerhetskopiorna", "See the backups"),
    ("changes__read_config", "Läsa en inställningsfil", "Read a settings file"),
];
const CHANGES: usize = 9;

/// Whether the tool changes something. One that is not known counts as such.
pub fn changes(tool: &str) -> bool {
    !WORDS[CHANGES..].iter().any(|w| w.0 == tool)
        && !["changes__writable_files", "changes__list_changes", "changes__package_job"].contains(&tool)
}

pub fn title(tool: &str) -> String {
    match WORDS.iter().find(|w| w.0 == tool) {
        Some((_, sv, en)) => tr(sv, en).to_string(),
        None => match tool {
            "changes__writable_files" => tr("Se vilka filer den får ändra", "See which files it may change").into(),
            "changes__list_changes" => tr("Se sina egna ändringar", "See its own changes").into(),
            "changes__package_job" => tr("Följa en installation", "Follow an installation").into(),
            _ => tool.split_once("__").map_or(tool, |t| t.1).replace('_', " "),
        },
    }
}

/// What the worst can be when it runs without asking.
pub fn risk(tool: &str) -> &'static str {
    match tool {
        "actions__restart_service" => tr(
            "Det som använder tjänsten avbryts en stund. Skrivbordet, inloggningen och agentens egna tjänster är undantagna.",
            "What uses the service is interrupted. The desktop, the login and the agent's own services are left out.",
        ),
        "actions__connect_network" => tr("Bara nätverk som du redan har sparat.", "Only networks you have already saved."),
        "actions__disconnect_network" => tr("Du kan bli utan nät, eller utan ditt VPN.", "You can lose the network, or your VPN."),
        "actions__set_power_profile" => tr("Datorn kan bli långsammare eller varmare.", "The computer can become slower or warmer."),
        "changes__edit_config" | "changes__create_config" => tr(
            "Bara de filer som regeln räknar upp, och varje ändring går att ångra här.",
            "Only the files the rule lists, and every change can be undone here.",
        ),
        "changes__undo_change" => tr("En ändring du ville ha kan försvinna.", "A change you wanted can disappear."),
        "changes__install_package" => tr(
            "Bygger och installerar med root. Kan ta lång tid och byta ut program du använder.",
            "Builds and installs as root. Can take long and replace programs you use.",
        ),
        "snapshot__create_snapshot" => tr("Lägger bara till: högst en i minuten.", "Only adds: at most one a minute."),
        _ => "",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_changes_and_what_only_reads() {
        assert!(changes("changes__edit_config") && changes("snapshot__create_snapshot"));
        assert!(!changes("actions__rescan_wifi") && !changes("changes__list_changes"));
        assert!(changes("something__new"), "unknown tools count as changing");
        assert_eq!(title("something__do_it"), "do it");
        for w in WORDS.iter().take(CHANGES) {
            assert!(!risk(w.0).is_empty(), "{}", w.0);
        }
    }

    /// The table agrees with the servers' own marks.
    #[test]
    fn every_tool_of_ours_has_words() {
        let dir = concat!(env!("CARGO_MANIFEST_DIR"), "/../src/ai_agent");
        let Ok(files) = std::fs::read_dir(dir) else { return }; // built from a package
        let mut n = 0;
        for f in files.flatten() {
            let name = f.file_name().into_string().unwrap();
            let Some(server) = name.strip_prefix("mcp_").and_then(|s| s.strip_suffix(".py")) else { continue };
            let text = std::fs::read_to_string(f.path()).unwrap();
            for part in text.split("@server.tool(").skip(1) {
                let (mark, rest) = part.split_once("def ").unwrap();
                let tool = format!("{server}__{}", rest.split('(').next().unwrap());
                let reads = mark.contains("READ_ONLY") || mark.contains("HARMLESS");
                assert_eq!(changes(&tool), !reads, "{tool}");
                assert_ne!(title(&tool), tool.split_once("__").unwrap().1.replace('_', " "), "{tool} has no words");
                n += 1;
            }
        }
        assert!(n > 40, "{n} tools found");
    }
}
