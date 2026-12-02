# SystemPulse – Interview Preparation Guide (English + Malayalam)

This guide helps you explain **SystemPulse** clearly in technical interviews for Python, Linux Administration, Junior DevOps, and Cloud Support roles. Difficult concepts include simple **Malayalam** explanations in parentheses or dedicated notes.

---

## 1. Explain your project.

**Answer:**
SystemPulse is a cross-platform system health monitoring dashboard built with Python, Streamlit, `psutil`, SQLite, Pandas, and Plotly. It provides user registration and login, automatically detects hardware and operating system details of the host computer, monitors CPU, RAM, disk partitions, network upload/download speeds, top processes, read-only service status, and system logs, stores historical data in SQLite, raises state-change alerts, and exports CSV reports.

> **Malayalam Note:** സിസ്റ്റംപൾസ് (SystemPulse) എന്നത് Python-ഉം Streamlit-ഉം ഉപയോഗിച്ച് നിർമ്മിച്ച ഒരു സിസ്റ്റം ഹെൽത്ത് മോണിറ്ററിംഗ് ഡാഷ്‌ബോർഡ് ആണ്. ഒരു കമ്പ്യൂട്ടറിന്റെ അല്ലെങ്കിൽ Linux/Windows സെർവറിന്റെ CPU, RAM, Disk, Network, Running Processes, Services എന്നിവ തത്സമയം (real-time) കാണാനും, ചരിത്രപരമായ ഡാറ്റ (historical data) SQLite-ൽ സേവ് ചെയ്യാനും, പ്രശ്നങ്ങൾ ഉണ്ടാകുമ്പോൾ Alerts കാണിക്കാനും ഇത് സഹായിക്കുന്നു.

---

## 2. Why did you develop it?

**Answer:**
Beginners and support engineers often have to run multiple separate terminal commands (`top`, `df -h`, `systemctl`, `journalctl`) to diagnose why a machine is slow or running out of disk space. I built SystemPulse to unify those basic checks into one clean web dashboard, practice modular Python engineering, learn how OS telemetry works under the hood, and build a practical Linux/cloud support portfolio project.

---

## 3. Why did you choose Python?

**Answer:**
Python is cross-platform (runs on Ubuntu, Debian, Kali, and Windows), has strong standard libraries (`sqlite3`, `hashlib`, `hmac`, `subprocess`, `platform`, `socket`, `getpass`), and has `psutil`, which cleanly reads OS metrics without fragile text-parsing of shell command outputs.

---

## 4. Why did you choose Streamlit?

**Answer:**
Streamlit lets you build interactive web dashboards purely in Python without writing a separate HTML/CSS/React frontend or REST API backend. It supports session state (`st.session_state`), interactive Plotly charts, timed auto-refresh (`st.fragment`), and one-click CSV download buttons (`st.download_button`), which keeps the codebase small, readable, and easy to maintain.

---

## 5. What is `psutil`?

**Answer:**
`psutil` (Process and System Utilities) is a cross-platform Python library used to retrieve information on running processes and system utilization (CPU, memory, disks, network, boot time, and Windows services). Instead of running OS-specific shell commands and parsing strings, `psutil` calls native OS kernel APIs directly.

> **Malayalam Note:** `psutil` എന്നത് Linux-ലും Windows-ലും ഒരുപോലെ പ്രവർത്തിക്കുന്ന ഒരു Python library ആണ്. ടെർമിനൽ കമാൻഡുകൾ ഇല്ലാതെ തന്നെ OS kernel-ൽ നിന്ന് നേരിട്ട് CPU, RAM, Disk, Network, Process വിവരങ്ങൾ കൃത്യമായി എടുക്കാൻ ഇത് സഹായിക്കുന്നു.

---

## 6. What is SQLite, and why did you use it?

**Answer:**
SQLite is a lightweight, serverless, file-based SQL database built directly into Python's standard library (`sqlite3`). I used it because it requires zero external database server setup, supports ACID transactions and parameterized queries to prevent SQL injection, and preserves historical metrics, alerts, and user accounts across restarts and reboots.

> **Malayalam Note:** SQLite എന്നത് ഒരു പ്രത്യേക database server install ചെയ്യാതെ തന്നെ ഒരു ഫയലിൽ (`systempulse.db`) ഡാറ്റ സൂക്ഷിക്കാൻ കഴിയുന്ന lightweight database ആണ്. ആപ്പ് restart ചെയ്താലും കമ്പ്യൂട്ടർ reboot ചെയ്താലും പഴയ ഡാറ്റ നഷ്ടപ്പെടാതെ (persistent ആയി) സൂക്ഷിക്കാൻ ഇത് സഹായിക്കുന്നു.

