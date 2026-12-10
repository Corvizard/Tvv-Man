"""
tunnel.py — Cloudflare Tunnel, run by the app (optional)
=========================================================

A Cloudflare Tunnel lets people on the internet reach the viewer pages
without opening any ports on your router: a small program, cloudflared,
connects OUT from this machine to Cloudflare, and Cloudflare sends viewers
back down that connection.

This module runs cloudflared as a child of TVV Man, the same way the
supervisor runs channels: start it, stop it, restart it if it dies, keep
its output in a log file. Nothing here is needed unless you want a tunnel.

WHAT YOU SET UP ONCE, AT CLOUDFLARE (Zero Trust → Networks → Tunnels):
  1. Create a tunnel and copy its token into TVV Man (Tunnel → Set up).
  2. Give the tunnel a public hostname whose service is
         http://localhost:<viewer port>
     The viewer port — never the console port.

WHERE THINGS LIVE:
  The token   in the .env file next to this module, as
              CLOUDFLARE_TUNNEL_TOKEN (where the Docker setup kept it).
              It is a secret: anyone holding it can run your tunnel.
  The log     tunnel.log next to this module.
  cloudflared found on PATH, or a file named cloudflared(.exe) placed
              next to this module.
"""

import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

logger = logging.getLogger("tunnel")

from paths import DATA_DIR as ROOT      # token, log and a local cloudflared live with your data
from winjob import Job
LOG_PATH = ROOT / "tunnel.log"
ENV_PATH = ROOT / ".env"
TOKEN_KEY = "CLOUDFLARE_TUNNEL_TOKEN"

MAX_RESTARTS   = 5      # ...within RESTART_WINDOW, then give up
RESTART_WINDOW = 300
MAX_LOG_BYTES  = 2 * 1024 * 1024

# cloudflared prints this once per connection it establishes (it opens four).
CONNECTED_MARK = b"Registered tunnel connection"


def find_binary() -> str:
    """Path to cloudflared, or '' if it isn't installed."""
    for name in ("cloudflared", "cloudflared.exe"):
        local = ROOT / name
        if local.is_file():
            return str(local)
    return shutil.which("cloudflared") or ""


def read_token() -> str:
    try:
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            key, _, value = line.strip().partition("=")
            if key.strip() == TOKEN_KEY:
                return value.strip()
    except OSError:
        pass
    return ""


class Tunnel:

    def __init__(self):
        self.proc = None
        self.log_file = None
        self.wanted = False          # should be running (restart if it dies)
        self.failed = ""             # why it gave up, if it did
        self.deaths = []
        self.log_start = 0           # where this run's output begins in the log
        self._lock = threading.Lock()
        threading.Thread(target=self._watch, daemon=True).start()

    # =========================================================================
    # START / STOP
    # =========================================================================

    def start(self) -> dict:
        with self._lock:
            if self.proc and self.proc.poll() is None:
                return _result(True, "The tunnel is already running")
            binary, token = find_binary(), read_token()
            if not binary:
                return _result(False, "cloudflared is not installed — see Tunnel → Set up")
            if not token:
                return _result(False, "No tunnel token yet — paste it in Tunnel → Set up")
            self.wanted, self.failed, self.deaths = True, "", []
            self._spawn(binary, token)
            return _result(True, "Tunnel starting")

    def stop(self) -> dict:
        with self._lock:
            self.wanted = False
            proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()                 # cloudflared closes its connections cleanly
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        with self._lock:
            self._close_log()
        return _result(True, "Tunnel stopped")

    # =========================================================================
    # STATUS
    # =========================================================================

    def status(self) -> dict:
        """
        status is one of:
          not_installed  cloudflared can't be found
          no_token       no token has been saved
          stopped        ready, not running
          starting       running, no connection to Cloudflare yet
          connected      running and connected
          failed         it kept dying; `detail` says what the log shows
        """
        installed, token = bool(find_binary()), read_token()
        running = bool(self.proc and self.proc.poll() is None)
        if running:
            state = "connected" if self._connections() else "starting"
        elif self.failed:
            state = "failed"
        elif not installed:
            state = "not_installed"
        elif not token:
            state = "no_token"
        else:
            state = "stopped"
        return {
            "status": state,
            "detail": self.failed,
            "installed": installed,
            "token_set": bool(token),
            # Enough to recognise which token is saved, without revealing it.
            "token_hint": f"…{token[-6:]}" if len(token) > 12 else "",
            "connections": self._connections() if running else 0,
        }

    def log_tail(self, lines: int = 60) -> str:
        try:
            with open(LOG_PATH, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 64 * 1024))
                return "\n".join(f.read().decode("utf-8", errors="replace").splitlines()[-lines:])
        except OSError:
            return ""

    # =========================================================================
    # INTERNALS
    # =========================================================================

    def _spawn(self, binary: str, token: str):
        self._close_log()
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > MAX_LOG_BYTES:
            LOG_PATH.replace(LOG_PATH.with_suffix(".log.1"))
        self.log_file = open(LOG_PATH, "ab")
        self.log_start = self.log_file.tell()

        # The token goes in the environment, not on the command line: command
        # lines are visible to every user of the machine (ps, Task Manager).
        env = dict(os.environ, TUNNEL_TOKEN=token)
        self.proc = subprocess.Popen(
            [binary, "tunnel", "--no-autoupdate", "run"],
            env=env, stdin=subprocess.DEVNULL,
            stdout=self.log_file, stderr=subprocess.STDOUT,
            start_new_session=(os.name == "posix"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),   # Windows: no console window
        )
        # Windows: if TVV Man is killed outright, cloudflared goes with it
        # rather than staying connected to nothing. See winjob.py.
        self.job = Job()
        self.job.add(self.proc)
        self.started_at = time.time()
        logger.info(f"Tunnel started (pid {self.proc.pid})")

    def _connections(self) -> int:
        """How many connections to Cloudflare this run has registered."""
        try:
            with open(LOG_PATH, "rb") as f:
                f.seek(self.log_start)
                return f.read().count(CONNECTED_MARK)
        except OSError:
            return 0

    def _close_log(self):
        if self.log_file:
            self.log_file.close()
            self.log_file = None

    def _last_error(self) -> str:
        """The most recent error line cloudflared printed, for the status."""
        for line in reversed(self.log_tail(40).splitlines()):
            if " ERR " in line or "error" in line.lower():
                return line.split(" ERR ", 1)[-1].strip()[:200]
        return "cloudflared exited — see the tunnel log"

    def _watch(self):
        """Restart cloudflared if it dies while it should be running."""
        while True:
            time.sleep(3)
            with self._lock:
                if not self.wanted or not self.proc or self.proc.poll() is None:
                    continue
                now = time.time()
                self.deaths = [t for t in self.deaths if now - t < RESTART_WINDOW] + [now]
                if len(self.deaths) > MAX_RESTARTS:
                    self.wanted = False
                    self.failed = self._last_error()
                    logger.error(f"Tunnel keeps stopping — giving up: {self.failed}")
                    continue
                logger.warning(f"Tunnel exited with code {self.proc.returncode} — restarting")
                binary, token = find_binary(), read_token()
                if binary and token:
                    self._spawn(binary, token)
                else:
                    self.wanted = False


def _result(ok: bool, message: str) -> dict:
    return {"ok": ok, "stdout": message if ok else "", "stderr": "" if ok else message, "code": 0 if ok else 1}
