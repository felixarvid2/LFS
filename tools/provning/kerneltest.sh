#!/usr/bin/bash
# Record how the running kernel handles this laptop's Wi-Fi and sound.
# Started by lfs-kerneltest.service; can also be run by hand with sudo.
D=/home/felix/lfs-provning
OUT=$D/resultat-kernel.txt
exec > "$OUT" 2>&1
echo "# kerneltest $(date -Is)"
echo "kernel: $(uname -r)"
echo "cmdline: $(cat /proc/cmdline)"
echo "systemtillstånd: $(systemctl is-system-running)"

echo; echo "## Wifi"
for n in /sys/class/net/*; do
    [ -d "$n/wireless" ] || continue
    echo "gränssnitt $(basename "$n"): drivrutin $(basename "$(readlink "$n/device/driver")"), operstate $(cat "$n/operstate")"
done
for i in $(seq 1 12); do
    nmcli -t -f TYPE,STATE device 2>/dev/null | grep -q '^wifi:connected' && break; sleep 5
done
nmcli -t -f DEVICE,TYPE,STATE device 2>/dev/null | grep -E ':(wifi|ethernet):'
echo "synliga nät: $(nmcli -t -f SSID device wifi list 2>/dev/null | wc -l)"
echo "signal på anslutet nät: $(nmcli -t -f IN-USE,SIGNAL device wifi list 2>/dev/null | grep '^\*' | cut -d: -f2)"
gw=$(ip route | awk '/^default/{print $3; exit}')
if [ -n "$gw" ]; then echo "gateway: finns"; else echo "gateway: saknas"; fi
[ -n "$gw" ] && ping -c 3 -W 2 "$gw" | tail -2
echo "internet:"; ping -c 3 -W 2 1.1.1.1 | tail -2

echo; echo "## Bluetooth"
rfkill list 2>/dev/null | grep -A2 -i bluetooth | tr '\n' ' '; echo

echo; echo "## Ljud"
cat /proc/asound/cards
echo "-- uppspelningsenheter"; aplay -l 2>&1 | grep '^card'
echo "-- inspelningsenheter"; arecord -l 2>&1 | grep '^card'
wav=/usr/share/sounds/alsa/Front_Center.wav
aplay -l 2>/dev/null | grep '^card' | grep -vi hdmi | while read -r line; do
    c=$(echo "$line" | sed 's/^card \([0-9]*\).*/\1/'); d=$(echo "$line" | sed 's/.*device \([0-9]*\).*/\1/')
    timeout 8 aplay -q -D "plughw:$c,$d" "$wav" 2>&1 | tail -1
    echo "uppspelning plughw:$c,$d: exit ${PIPESTATUS[0]} (0 = ljudet spelades upp, hördes en röst?)"
done
arecord -l 2>/dev/null | grep '^card' | while read -r line; do
    c=$(echo "$line" | sed 's/^card \([0-9]*\).*/\1/'); d=$(echo "$line" | sed 's/.*device \([0-9]*\).*/\1/')
    timeout 8 arecord -q -D "plughw:$c,$d" -d 1 -f S16_LE -r 48000 -c 2 /dev/null 2>&1 | tail -1
    echo "inspelning plughw:$c,$d: exit ${PIPESTATUS[0]}"
done

echo; echo "## TPM, Lenovo, grafik"
echo "tpm: $(ls /sys/class/tpm 2>/dev/null | tr '\n' ' ') has-tpm2: $(systemd-creds has-tpm2 2>&1 | tr '\n' ' ')"
echo "lenovo/yogafan-moduler: $(lsmod | awk '/^(lenovo|yogafan|ideapad)/{print $1}' | tr '\n' ' ')"
echo "platform_profile: $(cat /sys/firmware/acpi/platform_profile 2>/dev/null)"
echo "drm-drivrutiner: $(for c in /sys/class/drm/card[0-9]; do basename "$(readlink "$c/device/driver")"; done | tr '\n' ' ')"
echo "laddade moduler: $(lsmod | tail -n +2 | wc -l)"

echo; echo "## Enheter utan drivrutin (PCI)"
for dev in /sys/bus/pci/devices/*; do
    [ -e "$dev/driver" ] || echo "$(basename "$dev") $(cat "$dev/class") $(cat "$dev/vendor"):$(cat "$dev/device")"
done

echo; echo "## Misslyckade enheter i systemd"
systemctl --failed --no-legend --plain | awk '{print $1}'

echo; echo "## Kernelmeddelanden: fel och firmware"
journalctl -k -b --no-pager -o cat -p err | tail -40
echo "-- firmware"
journalctl -k -b --no-pager -o cat | grep -iE "firmware|rtw89|sof-audio|snd_pci_ps|acp" | grep -iE "fail|error|missing|loaded|version" | tail -25
chown felix: "$OUT"
