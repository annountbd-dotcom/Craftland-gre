# Craftland UDP client

Free Fire **Craftland** match-search + UDP join + autoplay client.

Ye module `src/` ko chhoota nahi hai. Sab kuch naye `craftland/` folder
mein hai aur engine (`inspect/`, `src/`) sirf import kiya jaata hai.
Protocol ka source of truth user ka diya hua real capture
(`craftland_full.json`) hai, koi guessed mode/map id nahi.

## Files

| file | kaam |
| --- | --- |
| `proto.py` | protobuf/varint helpers, patch/parse |
| `template.py` | capture se liya gaya TCP match-search template (1401 B) |
| `udp.py` | RUDP header (mask 34012), TEA-CBC, OICQ padding, CRC7, 448 + 2001 builders |
| `tcp.py` | lobby frames (AES-128-CBC), auth / client-info / preload / heartbeat |
| `session.py` | `LobbySearch` (TCP) + `UdpMatch` (HELLO, 3043, 448, ping, 2001) |
| `client.py` | engine login bridge + `run_craftland` |
| `run.py` | CLI |
| `selftest.py` | capture ke against byte-exact check (network nahi; search, HELLO, ACK, join 1/2, 448, 2001) |

## Quick start

Dependencies (Termux; same set as the engine):

```sh
cd ff-panel
pip install -r src/requirements.txt
```

Build-only (bina network, packets print karta hai):

```sh
cd ff-panel
python3 -m craftland.run --build-only \
  --account-id 19147190352 --match-id 2121925571140597762 \
  --search-code DBBC9C2B20468C21FA6EDBD7E4C29EFE1052 \
  --room-code 70DD57F2984302D9B51FB60660C6EF96Q476 \
  --room-name 'ट्यूटोरियल लेवल' --client-version 1.134.21 \
  --udp-key 186251961812848E824CA56F60C3BD19
```

Capture ke against exact check (recommended):

```sh
python3 -m craftland.selftest
```

`src/accs.txt` ke kisi slot se live join:

```sh
python3 -m craftland.run --slot 1 \
  --search-code DBBC9C2B20468C21FA6EDBD7E4C29EFE1052 \
  --movement idle --match-seconds 600 --dump /tmp/craftland-dump
```

Pehle se login kiye account JSON se:

```sh
python3 -m craftland.run --login-json /path/login.json \
  --search-code DBBC9C2B20468C21FA6EDBD7E4C29EFE1052
```

Login JSON shape:

```json
{
  "account_id": 19147190352,
  "token": "<jwt>",
  "aes_ak": "<32 hex>",
  "iv_i": "<32 hex>",
  "functional_addrs": "1.2.3.4:12345",
  "region": "IND",
  "client_version": "1.134.21"
}
```

## Web panel

`./start.sh` ke baad **Craftland** tab kholo:

1. accounts select karo (multi-select),
2. search/map code (default capture wala),
3. room code/name optional, movement `idle`/`walk`, minutes,
4. **Join selected**.

Panel `web/craftland_runner.py` ko subprocess me chalata hai; logs Console
tab me live aate hain. Selection BR squads se alag hai. Job ek time par ek
hi chalta hai (panel-wide). Craftland run me slots ki koi fixed limit nahi —
jitne accounts select karoge (ya Manual IDs me doge), sab chalenge.

**Manual ID**: checkbox ke bajaye `Manual IDs` field me UID / in-game ID /
slot number comma-separated daal sakte ho (jaise `8547998673, 3`). ID
`src/accs.txt` me saved honi chahiye, warna login token nahi milega.

**Guest ID add karna**: Craftland tab ke neeche `Add guest ID manually` card
me asli guest UID + password daalo. Panel engine se login verify karta hai
(`web/guest_login.py`), success par account `src/accs.txt` me append ho jaata
hai aur slot number UI me dikhta hai. Wahi slot tick karke ya Manual IDs me
slot/UID daal ke turant run kar sakte ho. Password plain text me store hota
hai (accs.txt format), isliye shared/leaked na karo.

**Generate tab ab attached generator use karta hai**: panel
`.antigem/uploads/.../app.py` (original file untouched) ko headless wrapper
`web/guest_gen.py` se chalata hai — register, token, MajorRegister,
MajorLogin, bio. Accounts seedhe `src/accs.txt` me append hote hain. Purana
`src/generate_accounts.py` flow Generate tab se hata diya gaya hai. "How
many" me jo count doge, wrapper exactly utne hi accounts save karta hai
(parallel overshoot guard).

Garena ek public IP par ~10 guest registrations ke baad `429` deta hai.
Isliye wrapper `guest:register` rotating public proxies se parallel karta
hai (baaki token/login/bio steps normal). Proxy pool background me fetch
hota hai; Console me `proxy scan: N probes, M accounts` progress dikhti
hai. Isse 10 ka IP limit cross hota hai, par 50/100 batch me time lagega.

