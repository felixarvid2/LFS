# Nätlabb

[Nätlabb](https://github.com/felixarvid2/natlabb) är ett eget program i menyn för att rita nät och bygga dem på riktigt, ungefär som Packet Tracer. Datorer och routrar blir nätverksnamnrymder i kerneln, kablar blir veth-par och switchar blir bryggor. AI-agenten kan rita, bygga och felsöka nätet åt dig.

## Installera

`tools/cosmic/install-all.sh` installerar det tillsammans med skrivbordet. Separat:

```bash
sudo lpkg install natlabb
```

Programmen som gör datorerna, routrarna och switcharna i en labb fullständiga har egna recept och installeras för sig, eftersom skrivbordet inte behöver dem:

```bash
sudo lpkg install dnsmasq dhclient frr openvswitch tcpdump iperf3 hostapd ppp rp-pppoe
```

`libyang`, som FRR behöver, följer med. Från BLFS behövs [libpcap](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libpcap.html), och [json-c](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/json-c.html), [libnl](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libnl.html) och CMake, som bygglistan redan har. Se nedan [vad de gör på datorn](#vad-programmen-gör-på-datorn).

Kerneln måste vara byggd med raderna under *Nätlabb* i [`ai-native.config`](../recipes/linux/ai-native.config). Med receptet för 7.3.11 eller nyare är de med. PPPoE, trådlöst nät, VRF och QoS kom med i 7.3.11, så har du en äldre kernel uppgraderar du den:

```bash
sudo lpkg install linux
sudo lpkg install nvidia-open        # byggs mot den nya kerneln
sudo reboot
```

Utan raderna fungerar vanliga nät med datorer, switchar och routrar, men inte VLAN, VXLAN, länkaggregering, kabelegenskaper, port security, 802.1X eller IPsec över IPv4. Raderna för QoS, VRF, PPPoE och trådlöst nät kom till med Nätlabb 0.10.0, och de för MPLS med versionen efter. Har kerneln bara de äldre raderna är det dessa som saknas.

Receptet är låst till en commit. För att uppgradera ändrar du version och commit i `recipes/natlabb/recipe.toml`. Nätlabb söker själv efter nya versioner men installerar dem inte här, eftersom det bara kan göra det med `apt`.

## Agenten

Tryck på **AI** i verktygsraden och skriv till exempel "två kontor med en router mellan, och testa att alla når varandra".

- **Förvald AI:** systemagenten, när `/etc/ai/agent.toml` finns. Du måste vara med i `ai-users`. Under *Inställningar* i panelen väljer du den lokala modellen (`sudo ai-local on`) eller en egen API-nyckel.
- **Så hänger det ihop:** Nätlabb ansluter till `goose serve` över ACP och ger agenten egna verktyg för just det samtalet, genom en MCP-server på `127.0.0.1` med en engångsnyckel. Ingenting behöver ställas in i goose.
- **Rättigheter:** verktygen körs av Nätlabb som du, inte av agenten. Ritningen får agenten ändra (med *Ångra*), men den frågar innan den bygger eller river. Bygget går genom en hjälpprocess som startas med `pkexec` och ditt lösenord. Användaren `ai` nekas den i `99-ai-deny.rules`.
- **Det här skickas:** frågan och det verktygen läser ur ritningen. Lösenord och nycklar tas bort först, och reglerna i `[privacy]` gäller.
- **Terminalen:** `natlabb ai --check "hej"` provar förbindelsen, och `natlabb ai labb.json "lägg till en webbserver"` arbetar på en fil.

## Det som behöver fler program

*Hjälp → Välkommen och guide → Kontroll av datorn* visar vad som saknas. Nätlabb säger också till innan det bygger något som inte går.

| Behövs till | Program | Finns i |
|---|---|---|
| Datorer, routrar, switchar, VLAN, VXLAN, brandväggar, NAT | `iproute2`, `procps-ng`, `nftables` | LFS och receptet `nftables` |
| Containrar som enheter | `podman` | receptet `podman` ([containrar.md](containrar.md)) |
| Virtuella maskiner | QEMU | BLFS |
| Nätverksstart (PXE) av virtuella maskiner | iPXE i det virtuella nätverkskortet | följer med QEMU, och startfilen delas ut av `dnsmasq` |
| Ett labb över flera datorer | `ssh` och `sshd` | OpenSSH i BLFS |
| Trafikfångst i Wireshark | Wireshark | BLFS |
| DNS, databas, e-post, katalog, Samba | BIND, PostgreSQL, Postfix, Dovecot, OpenLDAP, Samba | BLFS |
| DHCP, DHCP-relä, routerannonser och enkel DNS | `dnsmasq` (server) och `dhclient` (klient) | recepten `dnsmasq` och `dhclient` |
| Open vSwitch | `ovs-vsctl`, `ovs-vswitchd` | receptet `openvswitch` |
| OSPF, BGP, RIP, IS-IS, PIM, EVPN, BFD och MPLS | FRR | receptet `frr` (med `libyang`) |
| Fångst i Nätlabbs egen flik | `tcpdump` | receptet `tcpdump` |
| Hastighetstestet | `iperf3` | receptet `iperf3` |
| Trådlöst nät | `hostapd`, `iw` och `wpa_supplicant` | receptet `hostapd`, de andra i BLFS |
| 802.1X på switchportar | `hostapd`, `wpa_supplicant` och FreeRADIUS | som ovan, FreeRADIUS har inget recept än |
| PPPoE | `pppd` och `pppoe-server` | recepten `ppp` och `rp-pppoe` |
| Redundant gateway (VRRP) | `keepalived` | inget recept än |
| Grannupptäckt (LLDP) | `lldpd` | inget recept än |
| NAT64 | `tayga` | inget recept än |
| DNSSEC och DNS64 | BIND med `dnssec-keygen` och `dnssec-signzone` | BLFS |
| Rättning av egna uppdrag med portar och DNS | `nc` från OpenBSD och `dig` | inget recept än för `nc`, `dig` följer med BIND i BLFS |
| IPsec med certifikat | strongSwan och `openssl` | `openssl` finns, strongSwan har inget recept än |
| Övriga tjänster och VPN | nginx, HAProxy, strongSwan med flera | inget recept än |

WPA3 kräver att `wpa_supplicant` är byggd med `CONFIG_SAE=y`, som BLFS inte har med. Det gäller även riktiga WPA3-nät, se [bygglistan](bygglista.md).

Filservern med NFS: kernelns klient går till version 4.1, så montera utan `vers=` eller med `vers=4.1`.

`ping` i LFS kommer från Inetutils och klarar bara IPv4. Använd `ping6` för IPv6 i en labb.

## Vad programmen gör på datorn

Inget av recepten öppnar en port eller ändrar datorns egna nät. Programmen körs av Nätlabb, inne i en labbs namnrymder:

- **`dnsmasq`, `frr`, `hostapd`, `ppp`, `rp-pppoe`, `iperf3` och `dhclient`** installeras utan tjänst. Datorns egna adresser, rutter och wifi sköts av NetworkManager som förut.
- **`openvswitch`** har en databas och en switch som måste vara igång. systemd lyssnar på `/run/openvswitch/db.sock`, som bara root kan öppna, och startar dem första gången Nätlabb använder Open vSwitch. Sedan går de till nästa omstart. `sudo systemctl stop openvswitch ovs-vswitchd ovsdb-server` stänger dem tidigare.
- **`tcpdump`** kräver root. Agentens användare `ai` kan alltså inte avlyssna nätet.
- **`dhclient`** har inte haft stöd från ISC sedan 2022. Den är med för att den är den enda klient som Nätlabb kan använda för DHCPv6, och den pratar bara med servrar i din labb. Klarar du dig med IPv4 kan du hoppa över den och använda BusyBox `udhcpc` i stället.
- **`frr`** skapar användaren `frr` och gruppen `frrvty`, som routingdemonerna körs som.

## Brandväggen

Näten i en labb ligger i egna namnrymder med egna regler, så [datorns brandvägg](brandvagg.md) påverkar dem inte. Två fall rör datorn själv:

- **VXLAN till en annan dator** kommer in på UDP 4789, som är stängd. Öppna den med en fil i `/etc/nftables.d/`: `udp dport 4789 accept`, helst bara från den andra datorns adress. Ett labb som delas över flera datorer använder i stället UDP 14789, som öppnas på samma sätt på alla datorerna. Datorerna som inte kör fönstret behöver dessutom `sshd`.
- **`BRIDGE_NETFILTER` är avstängt i kerneln.** Annars skulle kedjan `forward`, som kastar allt, också stoppa trafik mellan två portar i en labbs brygga.

## Provat

2026-12-25, i en virtuell maskin utan KVM, inte på laptopen: 7.3.11 med båda fragmenten, riktig systemd, och programmen byggda med `lpkg` från recepten här. 52 av Nätlabbs egna nättester, de som gäller de här programmen:

| Del | Program | Tester |
|---|---|---|
| DHCP för IPv4 och IPv6, routerannonser, falska DHCP-servrar | `dnsmasq`, `dhclient`, `openvswitch` | 9 |
| Trådlöst nät, WPA2 och WPA3 | `hostapd` (och `wpa_supplicant` med `CONFIG_SAE=y`) | 2 |
| PPPoE med rätt och fel lösenord | `ppp`, `rp-pppoe`, `tcpdump` | 1 |
| Hastighetstestet | `iperf3` | 1 |
| OSPF, OSPFv3, BGP, RIP, RIPng, IS-IS, PIM, EVPN, VRF | `frr` | 15 |
| VLAN, VXLAN, länkaggregering, STP, spegling, port security, QoS och `netem` | `openvswitch`, `tcpdump` | 24 |

Alla är godkända, men tre först efter en ändring:

- **RIP och RIPng startade inte med FRR 10**, som inte längre låter `ripd` och `ripngd` läsa egna filer. Receptet för `natlabb` rättar det med `frr-10-rip.patch`. Rättningen finns nu i Nätlabbs eget repo ([#85](https://github.com/felixarvid2/natlabb/pull/85)), så patchen tas bort när receptet går till nästa version.
- **OSPF när en länk går ner** fungerar, men testet räknade med vägar som FRR 10 visar som inaktiva. Bara testet ändrades, även det i #85.
- **Open vSwitch i användarläge** behöver `/dev/net/tun`. systemd skapar den vid start, men det steget var avstängt i den virtuella maskinen.

Open vSwitch startar först när det används: det första `ovs-vsctl` tog 11 sekunder i den virtuella maskinen, där processorn emuleras.

MPLS med L3VPN och EVPN med distribuerad gateway kommer i versionen efter 0.10.0. De är provade ur Nätlabbs eget repo samma dag, med FRR 10.7.1 byggd med receptet här (nu även `ldpd`) och 7.3.10 med raderna för MPLS. FRR byggdes i en container med Ubuntus GCC 13, inte på laptopen.
