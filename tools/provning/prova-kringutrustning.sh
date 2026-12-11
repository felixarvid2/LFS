#!/usr/bin/bash
# Interactive checklist for the things that need hands: headphones, mics,
# HDMI sound, USB-C, Bluetooth HID, phone tethering, game controller, NTFS.
# Run it in a terminal while the test kernel is running (docs/att-prova.md A1):
#
#   sudo bash /home/felix/lfs-provning/prova-kringutrustning.sh
#
# Each step says what to plug in, records what the kernel saw, and asks if it
# worked. Skip a step with "h". Results: resultat-kringutrustning.txt
D=/home/felix/lfs-provning
OUT=$D/resultat-kringutrustning.txt
U=${SUDO_USER:-felix}
[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
uid=$(id -u "$U")
asuser() { sudo -u "$U" XDG_RUNTIME_DIR="/run/user/$uid" "$@"; }
WAV=/usr/share/sounds/alsa/Front_Center.wav

echo "# kringutrustning $(date -Is), kernel $(uname -r)" > "$OUT"
log() { echo "$@" >> "$OUT"; }
kmsg_mark() { mark=$(journalctl -k -b --no-pager -o cat | wc -l); }
kmsg_new() { journalctl -k -b --no-pager -o cat | tail -n +$((mark + 1)) | tail -n "${1:-12}"; }

step() {  # title, instruction
    echo; echo "=== $1"; echo "$2"
    log; log "## $1"
    read -rp "Enter när du är redo (h = hoppa över): " a
    [ "$a" = h ] && { log "resultat: hoppades över"; return 1; }
    return 0
}
verdict() {
    read -rp "Fungerade det? (j/n) och gärna en kommentar: " a
    log "resultat: $a"
}

if step "Hörlurar" "Sätt i hörlurar i 3,5 mm-uttaget. En röst spelas upp."; then
    log "$(asuser wpctl status 2>/dev/null | sed -n '/Sinks:/,/Sources:/p' | head -8)"
    grep -A3 -i "headphone" /proc/asound/card*/codec#0 2>/dev/null | grep -m2 "Pin-ctls" >> "$OUT"
    asuser pw-play "$WAV" 2>>"$OUT" || aplay -q "$WAV" 2>>"$OUT"
    echo "Dra ur hörlurarna: rösten spelas igen och ska då komma ur högtalarna."
    read -rp "Enter när de är urdragna: " _
    asuser pw-play "$WAV" 2>>"$OUT" || aplay -q "$WAV" 2>>"$OUT"
    verdict
fi

if step "Inbyggd mikrofon" "Säg något i 4 sekunder efter Enter. Det spelas sedan upp."; then
    log "$(arecord -l 2>&1 | grep '^card')"
    asuser pw-record --rate 48000 /tmp/prov-mic.wav & p=$!; sleep 4; kill $p 2>/dev/null; wait $p 2>/dev/null
    log "inspelad fil: $(stat -c %s /tmp/prov-mic.wav 2>/dev/null) byte"
    asuser pw-play /tmp/prov-mic.wav 2>>"$OUT"; verdict
fi

if step "Headsetmikrofon" "Sätt i ett headset med mikrofon, välj den som ingång i ljudinställningarna. Säg något i 4 sekunder efter Enter."; then
    asuser pw-record --rate 48000 /tmp/prov-mic2.wav & p=$!; sleep 4; kill $p 2>/dev/null; wait $p 2>/dev/null
    log "inspelad fil: $(stat -c %s /tmp/prov-mic2.wav 2>/dev/null) byte"
    asuser pw-play /tmp/prov-mic2.wav 2>>"$OUT"; verdict
fi

if step "HDMI: bild och ljud" "Koppla in en extern skärm med HDMI och välj den som ljudutgång. En röst spelas upp."; then
    for c in /sys/class/drm/card*-*; do log "$(basename "$c"): $(cat "$c/status")"; done
    log "$(aplay -l 2>&1 | grep -i hdmi | head -8)"
    asuser pw-play "$WAV" 2>>"$OUT"; verdict
fi

if step "USB-C: laddning" "Koppla in en USB-C-laddare (inte den runda kontakten)."; then
    kmsg_mark; sleep 3
    for p in /sys/class/power_supply/*; do log "$(basename "$p"): type=$(cat "$p/type" 2>/dev/null) online=$(cat "$p/online" 2>/dev/null) status=$(cat "$p/status" 2>/dev/null)"; done
    log "typec-portar: $(ls /sys/class/typec 2>/dev/null | tr '\n' ' ')"
    log "$(journalctl -k -b --no-pager -o cat | grep -i ucsi | tail -5)"; verdict
fi

if step "USB-C: data" "Koppla in en USB-C-enhet (sticka, disk eller docka) efter Enter."; then
    kmsg_mark; read -rp "Enter när den är inkopplad: " _; sleep 2
    log "$(kmsg_new 10)"; log "$(lsusb -t 2>/dev/null | tail -12)"; verdict
fi

if step "USB-C: skärm" "Koppla in en skärm via USB-C (DisplayPort alt mode eller docka) efter Enter."; then
    read -rp "Enter när den är inkopplad: " _; sleep 4
    for c in /sys/class/drm/card*-*; do log "$(basename "$c"): $(cat "$c/status")"; done
    verdict
fi

if step "Bluetooth-tangentbord eller mus" "Para och anslut enheten i Bluetooth-inställningarna, och använd den."; then
    log "$(asuser bluetoothctl devices Connected 2>&1 | sed 's/Device [0-9A-F:]* /Device [MAC] /')"
    log "$(grep -B1 -A4 -i 'Bus=0005' /proc/bus/input/devices | grep -E '^N:|^H:')"
    log "$(lsmod | awk '/^(hidp|uhid|bluetooth|btusb|hid_generic)/{print $1}' | tr '\n' ' ')"; verdict
fi

if step "Mobil som USB-modem" "Koppla in mobilen med USB och slå på internetdelning via USB efter Enter."; then
    before=$(ls /sys/class/net); kmsg_mark
    read -rp "Enter när delningen är på: " _; sleep 5
    for n in /sys/class/net/*; do
        n=${n##*/}
        echo "$before" | grep -qx "$n" || log "nytt gränssnitt $n: drivrutin $(basename "$(readlink "/sys/class/net/$n/device/driver")")"
    done
    log "$(kmsg_new 8 | sed -E 's/([0-9a-f]{2}:){5}[0-9a-f]{2}/[MAC]/g')"
    log "$(nmcli -t -f DEVICE,TYPE,STATE device | grep -v '^lo:')"; verdict