Generator ka purana SDK user-agent Garena par HTTP 429 kha raha tha, isliye
wrapper current user-agent inject karta hai. Original script ka 5-minute TCP
"keep online" bot jaan-boojh kar off hai (job process turant band hota hai,
aur woh extra data khaata hai). Generation me internet/data lagega.

**Match tracker**: Craftland runner har match start/end par machine-readable
`__TRACK__` line bhejta hai. Panel use Dashboard aur Craftland tab me dikhata
hai — all-time completed matches aur abhi match me chal rahe bots (name,
match id, room, elapsed). Totals `ff-panel/.state/craftland_tracker.json` me
persist hote hain; panel restart par live list clear ho jaati hai.

## Flow

```
TCP  auth (83 14) -> 1d14 client info -> 0e14 0820 preload
     <- 0e00 f4=32 -> 0e14 search request (patched template)
     -> 0e14 080f heartbeat / 1s
     <- 0e00 f4=16  {server, key, mask, match, room}
UDP  HELLO -> server HELLO + ACK
     3043 step 1 -> 3044 + 3045(step1) -> ACK 0100
     3043 step 2 -> 3044 + 3045(step2) -> ACK 0200
     448 (twice, 0.6 s gap)
     cmd 2000 tick echo, cmd 3 ping, cmd 2001 state upload
     <- cmd 2001 plaintext self-state: position adopt hoti hai
     <- cmd 103 match end: naya search + rejoin (budget tak)
```

448 body (270 B) aur search request (1401 B) dono capture se
**byte-for-byte** reproduce hote hain — `selftest.py` verify karta hai.

## Options worth knowing

* `--search-code` / `--map-code` — map code **ya** room code, dono chalte
  hain; room code ko `#FREEFIRE` prefix ke saath paste karo
  (`#FREEFIRE3F7A...Q678`). Default capture wala map code hai, jo abhi queue
  me ja sakta hai agar wo room band ho.
* `--room-code`, `--room-name` — 448 ke andar jaate hain; 0e00 f4=16 aane
  par wahan se override ho jaate hain.
* `--movement idle|walk` — `idle` capture jaisa still state bhejta hai,
  `walk` spawn ke aas-paas **circle** me ghoomta hai (default radius 140,
  speed 220). Pehle seedha line me chalta tha aur 10-15 s me map se bahar
  gir ke mar jaata tha. `--walk-radius` / `--walk-speed` se tune karo.
  Default update rate 0.1 s (~10 Hz); `--movement-interval` se badlo.
* `--start-pos x,y,z` — capture position default `-4037,4500,-36397`.
  Server ka plaintext `2001` aate hi uski position adopt ho jaati hai, is
  liye doosre map par spawn galat hone se fall/death nahi hota.
* `--match-seconds` / panel `Minutes` — **total budget**. Match server jaldi
  end kare (`cmd 103`) to client turant naya match search karke rejoin karta
  hai, budget khatam hone tak.
* `--no-rejoin` — sirf pehla match chalao, end hote hi ruk jao.
* `--rejoin-delay` — rejoin se pehle ka wait (default 2 s).
* `--dump DIR` — har UDP datagram + S2C TCP frame hex save karta hai.

## Known limitations (important)

1. **Post-join world packets (`99 / 176 / 849 / 1364 / 726 / ...`) ka key
   alag hai.** Join key unhe decrypt nahi karta. Engine ki tarah client unhe
   ignore karta hai; pehle hum unhe galat `oid+1` ACK bhej rahe the, jisse
   server ka reliable-order window bigadta tha aur session ~10-15 s me drop
   ho jaata tha. Ab sirf HELLO / join / `101` / `130` jaisi control packets
   ACK hoti hain.
2. Movement client-side `2001` format se chalta hai, lekin jab server apna
   plaintext `2001` bhejta hai to wahi position base ban jaati hai
   (`server_states` counter). Isse capture wale map ke bahar spawn/death
   avoid hota hai.
3. **`f15` (1264 B) account/device-specific opaque blob hai** (f3 441 B,
   f7 26 B, f11 737 B). Template sirf safe fields patch karta hai
   (`account_id`, search code, locale, version). Agar lobby reject kare
   to usi account ka fresh capture chahiye; `template.py` me replace kar
   dena.
4. Capture auth prefix `83 14` aur client version `1.134.21` use hote
   hain, jabki engine login `2.133.21` hai. Dono versions align na hone
   par `0e00 f4=16` na aaye to `--client-version` explicit do.
5. Live join + movement test ho chuka hai (multiple accounts ek hi room me).
   Room/search code ephemeral hota hai: room band ho jaye to search queue
   (`f4=25`) me chala jaata hai. Us case me naya room/map code do.

## Safety

* `src/` ke original files modify/move/rename nahi hote.
* Login ke liye `src/accs.txt` sirf read hota hai.
* Panel chal raha ho to `PANEL_PORT` default `8787` hai; ye client alag
  process hai.
