#!/usr/bin/bash
# Install the system AI agent on the finished LFS system (run as root).
# Requires: Python 3 (LFS), make-ca (TLS certificates), systemd, and goose
# installed with `lpkg install goose`.
#
#   sudo ./system/install-agent.sh
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
sys="$repo/system"
venv=/opt/ai/venv

if [ "$(id -u)" -ne 0 ]; then
    echo "install-agent.sh: must be run as root" >&2
    exit 1
fi

# In the build's chroot (docs/installation.md) systemd is not running: units
# are enabled but not started, and what is unique to the machine is made by
# ai-firstboot.service at the first start.
if [ -d /run/systemd/system ]; then
    booted=yes; now=--now
else
    booted=no; now=
    echo "(systemd is not running: in a chroot, units are enabled for the first start)"
fi

echo "==> system user 'ai'"
# LFS builds systemd with -D sysusers=false; docs/bygglista.md (fas 3)
# turns it on when systemd is rebuilt for PAM.
command -v systemd-sysusers >/dev/null || {
    echo "systemd-sysusers is missing: rebuild systemd with -D sysusers=true (docs/bygglista.md, fas 3)" >&2
    exit 1; }
install -Dm644 "$sys/sysusers.d/ai.conf" /usr/lib/sysusers.d/ai.conf
systemd-sysusers ai.conf

echo "==> Python environment in $venv"
python3 -m venv "$venv"
"$venv/bin/pip" install --upgrade "$repo/agent"

echo "==> configuration"
install -d -m 0755 /etc/ai
install -d -m 0700 /etc/ai/credentials
if [ ! -e /etc/ai/agent.toml ]; then
    install -m 0644 "$sys/ai/agent.toml" /etc/ai/agent.toml
else
    install -m 0644 "$sys/ai/agent.toml" /etc/ai/agent.toml.new
    echo "    /etc/ai/agent.toml exists; new version in /etc/ai/agent.toml.new"
fi
install -d -m 0700 -o ai -g ai /var/lib/ai /var/lib/ai/.config /var/lib/ai/.config/goose
if [ ! -e /var/lib/ai/.config/goose/config.yaml ]; then
    install -m 0600 -o ai -g ai "$sys/goose/config.yaml" /var/lib/ai/.config/goose/config.yaml
elif ! cmp -s "$sys/goose/config.yaml" /var/lib/ai/.config/goose/config.yaml; then
    install -m 0600 -o ai -g ai "$sys/goose/config.yaml" /var/lib/ai/.config/goose/config.yaml.new
    echo "    goose config.yaml differs from the repo's; new version in config.yaml.new"
    echo "    (goose also writes to this file, so merge by hand: diff the two)"
fi
install -m 0755 "$sys/bin/ai-set-key" /usr/bin/ai-set-key

echo "==> per-machine secrets: ai-firstboot (the goose ACP secret, also for group ai-users)"
install -Dm755 "$sys/bin/ai-firstboot" /usr/libexec/ai-firstboot
install -Dm644 "$sys/systemd/ai-firstboot.service" /usr/lib/systemd/system/ai-firstboot.service
[ "$booted" = yes ] && /usr/libexec/ai-firstboot

echo "==> desktop client: ai, launcher plugin"
ln -sf "$venv/bin/ai" /usr/bin/ai
install -Dm644 "$sys/pop-launcher/ai/plugin.ron" /usr/lib/pop-launcher/plugins/ai/plugin.ron

echo "==> snapshots: helper, polkit action and rule, ai-snapshot"
ln -sf "$venv/bin/ai-snapshot" /usr/bin/ai-snapshot
ln -sf "$venv/bin/ai-approvals" /usr/bin/ai-approvals
install -Dm644 "$sys/polkit/lfs.ainative.snapshot.policy" \
    /usr/share/polkit-1/actions/lfs.ainative.snapshot.policy
install -Dm644 "$sys/polkit/50-ai-snapshot.rules" /etc/polkit-1/rules.d/50-ai-snapshot.rules
install -Dm644 "$sys/systemd/ai-snapshot.socket" /usr/lib/systemd/system/ai-snapshot.socket
install -Dm644 "$sys/systemd/ai-snapshot@.service" /usr/lib/systemd/system/ai-snapshot@.service
snap_units="ai-home-snapshot.timer ai-backup.timer ai-history.socket"
if [ "$booted" = no ]; then
    snap_layout=yes     # ai-install makes the layout on the disk it installs on
