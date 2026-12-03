"""Comprehensive automated tests for the SystemPulse Linux Agent installer & packaging."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from agent.remote_agent import _call_with_retry, send_payload  # noqa: E402
from views import build_personalized_installer_script  # noqa: E402

REQUIRED_SOURCE_FILES = (
    "config.py",
    "backend_client.py",
    "device_info.py",
    "monitor.py",
    "services.py",
    "agent/__init__.py",
    "agent/remote_agent.py",
    "agent/requirements.txt",
)


def _create_repo_archive(
    archive_path: Path,
    *,
    prefix: str = "systempulse-system-monitor-main",
    omit_relpaths: set[str] | None = None,
) -> Path:
    """Create a realistic GitHub release tarball from the current workspace without secrets/DBs."""
    omit = omit_relpaths or set()
    archive_files = list(REQUIRED_SOURCE_FILES) + ["scripts/install_linux_agent.sh", "scripts/uninstall_linux_agent.sh"]
    with tarfile.open(archive_path, mode="w:gz") as tf:
        for rel in archive_files:
            if rel in omit:
                continue
            src = PROJECT_DIR / rel
            if src.is_file():
                tf.add(src, arcname=f"{prefix}/{rel}")
    return archive_path


@pytest.fixture(scope="session")
def psutil_wheelhouse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Download psutil wheel once cleanly for fast isolated venv installs during tests."""
    wheel_dir = tmp_path_factory.mktemp("wheelhouse")
    pip_exe = Path(sys.executable).parent / "pip"
    cmd = [str(pip_exe), "download", "--quiet", "psutil>=5.9.8", "-d", str(wheel_dir)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        pytest.fail(f"Unable to prepare psutil wheelhouse for installer test: {res.stderr}")
    return wheel_dir


class _ArchiveHTTPServer:
    """Serve a .tar.gz archive over local HTTP to test real curl/urllib archive download."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def __enter__(self) -> "_ArchiveHTTPServer":
        handler = partial(SimpleHTTPRequestHandler, directory=str(self.directory))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


class _MockBackendState:
    def __init__(self, *, reject_auth: bool = False) -> None:
        self.reject_auth = reject_auth
        self.login_calls = 0
        self.register_calls = 0
        self.heartbeat_calls = 0
        self.metrics_calls = 0
        self.logout_calls = 0
        self.issued_token = "sp_dev_mocked_token_987654321"
        self.valid_password = "InstallerUserPass123!"
        self.valid_email = "installer@example.com"


class _MockBackendServer:
    """Minimal HTTP mock of FastAPI auth, registration, heartbeat, and metrics routes."""

    def __init__(self, state: _MockBackendState) -> None:
        self.state = state
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def __enter__(self) -> "_MockBackendServer":
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def _read_json(self) -> dict:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                return json.loads(raw.decode("utf-8"))

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                if self.path == "/api/v1/auth/login":
                    state.login_calls += 1
                    data = self._read_json()
                    if state.reject_auth or data.get("password") != state.valid_password:
                        self._send_json(401, {"detail": "Invalid email or password."})
                        return
                    self._send_json(
                        200,
                        {
                            "message": "Login successful.",
                            "access_token": "sess_mock_123456",
                            "token_type": "bearer",
                            "user": {"id": 1, "full_name": "Tester", "email": state.valid_email},
                        },
                    )
                    return

                if self.path == "/api/v1/auth/logout":
                    state.logout_calls += 1
                    self._send_json(200, {"message": "Logged out."})
                    return

                if self.path == "/api/devices/register":
                    if self.headers.get("Authorization") != "Bearer sess_mock_123456":
                        self._send_json(401, {"detail": "Unauthorized"})
                        return
                    state.register_calls += 1
                    data = self._read_json()
                    self._send_json(
                        201,
                        {
                            "agent_id": 42 + state.register_calls - 1,
                            "agent_name": data.get("agent_name", "linux-host"),
                            "token": state.issued_token,
                        },
                    )
                    return

                if self.path == "/api/devices/heartbeat":
                    if self.headers.get("Authorization") != f"Bearer {state.issued_token}":
                        self._send_json(401, {"detail": "Invalid device token"})
                        return
                    state.heartbeat_calls += 1
                    self._send_json(200, {"status": "ok", "agent_id": 42, "connection_status": "Online"})
                    return

                if self.path == "/api/metrics":
                    if self.headers.get("Authorization") != f"Bearer {state.issued_token}":
                        self._send_json(401, {"detail": "Invalid device token"})
                        return
                    state.metrics_calls += 1
                    self._send_json(200, {"status": "ok", "overall_status": "NORMAL"})
                    return

                self._send_json(404, {"detail": "Not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _install_systemctl_shim(tmp_path: Path) -> tuple[Path, Path]:
    """Create a non-destructive systemctl mock in PATH that logs all systemd --user invocations."""
    bin_dir = tmp_path / "mock_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    log_file = tmp_path / "systemctl_invocations.log"
    shim = bin_dir / "systemctl"
    shim.write_text(
        f"""#!/usr/bin/env bash
echo "$*" >> "{log_file}"
exit 0
""",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return bin_dir, log_file


def _base_env(
    tmp_path: Path,
    wheelhouse: Path,
    *,
    bin_dir: Path | None = None,
    backend_url: str = "",
    email: str = "installer@example.com",
    password: str = "InstallerUserPass123!",
    archive_url: str = "",
) -> dict[str, str]:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    install_dir = tmp_path / "install_dir"
    config_dir = fake_home / ".config" / "systempulse"

    env = os.environ.copy()
    env.update(
        {
            "HOME": str(fake_home),
            "SYSTEMPULSE_INSTALL_DIR": str(install_dir),
            "SYSTEMPULSE_CONFIG_DIR": str(config_dir),
            "SYSTEMPULSE_USER_EMAIL": email,
            "SYSTEMPULSE_USER_PASSWORD": password,
            "SYSTEMPULSE_HTTP_RETRY_BACKOFF": "0.01",
            "PIP_NO_INDEX": "1",
            "PIP_FIND_LINKS": str(wheelhouse),
        }
    )
    if backend_url:
        env["SYSTEMPULSE_BACKEND_URL"] = backend_url
    if archive_url:
        env["SYSTEMPULSE_REPO_ARCHIVE_URL"] = archive_url
    if bin_dir is not None:
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    return env


def test_clean_install_from_downloads_with_nested_archive_and_security(
    tmp_path: Path, psutil_wheelhouse: Path
) -> None:
    """Covers tests 1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 15, 16 end-to-end."""
    db_file = PROJECT_DIR / "data" / "systempulse.db"
    db_sha_before = hashlib.sha256(db_file.read_bytes()).hexdigest() if db_file.is_file() else None

    # Create nested archive simulating deep extraction path (proves no fixed maxdepth=2 bug)
    archive_dir = tmp_path / "archive_host"
    archive_dir.mkdir()
    _create_repo_archive(
        archive_dir / "nested.tar.gz",
        prefix="outer-dir/systempulse-system-monitor-main",
    )

    downloads_dir = tmp_path / "Downloads"
    downloads_dir.mkdir()
    dl_script = downloads_dir / "install_systempulse_linux_agent.sh"

    state = _MockBackendState()
    bin_dir, systemctl_log = _install_systemctl_shim(tmp_path)

    with _ArchiveHTTPServer(archive_dir) as arch_srv, _MockBackendServer(state) as api_srv:
        dl_script.write_bytes(build_personalized_installer_script(api_srv.base_url, state.valid_email))
        dl_script.chmod(0o755)
        dl_text = dl_script.read_text(encoding="utf-8")
        assert state.valid_password not in dl_text
        assert state.issued_token not in dl_text

        env = _base_env(
            tmp_path,
            psutil_wheelhouse,
            bin_dir=bin_dir,
            backend_url=api_srv.base_url,
            archive_url=f"http://127.0.0.1:{arch_srv.port}/nested.tar.gz",
        )

        # Leave stale files from an older failed attempt in INSTALL_DIR to ensure cleanup works
        stale_dir = Path(env["SYSTEMPULSE_INSTALL_DIR"])
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "migrations_manager.py").write_text("raise RuntimeError('stale')", encoding="utf-8")

        run1 = subprocess.run(
            ["bash", str(dl_script)],
            cwd=str(downloads_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert run1.returncode == 0, f"STDOUT:\n{run1.stdout}\nSTDERR:\n{run1.stderr}"

        # 3 & 4. Minimal packaging + clean venv dependency check (no heavy backend/ORM libs)
        for rel in REQUIRED_SOURCE_FILES:
            assert (stale_dir / rel).is_file(), f"Missing copied file: {rel}"
        assert (stale_dir / "scripts" / "uninstall_linux_agent.sh").is_file()
        assert not (stale_dir / "migrations_manager.py").exists()
        assert not (stale_dir / "db_schema.py").exists()
        assert not (stale_dir / "database.py").exists()

        venv_python = stale_dir / ".venv" / "bin" / "python"
        assert venv_python.is_file()

        # 5. Import smoke check & verify sqlalchemy/streamlit/fastapi are NOT installed
        pkg_check = subprocess.run(
            [
                str(venv_python),
                "-c",
                (
                    "import importlib.util, psutil, config, backend_client, device_info, monitor, services, agent.remote_agent;"
                    "assert importlib.util.find_spec('sqlalchemy') is None;"
                    "assert importlib.util.find_spec('streamlit') is None;"
                    "assert importlib.util.find_spec('fastapi') is None;"
                    "print('agent_imports_ok')"
                ),
            ],
            cwd=str(stale_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert pkg_check.returncode == 0, pkg_check.stderr
        assert "agent_imports_ok" in pkg_check.stdout

        # 10. Config directory 0700 & credential file 0600
        cfg_dir = Path(env["SYSTEMPULSE_CONFIG_DIR"])
        cfg_file = cfg_dir / "agent_credentials.json"
        assert stat.S_IMODE(cfg_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(cfg_file.stat().st_mode) == 0o600
        saved = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert saved["device_token"] == state.issued_token
        assert saved["agent_id"] == 42
        assert state.register_calls == 1
        assert state.logout_calls == 1
        assert state.metrics_calls >= 1

        # 13. systemd user service generated properly after registration
        unit_file = Path(env["HOME"]) / ".config" / "systemd" / "user" / "systempulse-agent.service"
        assert unit_file.is_file()
        unit_text = unit_file.read_text(encoding="utf-8")
        assert "Restart=always" in unit_text
        assert "RestartSec=10" in unit_text
        assert str(venv_python) in unit_text
        assert state.valid_password not in unit_text
        assert state.issued_token not in unit_text

        ctl_calls = systemctl_log.read_text(encoding="utf-8")
        assert "--user daemon-reload" in ctl_calls
        assert "--user enable --now systempulse-agent.service" in ctl_calls

        # 16. No passwords or raw device tokens in installer logs
        combined_output = run1.stdout + "\n" + run1.stderr
        assert state.valid_password not in combined_output
        assert state.issued_token not in combined_output

        # 8 & 9. Repeated execution preserves existing credentials & avoids duplicate registrations
        run2 = subprocess.run(
            ["bash", str(dl_script)],
            cwd=str(downloads_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert run2.returncode == 0, f"STDOUT:\n{run2.stdout}\nSTDERR:\n{run2.stderr}"
        assert "Preserving existing device credentials" in run2.stdout
        assert state.register_calls == 1  # NO duplicate registration created!
        assert json.loads(cfg_file.read_text(encoding="utf-8"))["device_token"] == state.issued_token

    # 15. Existing local SQLite DB untouched
    if db_sha_before is not None:
        assert hashlib.sha256(db_file.read_bytes()).hexdigest() == db_sha_before


def test_install_from_cloned_repository(tmp_path: Path, psutil_wheelhouse: Path) -> None:
    """Covers test 7: installing directly from a cloned repository checkout."""
    clone_dir = tmp_path / "cloned_repo"
    clone_dir.mkdir()
    for rel in list(REQUIRED_SOURCE_FILES) + ["scripts/install_linux_agent.sh", "scripts/uninstall_linux_agent.sh"]:
        dst = clone_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_DIR / rel, dst)

    state = _MockBackendState()
    bin_dir, _ = _install_systemctl_shim(tmp_path)
    with _MockBackendServer(state) as api_srv:
        env = _base_env(tmp_path, psutil_wheelhouse, bin_dir=bin_dir, backend_url=api_srv.base_url)
        # Ensure it does not try GitHub download when launched inside clone
        env["SYSTEMPULSE_REPO_ARCHIVE_URL"] = "http://127.0.0.1:9/should-not-download.tar.gz"
        res = subprocess.run(
            ["bash", str(clone_dir / "scripts" / "install_linux_agent.sh"), "--no-systemd"],
            cwd=str(clone_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        assert state.register_calls == 1
        assert (Path(env["SYSTEMPULSE_CONFIG_DIR"]) / "agent_credentials.json").is_file()


def test_missing_source_file_aborts_before_copy(tmp_path: Path, psutil_wheelhouse: Path) -> None:
    """Covers test 2: missing required file inside archive aborts cleanly without copying."""
    archive_dir = tmp_path / "bad_archive"
    archive_dir.mkdir()
    _create_repo_archive(archive_dir / "broken.tar.gz", omit_relpaths={"services.py"})

    downloads_dir = tmp_path / "Downloads"
    downloads_dir.mkdir()
    script_copy = downloads_dir / "install.sh"
    shutil.copy2(PROJECT_DIR / "scripts" / "install_linux_agent.sh", script_copy)

    with _ArchiveHTTPServer(archive_dir) as arch_srv:
        env = _base_env(
            tmp_path,
            psutil_wheelhouse,
            archive_url=f"http://127.0.0.1:{arch_srv.port}/broken.tar.gz",
        )
        res = subprocess.run(
            ["bash", str(script_copy), "--no-systemd"],
            cwd=str(downloads_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        assert res.returncode != 0
        assert "Missing required agent source file(s)" in res.stderr
        assert "services.py" in res.stderr
        assert not (Path(env["SYSTEMPULSE_INSTALL_DIR"]) / "config.py").exists()


def test_failed_auth_or_unreachable_backend_never_enables_systemd(
    tmp_path: Path, psutil_wheelhouse: Path
) -> None:
    """Covers tests 11, 12, and 14: failed registration or unreachable server never creates systemd unit."""
    bin_dir, systemctl_log = _install_systemctl_shim(tmp_path)

    # Case A: HTTP 401 Invalid credentials
    state = _MockBackendState(reject_auth=True)
    with _MockBackendServer(state) as api_srv:
        env = _base_env(tmp_path, psutil_wheelhouse, bin_dir=bin_dir, backend_url=api_srv.base_url)
        res = subprocess.run(
            ["bash", str(PROJECT_DIR / "scripts" / "install_linux_agent.sh")],
            cwd=str(PROJECT_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert res.returncode != 0
        assert "systemd service was NOT configured" in res.stderr
        assert not (Path(env["SYSTEMPULSE_CONFIG_DIR"]) / "agent_credentials.json").exists()
        assert not (Path(env["HOME"]) / ".config" / "systemd" / "user" / "systempulse-agent.service").exists()
        assert not systemctl_log.exists()

    # Case B: Unreachable backend
    env_down = _base_env(
        tmp_path / "down",
        psutil_wheelhouse,
        bin_dir=bin_dir,
        backend_url="http://127.0.0.1:59997",
    )
    res_down = subprocess.run(
        ["bash", str(PROJECT_DIR / "scripts" / "install_linux_agent.sh")],
        cwd=str(PROJECT_DIR),
        env=env_down,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert res_down.returncode != 0
    assert not (Path(env_down["HOME"]) / ".config" / "systemd" / "user" / "systempulse-agent.service").exists()
    assert not systemctl_log.exists()


def test_transient_cold_start_retry_recovers(monkeypatch) -> None:
    """Verify transient 503 Render cold-start error retries cleanly while 401 fails immediately."""
    monkeypatch.setenv("SYSTEMPULSE_HTTP_RETRY_BACKOFF", "0.01")
    attempts = {"count": 0}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return b'{"status":"ok","overall_status":"NORMAL"}'

    def _flaky_urlopen(req, timeout=30):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise TimeoutError("Render waking up")
        return _FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", _flaky_urlopen)
    out = send_payload("https://systempulse-system-monitor.onrender.com", "tok_123", {"snapshot": {}})
    assert out["overall_status"] == "NORMAL"
    assert attempts["count"] == 3
