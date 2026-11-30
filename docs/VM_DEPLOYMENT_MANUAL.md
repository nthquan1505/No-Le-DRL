# No-Le-DRL — VM Deployment & Auto-Update Manual (2 vCPU / 4 GB RAM)

This manual covers deploying **No-Le-DRL** on a fresh **Ubuntu/Debian Linux VM (2 vCPUs, 4 GB RAM)** with:
1. Swap & CPU/RAM tuning for `intfloat/multilingual-e5-small` + FastAPI + Playwright.
2. Persistent **Web App Service** (`nole-drl-server` via `systemd` on port `8000`).
3. Persistent **Ngrok Web Tunnel Service** (`nole-drl-ngrok` via `systemd`).
4. **GitHub Auto-Update** (`update.sh` + `cron`) that preserves the live SQLite database (`drl_database.db*`).

---

## 1. VM Preparation (2 vCPUs, 4 GB RAM)

### 1.1 Create a 4 GB Swap File (Critical for 4 GB RAM)
Command to access VM: 
- Download the VM's .pem key
- Open PowerShell
- icacls "pathtofile\NLDRL-hostVM_key.pem" /inheritance:r
- icacls "pathtofile\NLDRL-hostVM_key.pem" /grant:r "$(whoami):R"
- ssh -i "pathtofile\rss-event-vm_key.pem" vttaan@104.208.89.168
Installing PyTorch/Transformers and running `intfloat/multilingual-e5-small` alongside Playwright Chromium can spike memory above 4 GB. Add a 4 GB swapfile first:

```bash
sudo fallocate -l 4G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Prefer keeping active app pages in RAM
sudo sysctl vm.swappiness=10
echo 'vm.swappiness=10' | sudo tee -a /etc/sysctl.conf

free -h
```

### 1.2 Install System Packages
```bash
sudo apt-get update
sudo apt-get install -y git curl sqlite3 python3 python3-venv python3-pip
```

---

## 2. Clone Repository & Set Up Python Environment

Replace `<USER>` with your Linux username (e.g. `ubuntu`) and `<BRANCH>` with the branch you want deployed on the VM (e.g. `main` or `frontend_demo`):

```bash
cd ~
git clone https://github.com/nthquan1505/No-Le-DRL.git
cd ~/No-Le-DRL
git checkout <BRANCH>
```

### 2.1 Create `.venv` & Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip

# Core server, FastAPI, SQLAlchemy, APScheduler, Playwright
pip install -r requirements.txt

# ML stack (sentence-transformers + torch for E5 embeddings) & dev tools
pip install -e ".[ml,dev]"
```

### 2.2 Install Playwright Chromium & OS Libraries (if scraping is enabled)
```bash
.venv/bin/playwright install chromium
sudo .venv/bin/playwright install-deps chromium
```

### 2.3 Pre-Warm the E5 Model Cache
Download `intfloat/multilingual-e5-small` once so the `systemd` service boots quickly:

```bash
.venv/bin/python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small')"
```

---

## 3. Configure `.env`

```bash
cp .env.example .env
nano .env
```

Key variables to set in `.env`:
- `ADMIN_TOKEN`: Strong token for `/admin` console login.
- `GEMINI_API_KEY` / `CUSTOM_LLM_URL`: LLM extractor credentials (optional for offline fallback).
- `FB_PROXY_URL`: Optional residential proxy for Facebook scraping.
- `DRL_DATABASE_URL`: Leave blank to use local SQLite (`drl_database.db` in repo root).
- `NGROK_AUTHTOKEN`: Your Ngrok authtoken from [dashboard.ngrok.com](https://dashboard.ngrok.com/get-started/your-authtoken).
- `NGROK_DOMAIN`: Optional static domain (default in `config.py` is `stimulus-rectangle-ship.ngrok-free.dev`).

---

## 4. Deploy Server Web App (`nole-drl-server.service`)

Running a **single Uvicorn worker** (`main.py serve` default) ensures `intfloat/multilingual-e5-small` is loaded **once** in RAM rather than duplicated per worker.

Create `/etc/systemd/system/nole-drl-server.service` (replace `<USER>` with your actual Linux username, e.g., `vttaan`):

```bash
sudo tee /etc/systemd/system/nole-drl-server.service > /dev/null <<'EOF'
[Unit]
Description=No-Le-DRL Unified FastAPI + WebSocket Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=vttaan
WorkingDirectory=/home/vttaan/No-Le-DRL
EnvironmentFile=/home/vttaan/No-Le-DRL/.env
Environment="PYTHONUNBUFFERED=1"
Environment="OMP_NUM_THREADS=2"
Environment="MKL_NUM_THREADS=2"
Environment="TOKENIZERS_PARALLELISM=false"
ExecStart=/home/vttaan/No-Le-DRL/.venv/bin/python main.py serve --host 0.0.0.0 --port 8000
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
```

> **Tip**: If scraping is handled externally (e.g., GitHub Actions pushing to `/api/admin/import-crawl`), append `--no-scrape` to `ExecStart` to save RAM on the 4 GB VM.

Enable and start the web app service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now nole-drl-server
sudo systemctl status nole-drl-server --no-pager
```

