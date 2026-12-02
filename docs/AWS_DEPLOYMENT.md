# AWS EC2 Deployment Guide – SystemPulse

> **Verification Notice:** Local installation, automated tests, and Ubuntu Linux execution have been verified directly on Ubuntu. Live AWS EC2 cloud deployment was **not** executed in this workspace; the steps below are verified Ubuntu commands adapted for a standard AWS EC2 Ubuntu instance.
>
> **Important Scope Reminder:** When deployed on AWS EC2, SystemPulse monitors the **EC2 instance running the Python code** (its CPU, RAM, disk, services, and OS details), **not** the personal laptop of the user opening the dashboard in a browser.

---

## 1. AWS Account Prerequisites

- An active AWS account (Free Tier eligible accounts work for testing with `t2.micro` or `t3.micro`).
- Basic familiarity with SSH and the AWS Management Console.

---

## 2. EC2 Instance Creation

1. Sign in to the **AWS Management Console**.
2. Select your preferred AWS Region (for example, `ap-south-1` Mumbai or `us-east-1` N. Virginia).
3. Search for **EC2** and click **Launch instance**.
4. Enter a name such as `systempulse-monitor`.

---

## 3. Ubuntu AMI Selection

1. Under **Application and OS Images (Amazon Machine Image)**, select **Ubuntu**.
2. Choose **Ubuntu Server 24.04 LTS** (64-bit x86), which is Free Tier eligible.

---

## 4. Instance Type and Storage

- **Instance type**: Select `t2.micro` or `t3.micro` (1–2 vCPU, 1 GB RAM — sufficient for running SystemPulse and SQLite for learning/demo use).
- **Configure storage**: Keep the default `8 GB` `gp3` root EBS volume (or increase to `15–20 GB` if storing months of metrics).

---

## 5. Key Pair Creation

1. Under **Key pair (login)**, click **Create new key pair**.
2. Name it `systempulse-key`, choose **RSA**, and format `.pem` (for Linux/macOS/Windows 10+ OpenSSH).
3. Download `systempulse-key.pem` and store it safely (**never upload `.pem` files to GitHub**).
4. On Linux/macOS, restrict key permissions:
   ```bash
   chmod 400 ~/Downloads/systempulse-key.pem
   ```

---

## 6. Security Group Configuration

Under **Network settings (Firewall / Security Groups)**:

1. **Allow SSH (Port 22)**: Source = **My IP** (never leave SSH open to `0.0.0.0/0` in good practice).
2. **Dashboard Access (Recommended vs Direct Port 8501)**:
   - **Recommended (Most Secure for Beginners)**: Do **not** open port `8501` to the public internet. Keep `.streamlit/config.toml` bound to `127.0.0.1` and connect safely via an SSH tunnel (shown in Step 16).
   - **Alternative (Nginx Reverse Proxy with HTTPS)**: Open ports `80` and `443` and place Nginx + Let's Encrypt TLS in front of `127.0.0.1:8501`.
   - **Testing Only**: If you temporarily open Custom TCP port `8501`, restrict Source to **My IP** only—not `0.0.0.0/0`.

Click **Launch instance**.

---

## 7. SSH Connection

Find your instance's **Public IPv4 address** in the EC2 Console, then connect:

```bash
ssh -i ~/Downloads/systempulse-key.pem ubuntu@<EC2_PUBLIC_IP>
```

---

## 8. Python Installation

