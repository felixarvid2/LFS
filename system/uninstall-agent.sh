#!/usr/bin/bash
# Remove what install-agent.sh installed (run as root).
#
#   sudo ./system/uninstall-agent.sh            # programs, units and rules
#   sudo ./system/uninstall-agent.sh --purge    # also settings, keys, logs and users
#
# Without --purge the settings (/etc/ai, with the API key), the change log
# (/var/lib/ai-changes), the agent's state and the local model stay, so that
# install-agent.sh can pick up where it left off. Snapshots in /.snapshots,
# copies on the backup disk, /etc/battery-charge.conf and packages installed
# with lpkg (goose, llama-cpp) are never touched.
set -euo pipefail

purge=no
case "${1:-}" in
    "") ;;
    --purge) purge=yes ;;
    *) echo "usage: uninstall-agent.sh [--purge]" >&2; exit 2 ;;
esac

if [ "$(id -u)" -ne 0 ]; then
    echo "uninstall-agent.sh: must be run as root" >&2
    exit 1
fi

if [ -d /var/lib/ai-changes ] && command -v ai-changes >/dev/null; then
    echo "==> changes the agent made (undo them first with sudo ai-changes undo <id> if you want them gone)"
    ai-changes list 2>/dev/null | tail -n 20 || true
fi
if [ -t 0 ]; then
    read -r -p "Remove the AI agent$([ "$purge" = yes ] && echo ', its settings and its users')? [y/N] " answer
    case "$answer" in y|Y|yes|j|J|ja) ;; *) echo "nothing removed"; exit 1 ;; esac
fi

echo "==> stopping and disabling the units"
units="ai-goose.service ai-llm.service ai-snapshot.socket ai-changes.socket
    ai-health.timer ai-advisories.timer ai-firmware.timer ai-home-snapshot.timer ai-backup.timer
    ai-upstream.timer ai-flatpak-updates.timer ai-disk-health.timer
    ai-history.socket battery-charge.service ai-firstboot.service"
# shellcheck disable=SC2086
systemctl disable --now $units 2>/dev/null || true
systemctl --global disable ai-health-notify.path ai-health-notify.service 2>/dev/null || true

echo "==> polkit rules and actions"
rm -f -- \
    /etc/polkit-1/rules.d/50-ai-snapshot.rules \
    /etc/polkit-1/rules.d/50-ai-actions.rules \
    /etc/polkit-1/rules.d/50-ai-changes.rules \
    /etc/polkit-1/rules.d/99-ai-deny.rules \
    /usr/share/polkit-1/actions/lfs.ainative.snapshot.policy \
    /usr/share/polkit-1/actions/lfs.ainative.changes.policy \
    /usr/share/polkit-1/actions/lfs.ainative.log.policy
rm -rf -- /usr/share/ai

echo "==> systemd units and udev rules"
rm -f -- \
    /usr/lib/systemd/system/ai-goose.service \
    /usr/lib/systemd/system/ai-llm.service \
    /usr/lib/systemd/system/ai-snapshot.socket \
    /usr/lib/systemd/system/ai-snapshot@.service \
    /usr/lib/systemd/system/ai-changes.socket \
    /usr/lib/systemd/system/ai-changes@.service \
    /usr/lib/systemd/system/ai-health.service \
    /usr/lib/systemd/system/ai-health.timer \
    /usr/lib/systemd/system/ai-restarts.service \
    /usr/lib/systemd/system/ai-advisories.service \
    /usr/lib/systemd/system/ai-advisories.timer \
    /usr/lib/systemd/system/ai-firmware.service \
    /usr/lib/systemd/system/ai-firmware.timer \
    /usr/lib/systemd/system/ai-upstream.service \
    /usr/lib/systemd/system/ai-upstream.timer \
    /usr/lib/systemd/system/ai-flatpak-updates.service \
    /usr/lib/systemd/system/ai-flatpak-updates.timer \
    /usr/lib/systemd/system/ai-home-snapshot.service \
    /usr/lib/systemd/system/ai-home-snapshot.timer \
    /usr/lib/systemd/system/ai-history.socket \
    /usr/lib/systemd/system/ai-history@.service \
    /usr/lib/systemd/system/ai-backup.service \
    /usr/lib/systemd/system/ai-backup.timer \
    /usr/lib/systemd/system/ai-disk-health.service \
    /usr/lib/systemd/system/ai-disk-health.timer \
    /usr/lib/systemd/system/battery-charge.service \
    /usr/lib/systemd/system/ai-firstboot.service \
    /usr/lib/systemd/user/ai-health-notify.path \
    /usr/lib/systemd/user/ai-health-notify.service \
    /usr/lib/udev/rules.d/90-ai-backup.rules \
    /usr/lib/udev/rules.d/90-battery-charge.rules
systemctl daemon-reload
udevadm control --reload 2>/dev/null || true

echo "==> programs, the launcher plugin and the Python environment"
rm -f -- \
    /usr/bin/ai /usr/bin/ai-set-key /usr/bin/ai-snapshot /usr/bin/ai-approvals \
    /usr/bin/ai-changes /usr/bin/ai-health /usr/bin/ai-restarts \
    /usr/bin/ai-advisories /usr/bin/ai-firmware /usr/bin/ai-flatpak-updates /usr/bin/ai-backup \
    /usr/bin/ai-disk-health /usr/bin/ai-battery-charge /usr/bin/ai-local \
    /usr/libexec/ai-firstboot /usr/libexec/ai-log-admin
rm -rf -- /usr/lib/pop-launcher/plugins/ai /opt/ai/venv
rmdir /opt/ai 2>/dev/null || true

if [ "$purge" = yes ]; then
    echo "==> --purge: settings, API key, change log, state, local model and users"
    rm -rf -- /etc/ai /var/lib/ai /var/lib/ai-changes /var/lib/ai-backup /var/lib/ai-llm \
        /var/lib/ai-firmware /var/lib/ai-advisories /var/lib/ai-health \
        /var/cache/ai-disk-health /var/cache/ai-flatpak /var/cache/ai-upstream
    rm -f -- /usr/lib/sysusers.d/ai.conf
    for u in ai ai-llm; do
        if id -u "$u" >/dev/null 2>&1; then userdel "$u" || true; fi
    done
    if getent group ai-users >/dev/null; then groupdel ai-users || true; fi
else
    echo "    kept: /etc/ai (settings and API key), /var/lib/ai, /var/lib/ai-changes,"
    echo "    /var/lib/ai-backup, /var/lib/ai-llm and the users ai, ai-llm and group ai-users"
    echo "    (remove them with --purge)"
fi

cat <<'EOF'

Done. Not touched: snapshots in /.snapshots, copies on the backup disk,
/etc/battery-charge.conf, and goose, llama-server and the panel applet if
they were installed by lpkg or by hand (lpkg remove <name>, or delete them).
Log out and in so that the desktop drops the notification service.
EOF