fi

if step "Handkontroll" "Koppla in en handkontroll (USB eller Bluetooth) efter Enter, och tryck på några knappar."; then
    kmsg_mark; read -rp "Enter när den är inkopplad: " _; sleep 2
    log "$(kmsg_new 8)"
    log "$(grep -E '^N:|^H:' /proc/bus/input/devices | grep -B1 'js[0-9]')"
    log "moduler: $(lsmod | awk '/^(xpad|hid_playstation|hid_nintendo|hid_sony|joydev)/{print $1}' | tr '\n' ' ')"; verdict
fi

if step "USB-sticka med NTFS" "Sätt i en NTFS-formaterad sticka efter Enter. Den monteras skrivskyddat med ntfs3 och avmonteras igen."; then
    read -rp "Enter när den är inkopplad: " _; sleep 3
    dev=$(lsblk -rno NAME,FSTYPE,TRAN,MOUNTPOINT | awk '$2=="ntfs"{print "/dev/"$1; exit}')
    log "ntfs-partition: ${dev:-ingen hittad}"
    if [ -n "$dev" ]; then
        mp=$(mktemp -d)
        if mount -t ntfs3 -o ro "$dev" "$mp" 2>>"$OUT"; then
            log "monterad med ntfs3, $(ls "$mp" | wc -l) poster i roten"; umount "$mp"
        else
            log "mount -t ntfs3 misslyckades (finns den monterad redan? $(findmnt -no FSTYPE "$dev"))"
        fi
        rmdir "$mp"
    fi
    verdict
fi

if step "Webbkamera" "Den inbyggda kameran provas: en bild tas, och ett fönster visar bilden i 5 sekunder om ffplay finns."; then
    log "moduler: $(lsmod | awk '/^uvcvideo/{print $1}') enheter: $(ls /dev/video* 2>/dev/null | tr '\n' ' ')"
    log "$(journalctl -k -b --no-pager -o cat | grep -i uvcvideo | tail -3)"
    if command -v ffmpeg >/dev/null; then
        ffmpeg -loglevel error -y -f v4l2 -i /dev/video0 -frames:v 1 /tmp/prov-cam.jpg 2>>"$OUT"
        log "bild: $(stat -c %s /tmp/prov-cam.jpg 2>/dev/null) byte"
    fi
    command -v ffplay >/dev/null && asuser env WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-1}" timeout 6 ffplay -loglevel error -autoexit -t 5 /dev/video0 2>>"$OUT"
    echo "Fanns inget fönster: öppna en videosamtalssida eller kameraprogrammet och se efter."
    verdict
fi

if step "USB-nätverk med kabel" "Koppla in en USB-nätverksadapter eller docka med nätverkskabel efter Enter."; then
    before=$(ls /sys/class/net); kmsg_mark
    read -rp "Enter när den är inkopplad: " _; sleep 6
    for d in /sys/class/net/*; do
        n=${d##*/}
        echo "$before" | grep -qx "$n" || log "nytt gränssnitt $n: drivrutin $(basename "$(readlink "/sys/class/net/$n/device/driver")"), carrier $(cat "/sys/class/net/$n/carrier" 2>/dev/null)"
    done
    log "$(kmsg_new 8 | sed -E 's/([0-9a-f]{2}:){5}[0-9a-f]{2}/[MAC]/g')"
    log "$(nmcli -t -f DEVICE,TYPE,STATE device | grep -v '^lo:')"; verdict
fi

if step "Play/paus på Bluetooth-hörlurar" "Anslut Bluetooth-hörlurar, spela något (musik eller video) och tryck play/paus på hörlurarna."; then
    log "uinput: $(lsmod | awk '/^uinput/{print $1}') $(ls -l /dev/uinput 2>&1 | awk '{print $1,$3,$4}')"
    log "$(grep -E '^N:' /proc/bus/input/devices | grep -i 'avrcp')"
    log "$(asuser wpctl status 2>/dev/null | grep -i -m3 'bluez')"; verdict
fi

rm -f /tmp/prov-mic.wav /tmp/prov-mic2.wav /tmp/prov-cam.jpg
chown "$U": "$OUT"
echo; echo "Klart. Resultat: $OUT"
