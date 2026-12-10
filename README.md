# FF Panel — VPS deploy bundle

Craftland UDP bot + guest generator + match tracker ka self-contained bundle.
Panel ka HTTP server **stdlib-only** hai; engine aur generator ke liye Python
packages chahiye.

> **Private rakho:** `src/accs.txt` me tumhare asli guest accounts hain
> (UID, password, tokens). Is folder/zip ko kisi ko mat bhejo. Server par
> `chmod 600 src/accs.txt` kar dena.

---

## 1. Kya andar hai

```
ff-panel-vps/
├── app.py                 guest generator (attached original, unmodified copy)
├── start.sh               launcher (venv auto-detect, PORT + volume support)
├── Dockerfile             Railway / container image
├── railway.json           Railway build + healthcheck config
├── src/                   engine + generator modules + requirements
│   ├── accs.txt           accounts (YOUR DATA — private)
│   ├── requirements.txt   pip packages
│   ├── nggl_core.py       login engine (Craftland / token login)
│   ├── main.py, br_*.py   BR ranked match stack
│   └── shared_accounts.py accs.txt reader/writer
├── craftland/             Craftland UDP client (proto/session/udp/client)
├── web/
│   ├── server.py          panel HTTP server + job manager + SSE
│   ├── tracker.py         persistent match tracker
│   ├── guest_gen.py       generator wrapper (proxy rotation included)
│   ├── guest_login.py     manual UID+password verify
│   ├── craftland_runner.py
│   ├── runner.py          BR match runner
│   └── static/            UI (index.html, app.js, style.css)
└── deploy/
    ├── ff-panel.service   systemd unit
    └── nginx.conf.example basic-auth reverse proxy
```

`inspect/`, `tools/`, `token_cache.json` aur purane logs bundle me nahi hain.
Token cache pehli login par khud ban jaata hai. Tracker state `.state/` me
pehli Craftland run par banega.

---

## 2. VPS par upload

Local machine se (folder ko ghar me upload karke sudo se `/opt` me move karo,
kyunki `/opt` root-owned hota hai):

```bash
scp -r ff-panel-vps user@YOUR_VPS_IP:~/
ssh user@YOUR_VPS_IP
sudo mkdir -p /opt
sudo mv ~/ff-panel-vps /opt/ff-panel
sudo chown -R "$USER":"$USER" /opt/ff-panel
```

Ya `ff-panel-vps.tar.gz` / `ff-panel-vps.zip` upload karke:

```bash
sudo mkdir -p /opt
sudo tar -xzf ~/ff-panel-vps.tar.gz -C /opt
# zip ho to: sudo apt install -y unzip && sudo unzip ~/ff-panel-vps.zip -d /opt
sudo mv /opt/ff-panel-vps /opt/ff-panel
sudo chown -R "$USER":"$USER" /opt/ff-panel
```

Ubuntu/Debian par packages:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
# agar pycryptodome build fail ho:
# sudo apt install -y build-essential python3-dev
```

---

## 3. Install + pehla run

```bash
cd /opt/ff-panel
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r src/requirements.txt
chmod +x start.sh
chmod 600 src/accs.txt
PANEL_HOST=127.0.0.1 PANEL_PORT=8787 ./start.sh
```

Test:

```bash
curl -I http://127.0.0.1:8787/
```

### Browser me kaise khole (VPS par panel localhost-only hai)

**Sabse safe — SSH tunnel** (apne laptop/phone se):

```bash
ssh -L 8787:127.0.0.1:8787 user@YOUR_VPS_IP
```

Phir browser me: `http://127.0.0.1:8787`

**Public domain ke saath** — Section 5 ka nginx + basic auth use karo.
`PANEL_HOST=0.0.0.0` sirf tab karo jab firewall + auth proxy laga ho. Panel
me khud ka login nahi hai.

---

## 4. systemd service (recommended)

```bash
sudo useradd -r -s /usr/sbin/nologin ffpanel || true
sudo chown -R ffpanel:ffpanel /opt/ff-panel
sudo chmod 600 /opt/ff-panel/src/accs.txt

sudo cp /opt/ff-panel/deploy/ff-panel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ff-panel
sudo systemctl status ff-panel
```

Logs:

```bash
journalctl -u ff-panel -f
```

Restart / stop:

```bash
sudo systemctl restart ff-panel
sudo systemctl stop ff-panel
```

---

## 5. Railway par deploy

Bundle me `Dockerfile` + `railway.json` hain, isliye Railway direct deploy
kar sakta hai.

### Option A — Railway CLI (folder se)

```bash
npm i -g @railway/cli     # ya Railway docs ka installer
railway login
cd ff-panel-vps
railway init              # new project
railway up                # build + deploy
```

Dashboard me:

1. Service → **Settings → Volumes → New Volume**, mount path **`/data`**
2. **Variables** me add karo:
   ```
   PANEL_USER=admin
   PANEL_PASS=<long-random-password>
   ```
   (`PANEL_HOST` / `PORT` Dockerfile aur Railway khud handle karte hain)
3. **Settings → Networking → Generate Domain**
4. Domain kholo → browser basic-auth prompt → login

### Option B — GitHub

1. Bundle ko **private** GitHub repo me push karo (`src/accs.txt` bhi, isliye
   repo private hi rakho)
2. Railway → **New Project → Deploy from GitHub repo**
3. Same volume (`/data`), variables aur domain steps karo

### Railway specifics

- Railway `PORT` env deta hai; `start.sh` usi par bind karta hai. Manually
  `PANEL_PORT` set mat karo.