elif ai-snapshot check; then
    snap_layout=yes
else
    snap_layout=no
    echo "    WARNING: snapshots will fail until /.snapshots is set up (docs/agent.md)"
    echo "    $snap_units stay off; run this script again once the layout is there"
fi

echo "==> actions: polkit rule for restarting services and network connections"
install -Dm644 "$sys/polkit/50-ai-actions.rules" /etc/polkit-1/rules.d/50-ai-actions.rules
# rules.d is not readable by "ai"; ai-mcp-actions reads its deny list from this copy.
install -Dm644 "$sys/polkit/50-ai-actions.rules" /usr/share/ai/50-ai-actions.rules

echo "==> changes: helper, polkit action and rule, ai-changes"
ln -sf "$venv/bin/ai-changes" /usr/bin/ai-changes
install -Dm644 "$sys/polkit/lfs.ainative.changes.policy" \
    /usr/share/polkit-1/actions/lfs.ainative.changes.policy
install -Dm644 "$sys/polkit/50-ai-changes.rules" /etc/polkit-1/rules.d/50-ai-changes.rules
# rules.d is not readable by "ai"; ai-mcp-changes reads the lists from this copy.
install -Dm644 "$sys/polkit/50-ai-changes.rules" /usr/share/ai/50-ai-changes.rules
install -d -m 0755 /var/lib/ai-changes
install -Dm644 "$sys/systemd/ai-changes.socket" /usr/lib/systemd/system/ai-changes.socket
install -Dm644 "$sys/systemd/ai-changes@.service" /usr/lib/systemd/system/ai-changes@.service
if ! cmp -s /etc/polkit-1/rules.d/50-ai-changes.rules /usr/share/ai/50-ai-changes.rules; then
    echo "    WARNING: the two copies of 50-ai-changes.rules differ"
fi

echo "==> the program Agentens logg (ai-log): its root helper and polkit actions"
install -Dm755 "$sys/bin/ai-log-admin" /usr/libexec/ai-log-admin
install -Dm644 "$sys/polkit/lfs.ainative.log.policy" \
    /usr/share/polkit-1/actions/lfs.ainative.log.policy

echo "==> polkit: refuse \"ai\" every action the rules above do not handle"
install -Dm644 "$sys/polkit/99-ai-deny.rules" /etc/polkit-1/rules.d/99-ai-deny.rules

echo "==> health check: ai-health, hourly timer, notifications in the desktop"
ln -sf "$venv/bin/ai-health" /usr/bin/ai-health
install -Dm644 "$sys/systemd/ai-health.service" /usr/lib/systemd/system/ai-health.service
install -Dm644 "$sys/systemd/ai-health.timer" /usr/lib/systemd/system/ai-health.timer
# Runs before every check: which services still run files an update replaced.
ln -sf "$venv/bin/ai-restarts" /usr/bin/ai-restarts
install -Dm644 "$sys/systemd/ai-restarts.service" /usr/lib/systemd/system/ai-restarts.service
install -Dm644 "$sys/systemd/user/ai-health-notify.path" /usr/lib/systemd/user/ai-health-notify.path
install -Dm644 "$sys/systemd/user/ai-health-notify.service" \
    /usr/lib/systemd/user/ai-health-notify.service
# For every user's graphical session; it does nothing outside group ai-users.
systemctl --global enable ai-health-notify.path ai-health-notify.service

echo "==> security advisories: ai-advisories, fetched daily from linuxfromscratch.org"
ln -sf "$venv/bin/ai-advisories" /usr/bin/ai-advisories
install -Dm644 "$sys/systemd/ai-advisories.service" /usr/lib/systemd/system/ai-advisories.service
install -Dm644 "$sys/systemd/ai-advisories.timer" /usr/lib/systemd/system/ai-advisories.timer

echo "==> BIOS updates: ai-firmware, Lenovo's catalog weekly (ai-firmware.timer)"
ln -sf "$venv/bin/ai-firmware" /usr/bin/ai-firmware
install -Dm644 "$sys/systemd/ai-firmware.service" /usr/lib/systemd/system/ai-firmware.service
install -Dm644 "$sys/systemd/ai-firmware.timer" /usr/lib/systemd/system/ai-firmware.timer

echo "==> upstream versions: lpkg upstream, weekly (ai-upstream.timer)"
install -Dm644 "$sys/systemd/ai-upstream.service" /usr/lib/systemd/system/ai-upstream.service
install -Dm644 "$sys/systemd/ai-upstream.timer" /usr/lib/systemd/system/ai-upstream.timer

