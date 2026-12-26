#!/usr/bin/bash
# What part B of docs/att-prova.md asks for and a program can read, on the
# LFS system itself: started from the live USB, or installed. It changes
# nothing. Run as your own user in COSMIC; it asks for sudo.
#
#   bash /usr/src/ai-native-lfs/tools/provning/prova-lfs.sh
#
# Each line is "ok", "FEL" or "-" (does not apply here, or not decided), and
# the point it belongs to. The result is also written to
# ~/resultat-lfs-minnet.txt or ~/resultat-lfs-installerat.txt. It has no network
# names, addresses or serial numbers.
set -uo pipefail
export LC_ALL=C PATH="$PATH:/usr/sbin:/sbin"

[ "$(id -u)" != 0 ] || { echo "Kör som din egen användare, inte root." >&2; exit 1; }
if [ -e /usr/share/ai-live/manifest.json ]; then KIND=minnet; else KIND=installerat; fi
OUT="$HOME/resultat-lfs-$KIND.txt"
exec > >(tee "$OUT") 2>&1
# Not "sudo -v": it wants a password even when a rule says NOPASSWD.
sudo true || exit 1

fails=0
ok()   { printf 'ok   %-4s %s\n' "$1" "$2"; }
fel()  { printf 'FEL  %-4s %s\n' "$1" "$2"; fails=$((fails + 1)); }
skip() { printf -- '-    %-4s %s\n' "$1" "$2"; }
# prov PUNKT TEXT KOMMANDO...: ok when the command succeeds
prov() { local b="$1" t="$2"; shift 2; if "$@" >/dev/null 2>&1; then ok "$b" "$t"; else fel "$b" "$t"; fi; }
have() { command -v "$1" >/dev/null; }
# har MÖNSTER KOMMANDO...: utskriften har en sådan rad. Inte en pipe till grep -q:
# den slutar läsa vid träffen, och med pipefail räknas kommandot då som fel.
har() { local m="$1" t; shift; t=$("$@" 2>/dev/null); grep -qi -- "$m" <<<"$t"; }
first() { cat "$1" 2>/dev/null | head -n 1; }

echo "AI-native LFS, $KIND, $(date +%F), $(first /sys/class/dmi/id/product_version)"

echo; echo "== Start och filsystem"
ok B1 "kernel $(uname -r)"
prov B1 "kernelraden har root=PARTUUID och rootwait" grep -q 'root=PARTUUID=.*rootwait' /proc/cmdline
opts=$(findmnt -no OPTIONS /)
[[ $opts == *subvol=/@* ]] && ok B1 "/ är subvolymen @" || fel B1 "/ är inte subvolymen @"
[[ $opts == *noatime* && $opts == *compress=zstd* ]] && ok B1 "noatime och zstd" || fel B1 "/ är monterat med $opts"
if [ $KIND = installerat ]; then
    prov B1 "/home är @home" grep -q ' /home btrfs .*subvol=/@home' /proc/mounts
    prov B1 "/.snapshots är @snapshots" grep -q ' /.snapshots btrfs .*subvol=/@snapshots' /proc/mounts
    [ "$(sudo efibootmgr 2>/dev/null | grep -c 'AI-native LFS')" -ge 1 ] && ok B1 "UEFI har startposten" || fel B1 "ingen startpost i UEFI"
    prov B1 "swap för viloläge är på" grep -q '^/dev/[^z]' /proc/swaps
    [ "$(first /sys/power/resume)" != 0:0 ] && ok B5b "resume= är satt" || fel B5b "/sys/power/resume är 0:0"
    getent passwd live >/dev/null && fel B9 "användaren live finns kvar" || ok B9 "användaren live är borta"
    left=$(sudo sh -c 'ls /etc/sudoers.d/10-ai-live /etc/polkit-1/rules.d/49-ai-live.rules /etc/xdg/autostart/ai-installer.desktop' 2>/dev/null)
    [ -z "$left" ] && ok B9 "inget av live-minnet är kvar" || fel B9 "kvar från minnet: $left"
    har '^root L' sudo passwd -S root && ok B9 "root är låst" || fel B9 "root är inte låst"
fi
subs=$(sudo btrfs subvolume list -o / | awk '{print $NF}')
for s in var/log var/cache var/lib/flatpak nix; do
    grep -qx "@/$s" <<<"$subs" && ok B1 "$s är en egen subvolym" || fel B1 "$s är ingen egen subvolym"
