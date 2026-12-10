# Hybridgrafik: AMD iGPU och NVIDIA RTX 5060

## Principen

- **AMD-grafiken (amdgpu och Mesa) driver skärmen och skrivbordet.**
- **NVIDIA-kortet sover** (runtime D3) tills ett program begär det. Det kallas *PRIME render offload*.
- Kortet används till spel, CUDA, Vulkan och en lokal modell (llama.cpp) som reserv när nätet ligger nere.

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

`nvidia-utils` installerar dessutom:

| Fil | Syfte |
|---|---|
| `/usr/lib/modprobe.d/nvidia.conf` | Svartlistar nouveau, nvidiafb och nova. Sätter `nvidia_drm modeset=1 fbdev=1`, runtime-PM (`NVreg_DynamicPowerManagement=0x02`) och bevarar VRAM vid suspend |
| `/usr/lib/udev/rules.d/60-nvidia.rules` | Skapar `/dev/nvidia*` (regel från GLFS) |
| `/usr/lib/udev/rules.d/80-nvidia-pm.rules` | Slår på runtime-PM för kortet (från NVIDIA:s README) |
| `nvidia-suspend/-resume/-hibernate.service` | Aktiveras automatiskt |
| `/usr/bin/prime-run` | Kör ett program på NVIDIA-kortet |

## Verifiera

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

## Kända risker att testa tidigt

- **PRIME offload under Wayland:** det finns blandade rapporter. Testa `prime-run` både med Wayland-native program och med X11-program via Xwayland.
- **Frysningar kopplade till `nvidia_drm`** har rapporterats på vissa laptops med Ryzen och NVIDIA. Om det händer:
  - Prova att ta bort `fbdev=1`.
  - Pröva en annan drivrutinsversion. GLFS listar flera serier, till exempel r580.
- **HDMI-porten** är på många gaming-laptops kopplad till NVIDIA-kortet. Extern skärm kräver då att `nvidia-drm` fungerar för reverse PRIME, och kortet kan då inte sova.
- **Kerneluppdateringar:** bygg alltid om `nvidia-open` efteråt. `lpkg needs-rebuild` påminner om det.
- **Batteri:** om `runtime_status` aldrig blir `suspended`, kontrollera med `nvidia-smi` vilken process som håller kortet vaket.

## Källor

- GLFS: [NVIDIA-620.73.04](https://www.linuxfromscratch.org/glfs/view/dev/core/nvidia.html), [libglvnd](https://www.linuxfromscratch.org/glfs/view/dev/core/libglvnd.html), [GPU Kernel Options](https://www.linuxfromscratch.org/glfs/view/dev/core/gpuconfig.html)
- NVIDIA README: PRIME Render Offload och Dynamic Power Management (finns i `.run`-paketet under `html/`)
