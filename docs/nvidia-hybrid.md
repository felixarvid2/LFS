# Hybridgrafik: AMD iGPU och NVIDIA RTX 5060

## Principen

- **AMD-grafiken (amdgpu och Mesa) driver skärmen och skrivbordet.**
- **NVIDIA-kortet sover** (runtime D3) tills ett program begär det. Det kallas *PRIME render offload*.
- Kortet används till spel, CUDA, Vulkan och en lokal modell (llama.cpp) som reserv när nätet ligger nere.
- Det här är läget *Hybrid*, som gäller från början. Du kan också stänga av NVIDIA-kortet helt eller låta det rita allt, se [Grafiklägen](#grafiklägen).

| Lager | AMD | NVIDIA |
|---|---|---|
| Kernel | `amdgpu` (i kerneln) | `nvidia`, `nvidia-modeset`, `nvidia-drm` och `nvidia-uvm` (`nvidia-open`, byggs utanför kernelträdet) |
| OpenGL och EGL | Mesa: `libGLX_mesa` och `libEGL_mesa` | `libGLX_nvidia` och `libEGL_nvidia` |
| Fördelning | **libglvnd** väljer leverantör när programmet körs | |
| Vulkan | RADV (Mesa) | `nvidia_icd.json` |
| Firmware | `linux-firmware` (amdgpu/) | GSP-firmware i `nvidia-utils` |

## Paket i rätt ordning

1. Xorg-bibliotek (BLFS)
2. `lpkg install libglvnd` (GLFS-recept med GLFS-patchen)
3. Mesa (BLFS) med `-D glvnd=enabled`
4. `lpkg install nvidia-open nvidia-utils`, med **samma version** på båda
5. `lpkg install switcheroo-control`, som ger valet "Kör på" följt av grafikkortets namn i COSMIC:s appbibliotek (och motsvarande i KDE och GNOME)
6. `lpkg install gpu-mode`, som ger valet mellan [grafiklägena](#grafiklägen)

`nvidia-utils` installerar dessutom:

| Fil | Syfte |
|---|---|
| `/usr/lib/modprobe.d/nvidia.conf` | Svartlistar nouveau, nvidiafb och nova. Sätter `nvidia_drm modeset=1 fbdev=1`, runtime-PM (`NVreg_DynamicPowerManagement=0x02`) och bevarar VRAM vid suspend |
| `/usr/lib/udev/rules.d/60-nvidia.rules` | Skapar `/dev/nvidia*` (regel från GLFS) |
| `/usr/lib/udev/rules.d/80-nvidia-pm.rules` | Slår på runtime-PM för kortet (från NVIDIA:s README) |
| `nvidia-suspend/-resume/-hibernate.service` | Aktiveras automatiskt |
| `/usr/bin/prime-run` | Kör ett program på NVIDIA-kortet |

## Verifiera

`glxinfo` kommer med `lpkg install mesa-demos`, `vulkaninfo` och `vkcube` med `vulkan-tools`.

```bash
lsmod | grep -E '^(nvidia|amdgpu|nouveau)'     # nvidia* och amdgpu, ingen nouveau
nvidia-smi                                      # kortet syns
cat /sys/bus/pci/devices/0000:<nv-adress>/power/runtime_status   # "suspended" i vila
glxinfo -B | grep -i renderer                   # AMD (Radeon)
prime-run glxinfo -B | grep -i renderer         # NVIDIA GeForce RTX 5060
vulkaninfo --summary                            # både RADV och NVIDIA
prime-run vkcube                                # Vulkan på NVIDIA
switcherooctl list                              # två GPU:er, NVIDIA som diskret
```

`<nv-adress>` hittar du med `lspci -D | grep -i nvidia`.

## Grafiklägen

![Sidan Grafik i Systempanelen: Hybrid, Bara AMD och NVIDIA, och en rad om att Bara AMD börjar gälla efter omstart](bilder/gpu-mode.png)

*Demobygge i den riktiga `cosmic-comp`, utan skärm och grafikkort. Laptopen på bilden är påhittad.*

| Läge | Kommando | Vad som händer | Bra för | Nackdel |
|---|---|---|---|---|
| **Hybrid** (från början) | `hybrid` | AMD ritar skrivbordet. NVIDIA-kortet sover tills ett program begär det | Vardagen | Du väljer själv vilka program som ska köras på NVIDIA |
| **Bara AMD** | `amd` | NVIDIA-kortet stängs av | Längsta batteritid | Inga spel på kortet, ingen CUDA och ingen lokal modell. En skärm i en port som hör till NVIDIA, ofta HDMI, är svart |
| **NVIDIA** | `nvidia` | NVIDIA ritar skrivbordet och alla program | Spel vid skrivbordet, och extern skärm via HDMI | Kortet sover aldrig, så batteriet räcker kortare och datorn blir varmare |

Välj i *Systempanelen* under *Grafik*, eller i en terminal:

```bash
gpu-mode                      # läget nu, och efter nästa omstart
sudo gpu-mode set amd         # eller hybrid, eller nvidia
sudo reboot
```

Ett byte gäller alltid från nästa omstart. Ändrar du dig före dess väljer du bara tillbaka.

**Blir skärmen svart:** tryck `e` på raden i GRUB, lägg till `gpu_mode=hybrid` sist på raden som börjar med `linux` och tryck Ctrl+X. Det gäller den starten. Kör sedan `sudo gpu-mode set hybrid`. Du kan också ta bort `/etc/gpu-mode.conf`: utan filen är läget Hybrid.

### Så fungerar det

Läget är en rad i `/etc/gpu-mode.conf`. Ingen drivrutin, kernelrad eller annan inställning skrivs om, så det finns inget annat att ställa tillbaka.

- **Bara AMD:** `50-gpu-mode.rules` tar bort kortets alla delar (grafik, ljud, USB-C) från PCI-bussen innan någon drivrutin laddas, och `81-gpu-mode.rules` ser till att ingen laddas efteråt. PCIe-porten blir tom och kan då bryta strömmen (`D3cold`). `gpu-mode` visar portens läge.
  - **Skyddet mot svart skärm:** kortet tas bara bort om en skärm är ansluten till det andra grafikkortet. `amdgpu` är en modul, så `gpu-mode` väntar upp till 20 sekunder på att den ska hitta skärmen. Har BIOS ställts på "dGPU only" får NVIDIA-kortet vara kvar, och både `gpu-mode` och Systempanelen säger varför.
- **NVIDIA:** när du loggar in får sessionen `COSMIC_RENDER_DEVICE`, som säger åt `cosmic-comp` att rita på kortet, och samma variabler som `prime-run` sätter. Det sker bara om drivrutinen är igång, annars blir det som i Hybrid.
  - **Skärmen sitter fortfarande på AMD.** NVIDIA ritar, och bilden kopieras till AMD-grafiken som visar den. Det kostar lite prestanda. Den enda vägen runt det är MUX-switchen i BIOS ("dGPU only"), som kopplar skärmen direkt till NVIDIA. Välj den om du vill ha allt ur kortet, men då finns inte AMD-grafiken att spara batteri med.
  - **Inloggningsskärmen** ritas alltid som i Hybrid. Fungerar inte NVIDIA-läget kommer du alltså ändå till inloggningen, och därifrån till en konsol med Ctrl+Alt+F3.
- **Lösenord:** polkit frågar efter ditt lösenord när du byter i Systempanelen. Agenten får läsa läget men aldrig byta det.

**Varför inte system76-power?** Dess grafiklägen räknar med Pop!_OS:s initramfs, som vi inte har, och det gör samma jobb som `power-profiles-daemon`. Båda ska inte köras samtidigt.

**Varför inte Lenovos egen omkopplare?** Kernelns drivrutin `lenovo-wmi-other` har `gpu_mode` och `dgpu_enable`, men vad värdena betyder är inte dokumenterat, och de går bara att ändra i ett särskilt värmeläge. Värdet sparas i så fall i datorn och inte på disken, så en snapshot tar inte tillbaka det. `gpu-mode` rör dem därför inte.

## Dynamic Boost (valfritt)

`nvidia-powerd` flyttar effekt mellan processorn och NVIDIA-kortet efter vad som behövs, så att kortet kan få mer i spel. `nvidia-utils` installerar tjänsten men slår inte på den. Prova när resten av grafiken fungerar:

```bash
sudo systemctl enable --now nvidia-powerd
journalctl -b -u nvidia-powerd                              # säger om datorn inte stöds
cat /sys/bus/pci/devices/0000:01:00.0/power/runtime_status  # ska fortfarande bli "suspended" i vila (byt till kortets adress)
```

Somnar kortet inte längre kostar tjänsten mer batteri än den är värd: `sudo systemctl disable --now nvidia-powerd`. Slå också av den i läget *Bara AMD*, där det inte finns något kort för den.

## Kända risker att testa tidigt

- **PRIME offload under Wayland:** det finns blandade rapporter. Testa `prime-run` både med Wayland-native program och med X11-program via Xwayland.
- **Frysningar kopplade till `nvidia_drm`** har rapporterats på vissa laptops med Ryzen och NVIDIA. Om det händer:
  - Prova att ta bort `fbdev=1`.
  - Pröva en annan drivrutinsversion. GLFS listar flera serier, till exempel r580.
- **HDMI-porten** är på många gaming-laptops kopplad till NVIDIA-kortet. Extern skärm kräver då att `nvidia-drm` fungerar för reverse PRIME, och kortet kan då inte sova. I läget *Bara AMD* är porten död.
- **Kerneluppdateringar:** bygg alltid om `nvidia-open` efteråt. `lpkg needs-rebuild` påminner om det.
- **Batteri:** om `runtime_status` aldrig blir `suspended`, kontrollera med `nvidia-smi` vilken process som håller kortet vaket.

## Källor

- GLFS: [NVIDIA](https://www.linuxfromscratch.org/glfs/view/dev/core/nvidia.html), [libglvnd](https://www.linuxfromscratch.org/glfs/view/dev/core/libglvnd.html), [GPU Kernel Options](https://www.linuxfromscratch.org/glfs/view/dev/core/gpuconfig.html)
- NVIDIA README: PRIME Render Offload och Dynamic Power Management (finns i `.run`-paketet under `html/`)