echo "==> Flatpak updates: ai-flatpak-updates, daily (ai-flatpak-updates.timer, skipped without flatpak)"
ln -sf "$venv/bin/ai-flatpak-updates" /usr/bin/ai-flatpak-updates
install -Dm644 "$sys/systemd/ai-flatpak-updates.service" /usr/lib/systemd/system/ai-flatpak-updates.service
install -Dm644 "$sys/systemd/ai-flatpak-updates.timer" /usr/lib/systemd/system/ai-flatpak-updates.timer

echo "==> home snapshots and backups: ai-backup, hourly /home snapshots, disk labelled ai-backup"
ln -sf "$venv/bin/ai-backup" /usr/bin/ai-backup
install -d -m755 /var/lib/ai-backup
# ai-history: people's own files in those snapshots ("Earlier versions" in Stowfold).
for u in ai-home-snapshot.service ai-home-snapshot.timer ai-backup.service ai-backup.timer \
         ai-history.socket ai-history@.service; do
    install -Dm644 "$sys/systemd/$u" "/usr/lib/systemd/system/$u"
done
install -Dm644 "$sys/udev/90-ai-backup.rules" /usr/lib/udev/rules.d/90-ai-backup.rules
udevadm control --reload 2>/dev/null || true

echo "==> disk health: ai-disk-health, SMART daily as root (ai-disk-health.timer, needs smartmontools)"
ln -sf "$venv/bin/ai-disk-health" /usr/bin/ai-disk-health
install -Dm644 "$sys/systemd/ai-disk-health.service" /usr/lib/systemd/system/ai-disk-health.service
install -Dm644 "$sys/systemd/ai-disk-health.timer" /usr/lib/systemd/system/ai-disk-health.timer
command -v smartctl >/dev/null || [ -x /usr/sbin/smartctl ] \
    || echo "    smartctl is not installed yet: smartmontools (bygglistan fas 6, Diskar)"

echo "==> battery charge limit: ai-battery-charge, /etc/battery-charge.conf (battery-charge.service)"
ln -sf "$venv/bin/ai-battery-charge" /usr/bin/ai-battery-charge
install -Dm644 "$sys/systemd/battery-charge.service" /usr/lib/systemd/system/battery-charge.service
install -Dm644 "$sys/udev/90-battery-charge.rules" /usr/lib/udev/rules.d/90-battery-charge.rules
udevadm control --reload 2>/dev/null || true

echo "==> local model: ai-local, ai-llm.service (llama-server from lpkg install llama-cpp)"
ln -sf "$venv/bin/ai-local" /usr/bin/ai-local
install -Dm644 "$sys/systemd/ai-llm.service" /usr/lib/systemd/system/ai-llm.service
command -v llama-server >/dev/null \
    || echo "    llama-server is not installed yet: lpkg install llama-cpp, then sudo ai-local fetch"

echo "==> systemd units"
install -Dm644 "$sys/systemd/ai-goose.service" /usr/lib/systemd/system/ai-goose.service
[ "$booted" = yes ] && systemctl daemon-reload
# shellcheck disable=SC2086  # $now is empty or one word
systemctl enable $now ai-snapshot.socket ai-changes.socket ai-health.timer \
    ai-advisories.timer ai-firmware.timer ai-upstream.timer ai-flatpak-updates.timer \
    ai-disk-health.timer ai-firstboot.service
# Without the btrfs layout (Pop!_OS on ext4, say) the hourly home snapshot
# would fail every hour and turn up in the health check.
# shellcheck disable=SC2086
if [ "$snap_layout" = yes ]; then
    systemctl enable $now $snap_units
else
    systemctl disable $now $snap_units 2>/dev/null || true
fi
# Does nothing until /etc/battery-charge.conf exists.
systemctl enable battery-charge.service

command -v goose >/dev/null || echo "WARNING: goose is not installed yet (lpkg install goose)"

cat <<EOF

Done. Next steps:
  1. Choose provider and model in /etc/ai/agent.toml
  2. Store the API key:            ai-set-key
     (provider type "local" needs no key: see docs/agent.md for the
      unit drop-in that drops the api-key credential)
  3. Start the agent:              systemctl enable --now ai-goose
  4. Follow the log:               journalctl -u ai-goose -f
  5. Let your desktop user talk to the agent:
                                   usermod -aG ai-users <user>
     (log out and in), then: ai, or "ai <question>" in the launcher
EOF