- **Volume `/data` zaroori hai.** Iske bina har redeploy par accounts/tracker
  reset ho jayenge. `PANEL_DATA_DIR=/data` Dockerfile me set hai; start.sh
  `src/accs.txt` aur `.state/` ko volume par symlink karta hai.
- **Ek hi replica** rakho. Multi-replica me alag jobs/volumes conflict karenge.
- `/healthz` auth-free healthcheck endpoint hai (Railway isi ko use karta hai).
- Basic auth ke bina Railway URL public hai — `PANEL_USER` / `PANEL_PASS`
  zaroor set karo.
- Free/trial plan par credit/sleep limits ho sakti hain; long Craftland
  sessions ke liye paid plan better hai.
- Outbound HTTP (generator) chalega. Outbound UDP kuch platforms par block
  hota hai — Craftland join fail ho to platform limitation ho sakti hai.

## 6. Public access (nginx + basic auth)

```bash
sudo apt install -y nginx apache2-utils
sudo htpasswd -c /etc/nginx/.htpasswd admin   # password poochhega

sudo cp /opt/ff-panel/deploy/nginx.conf.example \
        /etc/nginx/sites-available/ff-panel
sudo nano /etc/nginx/sites-available/ff-panel   # server_name badlo
sudo ln -s /etc/nginx/sites-available/ff-panel \
           /etc/nginx/sites-enabled/ff-panel
sudo nginx -t && sudo systemctl reload nginx
```

HTTPS (optional, Let's Encrypt):

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d panel.example.com
```

Firewall:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw deny 8787
sudo ufw enable
```

> Port 8787 ko internet par kabhi direct expose mat karo. Panel se koi bhi
> apne accounts delete/import kar sakta hai aur jobs chala sakta hai.

---

## 7. Panel use — short notes

- **Generate tab** — count (1–500), prefix, region. Wrapper `app.py` ko
  headless chalata hai aur accounts seedhe `src/accs.txt` me append karta hai.
  Garena ek IP par ~10 registrations ke baad `429` deta hai, isliye wrapper
  rotating proxies se parallel register karta hai. Console me
  `proxy scan: N probes, M accounts` dikhega. 50+ batch me kuch minute lag
  sakte hain; job beech me band mat karo. Exact count hi save hota hai.
- **Craftland tab** — accounts select karo (koi 16-ID limit nahi), search code
  daalo, movement `walk`, duration set karo. Start par har bot join karta hai;
  match end / timeout / disconnect par rejoin hota hai. Settings:
  `--walk-radius` / `--walk-speed` `craftland/run.py` me.
- **Match tracker** — Dashboard aur Craftland tab me total matches + live bots.
  Totals `.state/craftland_tracker.json` me persist hote hain; live list job
  khatam hone par clear.
- **Accounts tab** — import/export/delete. Manual guest add Craftland tab me.
- **Console tab** — live logs (SSE).
- **Matches tab** — BR ranked stack (squad of 4). Craftland se alag hai.

### Account format (`src/accs.txt`)

Pipe-delimited, ek line per account:

```
uid|pass|name|region|open_id|access_token|jwt|ingame_id|game_url|platform
```

Ya ek JSON object per line. Panel ka Accounts tab import/export karta hai.

### Environment variables

| Variable | Default | Use |
|---|---|---|
| `PANEL_HOST` | `127.0.0.1` | bind address (Docker/Railway: `0.0.0.0`) |
| `PANEL_PORT` | `8787` (ya `PORT`) | port; Railway ka `PORT` auto-use hota hai |
| `PANEL_USER` / `PANEL_PASS` | empty | HTTP Basic auth (public host par set karo) |
| `PANEL_DATA_DIR` | empty | volume dir; accs.txt + `.state` persist (Railway: `/data`) |
| `GUEST_GEN_APP` | `./app.py` | generator script path |
| `GUEST_GEN_ACCS` | `./src/accs.txt` | generated accounts go here |
| `GUEST_GEN_TMP` | system temp | generator work dir |

Generated accounts `src/accs.txt` me hi append hote hain by default, isliye
koi separate path set karne ki zaroorat nahi.

---

## 8. Backup / update

Backup (accounts + tracker):

```bash
sudo tar -czf ff-panel-backup-$(date +%F).tar.gz \
  -C /opt/ff-panel src/accs.txt .state 2>/dev/null
```

Update (code replace, data safe):

```bash
cd /opt/ff-panel
sudo systemctl stop ff-panel
sudo cp -r /path/to/new/web ./web
sudo cp -r /path/to/new/craftland ./craftland
sudo cp /path/to/new/app.py ./app.py
sudo chown -R ffpanel:ffpanel .
sudo systemctl start ff-panel
```

`src/accs.txt`, `.state/` aur `token_cache.json` ko overwrite mat karo.

---

## 9. Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError` | `.venv/bin/pip install -r src/requirements.txt`; panel me **Install requirements** bhi hai |
| Panel khulta nahi | `systemctl status ff-panel`; `ss -ltnp \| grep 8787`; firewall |
| Generator 0 accounts | Console me proxy scan dekho; network/proxy block; thodi der baad retry |
| Generator rate-limit | Wrapper khud proxy rotate karta hai; job chalne do |
| Craftland join fail | search code valid + account IND; panel Console me stage error dekho |
| Tracker 0 | purane runs count nahi hote; naya Craftland match chalao |
| SSE/logs nahi aate | nginx me `proxy_buffering off;` aur long `proxy_read_timeout` |

Panel ko restart karne par live bots list clear ho jaati hai (totals rehte
hain) — ye normal hai, kyunki purane sessions naye process ke control me nahi
hote.