---

## 7. How does CPU monitoring work?

**Answer:**
SystemPulse calls `psutil.cpu_percent(interval=0.2)` to measure overall CPU utilization over a short sampling window, `psutil.cpu_percent(percpu=True)` for individual logical cores, `psutil.cpu_count()` for physical and logical core counts, and `os.getloadavg()` on Linux/Unix for 1-, 5-, and 15-minute load averages. It then compares the percentage against the user's configured Warning (default 80%) and Critical (default 95%) thresholds.

---

## 8. How do you detect high memory (RAM) usage?

**Answer:**
`psutil.virtual_memory()` returns total, available, used, and percentage RAM usage (plus `psutil.swap_memory()` for swap space). SystemPulse checks `vm.percent` against the configured Warning and Critical thresholds. If RAM crosses a threshold, it updates the status badge, lowers the heuristic health score, and records an alert only when the severity state changes (to avoid duplicate alert spam).

---

## 9. What is system uptime?

**Answer:**
System uptime is the total time elapsed since the operating system last booted. SystemPulse retrieves the boot timestamp from `psutil.boot_time()`, subtracts it from the current UTC time, and formats the result into days, hours, and minutes (`Xd Yh Zm`). Long unexpected drops in uptime can indicate a crash or reboot.

> **Malayalam Note:** കമ്പ്യൂട്ടർ അല്ലെങ്കിൽ സെർവർ അവസാനമായി Start/Boot ചെയ്തതിനുശേഷം എത്ര നേരമായി തുടർച്ചയായി പ്രവർത്തിക്കുന്നു എന്നതാണ് **System Uptime**. അപ്രതീക്ഷിതമായി uptime കുറയുകയാണെങ്കിൽ സെർവർ റീബൂട്ട് (reboot) ആയിട്ടുണ്ടെന്ന് മനസ്സിലാക്കാം.

---

## 10. How do you monitor services?

**Answer:**
Service monitoring is strictly **read-only**:
- On **Linux**, SystemPulse validates the service name with a regex allowlist and runs `systemctl show <service> --property=LoadState,ActiveState,SubState,Description --no-pager` via `subprocess.run(..., shell=False)`. If `LoadState=not-found` (including common aliases like `ssh`/`sshd` or `mysql`/`mariadb`), it reports **Not Installed** rather than falsely marking it as **Stopped**.
- On **Windows**, it uses `psutil.win_service_get(name)` and handles `NoSuchProcess` as **Not Installed**.

> **Malayalam Note:** Linux-ൽ `systemctl show` ഉപയോഗിച്ച് service install ചെയ്തിട്ടുണ്ടോ, running ആണോ stopped ആണോ എന്ന് പരിശോധിക്കുന്നു. ഇല്ലാത്ത ഒരു service-നെ "Stopped" എന്ന് തെറ്റായി കാണിക്കാതെ "Not Installed" എന്ന് വ്യക്തമായി കാണിക്കുന്നു. സുരക്ഷയ്ക്കായി service-കളെ restart ചെയ്യാനോ മാറ്റാനോ ഉള്ള കമാൻഡുകൾ ഒന്നും ഉപയോഗിക്കുന്നില്ല (read-only only).

---

## 11. What is the difference between SystemPulse and Prometheus?

**Answer:**
- **SystemPulse** is a single-host, beginner-friendly Python/Streamlit dashboard with built-in SQLite storage and simple threshold alerts—ideal for learning and quick single-machine checks.
- **Prometheus** is an enterprise-grade, distributed time-series monitoring system that scrapes `/metrics` HTTP endpoints from hundreds of servers/containers using exporters (like `node_exporter`), supports PromQL queries, Alertmanager routing, and pairs with Grafana for large-scale observability. SystemPulse does **not** replace Prometheus.

> **Malayalam Note:** Prometheus ഒരു വലിയ production-grade monitoring tool ആണ്—നൂറുകണക്കിന് സെർവറുകളിൽ നിന്ന് ഒരേസമയം metrics ശേഖരിക്കാനും PromQL ഉപയോഗിച്ച് complex alerts ഉണ്ടാക്കാനും ഇത് ഉപയോഗിക്കുന്നു. എന്നാൽ SystemPulse ഒരു സിംഗിൾ കമ്പ്യൂട്ടർ അല്ലെങ്കിൽ ഒരു EC2 instance-നെ എളുപ്പത്തിൽ നിരീക്ഷിക്കാനും പഠിക്കാനും വേണ്ടിയുള്ള ലളിതമായ ടൂൾ ആണ്.

---

