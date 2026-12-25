# Nätlabb

[Nätlabb](https://github.com/felixarvid2/natlabb) är ett eget program i menyn för att rita nät och bygga dem på riktigt, ungefär som Packet Tracer. Datorer och routrar blir nätverksnamnrymder i kerneln, kablar blir veth-par och switchar blir bryggor. AI-agenten kan rita, bygga och felsöka nätet åt dig.

## Installera

`tools/cosmic/install-all.sh` installerar det tillsammans med skrivbordet. Separat:

```bash
sudo lpkg install natlabb
```

Kerneln måste vara byggd med raderna under *Nätlabb* i [`ai-native.config`](../recipes/linux/ai-native.config). Har du en kernel från före dem bygger du om den. `linux` har samma version som förut, så `lpkg upgrade` märker inte ändringen:

```bash
sudo lpkg install linux
sudo lpkg install nvidia-open        # byggs mot den nya kerneln
sudo reboot
```

Utan raderna fungerar vanliga nät med datorer, switchar och routrar, men inte VLAN, VXLAN, länkaggregering, kabelegenskaper, port security, 802.1X eller IPsec över IPv4. Raderna för QoS, VRF, PPPoE och trådlöst nät kom till med Nätlabb 0.10.0. Har kerneln bara de äldre raderna är det de fyra som saknas.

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
| Trafikfångst i Wireshark | Wireshark | BLFS |
| DNS, databas, e-post, katalog, Samba | BIND, PostgreSQL, Postfix, Dovecot, OpenLDAP, Samba | BLFS |
| DHCP | `dnsmasq` (server) och ISC `dhclient` (klient) | inget recept än |
| Open vSwitch | `openvswitch` (kernelmodulen är med) | inget recept än |
| OSPF, BGP, RIP, IS-IS, EVPN, PIM och VRRP | `frr`, `keepalived` | inget recept än |
| Fångst i Nätlabbs egen flik | `tcpdump` | inget recept än |
| Rättning av egna uppdrag med portar och DNS | `nc` från OpenBSD (`netcat-openbsd`) och `dig` | inget recept än |
| Hastighetsmätning | `iperf3` 3.12 eller nyare | inget recept än |
| PPPoE | `ppp` (`pppd`) och `rp-pppoe` (`pppoe-server`) | inget recept än |
| Trådlöst nät på simulerade radiokort | `iw`, `hostapd` och `wpa_supplicant` | BLFS (`hostapd`: inget recept än) |
| IPsec med certifikat | strongSwan och `openssl` | `openssl` finns, strongSwan har inget recept än |
| Övriga tjänster och VPN | nginx, HAProxy, FreeRADIUS, hostapd, strongSwan med flera | inget recept än |

Filservern med NFS: kernelns klient går till version 4.1, så montera utan `vers=` eller med `vers=4.1`.

`ping` i LFS kommer från Inetutils och klarar bara IPv4. Använd `ping6` för IPv6 i en labb.

## Brandväggen

Näten i en labb ligger i egna namnrymder med egna regler, så [datorns brandvägg](brandvagg.md) påverkar dem inte. Två fall rör datorn själv:

- **VXLAN till en annan dator** kommer in på UDP 4789, som är stängd. Öppna den med en fil i `/etc/nftables.d/`: `udp dport 4789 accept`, helst bara från den andra datorns adress.
- **`BRIDGE_NETFILTER` är avstängt i kerneln.** Annars skulle kedjan `forward`, som kastar allt, också stoppa trafik mellan två portar i en labbs brygga.