done
prov B1 "machine-id finns" grep -qE '^[0-9a-f]{32}$' /etc/machine-id
prov B1 "zram-swap är på" grep -q zram /proc/swaps
prov B1 "systemd-oomd kör" systemctl is-active systemd-oomd
bad=$(systemctl --failed --plain --no-legend | awk '{print $1}' | tr '\n' ' ')
[ -z "$bad" ] && ok B1 "inga trasiga systemtjänster" || fel B1 "trasiga: $bad"
bad=$(systemctl --user --failed --plain --no-legend | awk '{print $1}' | tr '\n' ' ')
[ -z "$bad" ] && ok B6 "inga trasiga tjänster i sessionen" || fel B6 "trasiga i sessionen: $bad"
ok B1 "starttid: $(systemd-analyze 2>/dev/null | head -n 1 | sed 's/.*= //')"

echo; echo "== Processor och kernel"
m=$(sudo journalctl -k -b -o cat | grep -i 'microcode: \(updated early\|current revision\)' | paste -sd ';')
[ -n "$m" ] && ok B1 "$m" || fel B1 "ingen rad om mikrokod"
f=$(printf 'microcode_amd_fam%02xh.bin' "$(awk '/^cpu family/ {print $4; exit}' /proc/cpuinfo)")
if ! grep -q AuthenticAMD /proc/cpuinfo; then skip B1 "ingen AMD-processor"
else prov B1 "kerneln har $f inbyggd" grep -q "^CONFIG_EXTRA_FIRMWARE=.*$f" "/boot/config-$(uname -r)"; fi
p=$(first /sys/devices/system/cpu/amd_pstate/status)
[ "$p" = active ] && ok B1 "amd_pstate är active" || fel B1 "amd_pstate: ${p:-finns inte}"
x=$(cryptsetup benchmark -c aes-xts -s 512 2>/dev/null | awk '/aes-xts/ {print $3, $4}')
[ -n "$x" ] && [[ $x != N/A* ]] && ok B1 "aes-xts $x" || fel B1 "aes-xts saknas i kerneln"
s=$(first /sys/power/mem_sleep); [ -n "$s" ] && ok B5b "vila: $s" || fel B5b "ingen vila (mem_sleep)"
grep -q disk /sys/power/state && ok B5b "kerneln kan viloläge till disk" || fel B5b "kerneln saknar viloläge till disk"

echo; echo "== TPM och hemligheter"
if [ -e /dev/tpmrm0 ]; then
    prov B2 "systemd hittar TPM:en" sudo systemd-creds has-tpm2 -q
    [ "$(stat -c %G /dev/tpmrm0)" = tss ] && ok B2 "/dev/tpmrm0 har gruppen tss" || fel B2 "/dev/tpmrm0 har gruppen $(stat -c %G /dev/tpmrm0)"
else
    fel B2 "ingen TPM (/dev/tpmrm0): är fTPM på i BIOS?"
fi
[ "$(systemctl show -P Result ai-firstboot)" = success ] && ok B8 "ai-firstboot gick igenom" || fel B8 "ai-firstboot misslyckades"
prov B8 "agentens ACP-hemlighet finns" sudo test -s /etc/ai/client/goose-secret

echo; echo "== Grafik"
if have gpu-mode; then gpu-mode | sed 's/^/     /'; fi
if have glxinfo; then
    r=$(glxinfo -B 2>/dev/null | sed -n 's/^ *OpenGL renderer string: //p')
    [[ $r == *llvmpipe* || -z $r ]] && fel B5 "skrivbordet ritas av ${r:-inget (glxinfo misslyckades)}" || ok B5 "skrivbordet ritas av $r"
fi
if [ -n "$(cat /sys/bus/pci/devices/*/vendor | grep 0x1002)" ]; then
    prov B5 "amdgpu är laddad" grep -q '^amdgpu ' /proc/modules
fi
nv=
for d in /sys/bus/pci/devices/*; do
    [ "$(first "$d/vendor")" = 0x10de ] && [[ $(first "$d/class") == 0x03* ]] && nv=$d
done
if [ -n "$nv" ]; then
    # Before nvidia-smi and the others, which wake the card.
    s=$(first "$nv/power/runtime_status")
    [ "$s" = suspended ] && ok B5 "NVIDIA-kortet sover när ingen använder det" \
        || skip B5 "NVIDIA-kortet är $s. Stäng program som använder det, vänta två minuter och kör igen"
    grep -q '^nouveau ' /proc/modules && fel B5 "nouveau är laddad" || ok B5 "nouveau är inte laddad"
    v=$(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null)
    [ -n "$v" ] && ok B5 "nvidia-smi: $v" || fel B5 "nvidia-smi hittar inget kort"
    r=$(prime-run glxinfo -B 2>/dev/null | sed -n 's/^ *OpenGL renderer string: //p')
    [[ $r == *NVIDIA* ]] && ok B5 "prime-run: $r" || fel B5 "prime-run ger ${r:-inget}"
    v=$(vulkaninfo --summary 2>/dev/null | sed -n 's/^[[:space:]]*deviceName *= //p' | sort -u | paste -sd ';')
    [[ $v == *NVIDIA* && $v == *RADV* ]] && ok B5 "Vulkan: $v" || fel B5 "Vulkan: ${v:-inga kort}"
    n=$(switcherooctl list 2>/dev/null | grep -c '^Device:')
    [ "$n" = 2 ] && ok B5 "switcherooctl ser två kort" || fel B5 "switcherooctl ser $n kort"
else
    skip B5 "inget NVIDIA-kort"
fi
for c in /sys/class/drm/card*-*; do
    [ "$(first "$c/status")" = connected ] && ok B5 "skärm ${c##*/card?-}: $(first "$c/modes")"