Update system packages and install Python 3, `pip`, and `venv`:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-pip python3-venv
python3 --version
```

---

## 9. Git Installation

```bash
sudo apt install -y git
git --version
```

---

## 10. Repository Cloning

Clone your GitHub repository onto the EC2 instance:

```bash
git clone https://github.com/Johnwickx812/systempulse-system-monitor.git
cd systempulse-system-monitor
```

*(If the `systempulse` files live directly at the root of `systempulse-system-monitor`, stay in that directory. If you kept a subfolder, `cd` into it.)*

---

## 11. Virtual Environment Creation

```bash
python3 -m venv .venv
source .venv/bin/activate
```

---

## 12. Dependency Installation

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

Verify that tests pass on the EC2 instance:

```bash
pytest -v
```

---

## 13. Application Configuration

1. Create `.env` from `.env.example` if you want custom defaults:
   ```bash
   cp .env.example .env
   nano .env
   ```
2. Initialize the SQLite database directory (the app initializes `data/systempulse.db` automatically on startup, or you can pre-create it):
   ```bash
   python3 -c "import database; database.init_db(); print('SQLite database ready.')"
   ```
3. *(Optional)* Allow the `ubuntu` user to read system logs via `journalctl` on the **System Logs** page:
   ```bash
   sudo usermod -aG systemd-journal ubuntu
   ```
   *(Log out of SSH and log back in for the new group membership to take effect.)*

---

## 14. Streamlit Startup (Manual Test)

Run Streamlit manually first to verify there are no errors (explicitly binding `--server.address 127.0.0.1` so it stays local until proxied):

```bash
source .venv/bin/activate
streamlit run app.py --server.address 127.0.0.1
```

Press `Ctrl+C` to stop the manual test when ready to configure `systemd`.

---

## 15. Persistent Application Execution Using `systemd`

Using `systemd` keeps SystemPulse running even after you close your SSH terminal and restarts it automatically if the EC2 instance reboots.

Create a systemd service file:

```bash
sudo nano /etc/systemd/system/systempulse.service
```

Paste the following configuration (adjust paths if your clone directory differs):

```ini
[Unit]
Description=SystemPulse Streamlit Health Monitoring Dashboard
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/systempulse-system-monitor
ExecStart=/home/ubuntu/systempulse-system-monitor/.venv/bin/streamlit run app.py --server.port 8501 --server.address 127.0.0.1 --server.headless true
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Enable and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable systempulse
sudo systemctl start systempulse
sudo systemctl status systempulse
```

*(Bonus: You can even add `systempulse` to **Monitored Services** inside the SystemPulse Settings page!)*

---

## 16. Application Access

### Option A: Secure SSH Tunnel (Recommended)

Keep `.streamlit/config.toml` at `address = "127.0.0.1"` and forward port `8501` over encrypted SSH from your local computer:

```bash
ssh -i ~/Downloads/systempulse-key.pem -N -L 8501:127.0.0.1:8501 ubuntu@<EC2_PUBLIC_IP>
```

Then open your browser on your laptop and visit:

```text
http://127.0.0.1:8501
```

### Option B: Reverse Proxy with HTTPS (For Direct Browser URL)

If you want to access SystemPulse directly via a domain name without an SSH tunnel, install **Nginx** + **Certbot (Let's Encrypt)** to terminate HTTPS on port `443` and proxy traffic to `http://127.0.0.1:8501` (with WebSocket upgrade headers enabled for Streamlit).

---

## 17. Basic Security Recommendations

- **Never** expose plain HTTP Streamlit directly to `0.0.0.0/0` on the public internet.
- **Keep `data/systempulse.db` private**: ensure file permissions are `chmod 600 data/systempulse.db`.
- **Use strong passwords** when registering accounts in SystemPulse.
- **Keep Ubuntu updated**: `sudo apt update && sudo apt upgrade -y`.
- **Do not run SystemPulse as `root`**: run as the standard `ubuntu` user so the monitoring process follows least-privilege principles.

---

## 18. Troubleshooting

| Symptom | Cause | Solution |
|---|---|---|
| SSH connection timed out | Security Group port 22 blocked or wrong IP | Update Security Group inbound rule for Port 22 to your current IP |
| `streamlit: command not found` | Virtual environment not activated | Use full path `.venv/bin/streamlit` or run `source .venv/bin/activate` |
| System Logs page shows permission error | `ubuntu` user lacks `systemd-journal` access | Run `sudo usermod -aG systemd-journal ubuntu` and restart the `systempulse` service |
| Browser cannot connect to `127.0.0.1:8501` | SSH tunnel closed or service not running | Check `sudo systemctl status systempulse` and keep the SSH `-L` tunnel terminal open |
| Manufacturer/Model says `Not available` | Normal on cloud VMs / Nitro hypervisors or restricted DMI | Expected behavior; EC2 exposes limited or Amazon-EC2 DMI values |

---

## 19. Stopping or Terminating AWS Resources to Avoid Costs

When you finish testing or demonstrating your project:

- **Stop the EC2 instance** (EC2 Console → Instance State → **Stop instance**): stops compute charges, keeps EBS storage (small monthly EBS charge may apply).
- **Terminate the EC2 instance** (EC2 Console → Instance State → **Terminate instance**): permanently deletes the instance and root EBS volume so you incur no further charges.
- **Delete unused Elastic IPs or snapshots** if you created any.