## 12. Why is Wazuh different?

**Answer:**
**Wazuh** is an open-source Security Information and Event Management (SIEM) and Extended Detection and Response (XDR) platform. It focuses on cybersecurity—file integrity monitoring, intrusion detection, malware/rootkit scanning, vulnerability detection, and compliance auditing across endpoints. **SystemPulse** focuses on basic system health and resource telemetry (CPU, RAM, disk, network, processes, services), not security threat detection.

> **Malayalam Note:** Wazuh ഒരു **Cybersecurity / SIEM / XDR** ടൂൾ ആണ്—ഹാക്കിംഗ് ശ്രമങ്ങൾ, ഫയൽ മാറ്റങ്ങൾ (FIM), vulnerabilities, security threats എന്നിവ കണ്ടെത്താനാണ് Wazuh ഉപയോഗിക്കുന്നത്. SystemPulse പ്രധാനമായും CPU, RAM, Disk, Services പോലുള്ള basic system health പരിശോധിക്കാനാണ്.

---

## 13. How would you upgrade this project?

**Answer:**
1. **Multi-server monitoring**: Create lightweight remote collector agents (or SSH/REST collectors) that push telemetry from multiple Linux servers into a central PostgreSQL/TimescaleDB database.
2. **External alert notifications**: Send alerts to Email, Slack, or Discord webhooks on state changes.
3. **Production authentication**: Replace Streamlit `session_state` auth with OAuth2/OIDC or reverse-proxy SSO, HTTPS, and rate limiting.
4. **Container/Prometheus integration**: Export `/metrics` for Prometheus scraping and monitor Docker containers.

---

## 14. How would you deploy it on AWS?

**Answer:**
Launch an Ubuntu LTS EC2 instance (`t2.micro`/`t3.micro`), restrict SSH (port 22) to my IP, install Python 3 and dependencies inside a `.venv`, configure a `systemd` service so Streamlit stays running after logout/reboot (`127.0.0.1:8501`), and access it securely either through an SSH local port-forwarding tunnel (`ssh -L 8501:127.0.0.1:8501 ...`) or an Nginx HTTPS reverse proxy. I would also keep in mind that on EC2, SystemPulse monitors the EC2 instance itself, not my laptop.

> **Malayalam Note:** AWS EC2-ൽ ഒരു Ubuntu instance create ചെയ്ത്, Python virtual environment-ൽ ആപ്പ് run ചെയ്യും. ആപ്പ് നിർത്താതെ പ്രവർത്തിക്കാൻ `systemd` service ആയി സെറ്റ് ചെയ്യും. സുരക്ഷയ്ക്കായി direct port open ചെയ്യാതെ SSH tunnel വഴിയോ Nginx HTTPS വഴിയോ ബ്രൗസറിൽ തുറക്കും. EC2-ൽ run ചെയ്യുമ്പോൾ Dashboard കാണിക്കുന്നത് ആ EC2 സെർവറിന്റെ വിവരങ്ങളായിരിക്കും, നമ്മുടെ ലാപ്‌ടോപ്പിന്റേതല്ല.

---

## Quick Technical Key Terms (English + Malayalam)

- **Salted Password Hashing (`PBKDF2-HMAC`)**: Password നേരിട്ട് സേവ് ചെയ്യാതെ, ഓരോ user-നും വെവ്വേറെ random salt ചേർത്ത് irreversible hash ആക്കി സൂക്ഷിക്കുന്ന സുരക്ഷാ രീതി.
- **Parameterized SQL Query**: SQL Injection ആക്രമണം തടയാൻ SQL കമാൻഡിൽ user input നേരിട്ട് ചേർക്കാതെ `?` placeholders ഉപയോഗിക്കുന്ന രീതി.
- **Alert Deduplication**: ഒരേ പ്രശ്നം തുടരുമ്പോൾ ഓരോ തവണയും ആവർത്തിച്ച് alert ഉണ്ടാക്കാതെ, state മാറുമ്പോൾ മാത്രം (ഉദാഹരണത്തിന് NORMAL → WARNING, അല്ലെങ്കിൽ WARNING → NORMAL recovery) പുതിയ alert രേഖപ്പെടുത്തുന്ന രീതി.
- **UTC vs Local Time**: സെർവർ ഏത് timezone-ൽ ആണെങ്കിലും ഡാറ്റാബേസിൽ സമയം ഒരുപോലെ സൂക്ഷിക്കാൻ UTC ഉപയോഗിക്കുകയും, ഉപയോക്താവിന് കാണിക്കുമ്പോൾ local timezone-ലേക്ക് മാറ്റുകയും ചെയ്യുന്നു.