done
d=$(for r in /dev/dri/renderD*; do ffmpeg -v verbose -init_hw_device "vaapi=va:$r" 2>&1; done | grep -io 'radeonsi' | head -n 1)
[ -n "$d" ] && ok B5 "avkodning av video med radeonsi" || fel B5 "VA-API hittar inte radeonsi"

echo; echo "== Nät, ljud och kringutrustning"
w=$(for i in /sys/class/net/*; do [ -d "$i/wireless" ] && basename "$(readlink -f "$i/device/driver")"; done | head -n 1)
[ -n "$w" ] && ok B1 "wifi-kortet har drivrutinen $w" || fel B1 "inget wifi-kort"
har '^wifi:connected$' nmcli -t -f TYPE,STATE dev && ok B1 "wifi är anslutet" || skip B1 "wifi är inte anslutet"
har 'country SE' iw reg get && ok B1 "wifi följer svenska regler" || skip B1 "wifi-land: $(iw reg get | grep -m1 -o 'country ..')"
prov B1 "Bluetooth-adaptern finns" test -e /sys/class/bluetooth/hci0
nodes=$(pw-cli ls Node 2>/dev/null)
n=$(grep -c 'media.class = "Audio/Sink"' <<<"$nodes")
[ "$n" -ge 1 ] && ok B1 "ljud: $n utgångar" || fel B1 "inga ljudutgångar"
n=$(grep -c 'media.class = "Audio/Source"' <<<"$nodes")
[ "$n" -ge 1 ] && ok B1 "ljud: $n mikrofoner" || fel B1 "ingen mikrofon"
b=$(for i in /sys/class/power_supply/BAT*; do first "$i/capacity"; done | head -n 1)
[ -n "$b" ] && ok B1 "batteri $b %" || fel B1 "inget batteri"
prov B3 "brandväggen är på" systemctl is-active nftables
systemctl is-active -q sshd && fel B3 "sshd är på" || ok B3 "sshd är av"

echo; echo "== Agenten"
prov B3 "goose svarar: $(goose --version 2>/dev/null)" goose --version
if [ "$(systemctl is-active ai-goose)" = active ]; then
    ok B3 "ai-goose kör som $(systemctl show -P User ai-goose)"
else
    skip B3 "ai-goose är av: spara nyckeln med sudo ai-set-key och slå på tjänsten"
fi
sudo -u ai sudo -n true 2>/dev/null && fel B3 "användaren ai kan bli root" || ok B3 "användaren ai kan inte bli root"
if [ -d /.snapshots/home ]; then
    sudo -u ai ls /.snapshots/home >/dev/null 2>&1 && fel B4 "ai läser snapshots av /home" || ok B4 "ai når inte snapshots av /home"
fi
c=$(sudo ai-snapshot check 2>&1) && ok B4 "snapshots: layouten är rätt" || fel B4 "ai-snapshot check: $(head -n 1 <<<"$c")"

echo; echo "== Program"
har '^flathub$' flatpak remotes --columns=name && ok B7 "Flathub är tillagt" || fel B7 "Flathub saknas"
prov B10 "podman startar" podman info
prov B10 "nix når sin tjänst" nix store info --extra-experimental-features nix-command
for p in natlabb kladd stowfold ai-store ai-monitor ai-terminal ai-launcher; do
    have $p && ok B6 "$p finns" || fel B6 "$p saknas"
done

echo; echo "== Fel i loggen sedan starten, antal per program"
sudo journalctl -b -p err -o json --output-fields=SYSLOG_IDENTIFIER 2>/dev/null \
    | sed -n 's/.*"SYSLOG_IDENTIFIER":"\([^"]*\)".*/\1/p' | sort | uniq -c | sort -rn | head -n 15

echo
if [ $fails = 0 ]; then echo "Inga fel."; else echo "$fails fel."; fi
echo "Sparat i $OUT"