Verify locally:
```bash
curl -I http://127.0.0.1:8000/
```

---

## 5. Deploy Ngrok Web Tunnel (`nole-drl-ngrok.service`)

### 5.1 Install Ngrok (Ubuntu/Debian)
```bash
curl -sSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc \
  | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null \
  && echo "deb https://ngrok-agent.s3.amazonaws.com buster main" \
  | sudo tee /etc/apt/sources.list.d/ngrok.list \
  && sudo apt-get update \
  && sudo apt-get install -y ngrok
```

Authenticate Ngrok as `<USER>`:
```bash
ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>
```

### 5.2 Create the Ngrok `systemd` Service
If you have a reserved static domain (e.g., `stimulus-rectangle-ship.ngrok-free.dev`):

```bash
sudo tee /etc/systemd/system/nole-drl-ngrok.service > /dev/null <<'EOF'
[Unit]
Description=Ngrok HTTP Tunnel for No-Le-DRL (:8000)
After=network-online.target nole-drl-server.service
Wants=network-online.target

[Service]
Type=simple
User=vttaan
ExecStart=/usr/local/bin/ngrok http --url=stimulus-rectangle-ship.ngrok-free.dev 8000 --log=stdout
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
```

> **Note**: Verify the `ngrok` binary path with `which ngrok` (it is usually `/usr/local/bin/ngrok` or `/usr/bin/ngrok`). If you do **not** use a static `--url=...` domain, change `ExecStart` to `/usr/local/bin/ngrok http 8000 --log=stdout`.

Enable and start the Ngrok tunnel:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now nole-drl-ngrok
sudo systemctl status nole-drl-ngrok --no-pager
```

Check the live tunnel URL (especially useful if using a dynamic Ngrok domain):
```bash
curl -s http://127.0.0.1:4040/api/tunnels | python3 -m json.tool | grep public_url
```

---

## 6. Implement Auto-Update (`update.sh`) with GitHub

The repository includes [`update.sh`](../update.sh), which:
1. Runs `git fetch origin <TARGET_BRANCH>` and compares `HEAD` vs `origin/<TARGET_BRANCH>` **before** stopping the server (so no-op checks cause **zero downtime**).
2. If new commits exist, stops `nole-drl-server` cleanly to release SQLite locks.
3. Backs up `drl_database.db`, `drl_database.db-wal`, and `drl_database.db-shm` (since `drl_database.db` is tracked in Git), runs `git reset --hard origin/<TARGET_BRANCH>`, and restores the VM's live database files.
4. Activates `.venv`, updates packages from `requirements.txt` and `pyproject.toml` (`[ml]`), and starts `nole-drl-server`.

### 6.1 Make `update.sh` Executable
```bash
chmod +x ~/No-Le-DRL/update.sh
```

### 6.2 Allow Passwordless `systemctl` Restart for `<USER>`
So `cron` can run `update.sh` unattended without a `sudo` password prompt:

```bash
echo "vttaan ALL=(ALL) NOPASSWD: /bin/systemctl stop nole-drl-server, /bin/systemctl start nole-drl-server, /bin/systemctl restart nole-drl-server, /bin/systemctl status nole-drl-server*" \
  | sudo tee /etc/sudoers.d/nole-drl-update > /dev/null
sudo chmod 440 /etc/sudoers.d/nole-drl-update
```

Test manually (force an update check):
```bash
FORCE_UPDATE=1 ~/No-Le-DRL/update.sh <BRANCH>
```

### 6.3 Schedule Automatic GitHub Sync via `cron`
Open the user crontab:
```bash
crontab -e
```

Add the following line to check GitHub every **5 minutes** (replace `<USER>` and `<BRANCH>`):
```cron
*/5 * * * * /home/<USER>/No-Le-DRL/update.sh <BRANCH> >> /home/<USER>/No-Le-DRL/update.log 2>&1
```

*(Optionally add a weekly log rotation or truncate `update.log` if needed.)*

---

## 7. Operations & Troubleshooting

| Task | Command |
| :--- | :--- |
| View web app logs | `sudo journalctl -u nole-drl-server -f` |
| View Ngrok tunnel logs | `sudo journalctl -u nole-drl-ngrok -f` |
| View auto-update logs | `tail -n 50 ~/No-Le-DRL/update.log` |
| Restart web app manually | `sudo systemctl restart nole-drl-server` |
| Restart Ngrok manually | `sudo systemctl restart nole-drl-ngrok` |
| Force immediate GitHub sync | `FORCE_UPDATE=1 ~/No-Le-DRL/update.sh <BRANCH>` |
| Check RAM & swap usage | `free -h` |
| Run test suite | `cd ~/No-Le-DRL && .venv/bin/pytest -q` |
