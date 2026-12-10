# Brandväggen

En laptop som byter wifi mellan hemmet, kaféer och tåg ska inte svara på något som datorn inte själv bett om. Brandväggen är nftables med en regeluppsättning som släpper in svar på det datorn skickar ut, och inget annat.

## Installera

```bash
lpkg install nftables          # bygger libmnl och libnftnl först om de saknas
sudo systemctl start nftables  # receptet aktiverar tjänsten från nästa start
```

nftables finns inte i BLFS. Bokens kapitel om brandvägg använder iptables, och BLFS bygger iptables utan nftables, medan kerneln här har nf_tables (`CONFIG_NFT_CT` och `CONFIG_NFT_LIMIT` i [ai-native.config](../recipes/linux/ai-native.config)). Recepten bygger källkoden från netfilter.org:

| Paket | Version | Kontroll |
|---|---|---|
| `libmnl` | 1.0.5 | sha256 samma som Arch Linux paket |
| `libnftnl` | 1.3.2 | signaturen kontrollerad med Netfilter Core Teams nyckel `8C5F 7146 A175 7A65 E242 2A94 D70D 1A66 6ACF 2B21` |
| `nftables` | 1.1.7 | som libnftnl |

Man-sidorna byggs inte, eftersom de kräver asciidoc. `nft(8)` finns på <https://www.netfilter.org/projects/nftables/manpage.html>.

## Regeluppsättningen

`/etc/nftables.conf` laddas av `nftables.service` innan nätverket kommer upp (`Before=network-pre.target`).

| Kedja | Standard | Släpps igenom |
|---|---|---|
| `input` | släpp | svar på det datorn skickat (`ct state established,related`), `lo`, ping och ICMP-felmeddelanden (högst 20 per sekund), IPv6:s grannupptäckt och routerannonser, DHCPv6-svar, och det som filerna i `/etc/nftables.d/` öppnar |
| `forward` | släpp | ingenting: datorn är ingen router |
| `output` | släpp igenom | allt |

DHCPv4 går förbi brandväggen, eftersom NetworkManager använder en rå socket. Det som släpps räknas: `sudo nft list chain inet filter input` visar räknaren `dropped`.

## Öppna en port

Ändra inte `/etc/nftables.conf`. Lägg en fil per tjänst i `/etc/nftables.d/`. Exempel finns i `/usr/share/doc/nftables/ai-examples/`:

```bash
sudo cp /usr/share/doc/nftables/ai-examples/ssh.nft /etc/nftables.d/
sudo nft -c -f /etc/nftables.conf      # kontrollera först
sudo systemctl reload nftables
```

| Exempel | Innehåll |
|---|---|
| `ssh.nft` | `tcp dport 22 accept` |
| `mdns.nft` | `udp dport 5353 accept`, för `.local`-namn och för att hitta skrivare |
| `local-only.nft` | port 8080 bara från det lokala nätet, till exempel för en utvecklingsserver |

Filerna läses in mitt i `input`-kedjan, så en rad i dem är en vanlig nft-regel.

## När något går fel

- **Ett fel i en fil:** `systemctl reload` laddar allt i en transaktion. Ett fel lämnar de gamla reglerna orörda, och felet står i `journalctl -u nftables`.
- **Ett fel vid start:** då laddas reservreglerna `/usr/share/nftables/fallback.nft`, som bara släpper in svar. Datorn blir alltså stängd, inte öppen. Tjänsten står som `failed`, och hälsokollen säger till. Rätta filen och kör `sudo systemctl restart nftables`.
- **Brandväggen avstängd:** hälsokollen varnar med "The firewall is off".
- **Stänga av tillfälligt:** `sudo systemctl stop nftables`, och `start` igen. Stopp tömmer alla regler.

## Agenten

Agenten kan inte läsa de laddade reglerna, eftersom `nft list ruleset` kräver `CAP_NET_ADMIN`. Verktyget `firewall` i `network`-servern visar i stället:

- om `nftables.service` är igång,
- regelfilerna och portarna de öppnar,
- varje port något lyssnar på, och vem som når den: bara datorn, nätet genom en öppning, nätet för att brandväggen är av, eller ingen (blockerad). Vilket program som lyssnar syns bara för root.

Fråga till exempel `ai varför når jag inte min dator med ssh?`. Agenten kan svara att `sshd` lyssnar på 22 men att ingen fil öppnar porten, och föreslå `ssh.nft`.

Ändra brandväggen kan bara du. `/etc/nftables.conf` och `/etc/nftables.d/` är skyddade i `changes`-servern, och `nftables.service` står på listan över tjänster som agenten inte får starta om.
