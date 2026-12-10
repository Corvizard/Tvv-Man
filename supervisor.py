"""
supervisor.py — Native Channel Supervisor
==========================================

Runs each channel's broadcaster as an ordinary child process of the console.
This is what Docker used to do for us:

  Docker                       Here
  ---------------------------  ------------------------------------------
  docker compose up            start()    spawn  python main.py
  restart: unless-stopped      _watch()   restart it if it dies
  docker logs                  logs()     child output goes to a log file
  docker kill --signal=...     command()  one word down the child's stdin
  docker compose down          stop()     "stop" down stdin, then escalate

WHAT A CHANNEL IS:
  A folder with a .env and a shows.yaml. Its database, logs and stream
  segments live in that folder's data/ directory. The program code is NOT
  in the channel folder — every channel runs the same engine (ENGINE_DIR).

WHAT THIS DOES NOT DO:
  Keep channels running after the console exits. The children are told to
  stop on exit, and stop on their own if the console dies (their stdin
  closes). One app, one lifetime.
"""

import os
import shutil
import subprocess
import sys
import threading
import time
import logging
from pathlib import Path

from paths import engine_command
from winjob import Job

logger = logging.getLogger("supervisor")

# A channel that dies this many times inside the window is left stopped and
# marked "crashed", so a broken config doesn't restart forever.
MAX_RESTARTS = 5
RESTART_WINDOW = 300   # seconds
RESTART_DELAY = 3      # seconds between a death and the restart

# Exit code the broadcaster uses for "restarting me won't help" (engine/main.py).
EXIT_GAVE_UP = 3

# Rotate a channel's log once it passes this size. One old copy is kept.
MAX_LOG_BYTES = 5 * 1024 * 1024

# Words main.py understands on stdin.
COMMANDS = ("rescan", "skip", "pause", "resume", "restart-file")

# Keys an older, Docker-era channel .env may still hold; meaningless here.
_DOCKER_ONLY_KEYS = ("UID", "GID", "IMAGE_NAME", "CONTAINER_NAME")


class _Channel:
    """Runtime state for one channel. Nothing here is saved to disk."""

    def __init__(self):
        self.proc = None          # subprocess.Popen while running
        self.log_file = None      # open handle the child writes to
        self.wanted = False       # True = should be running (restart if it dies)
        self.started_at = 0.0
        self.deaths = []          # timestamps of recent unexpected exits
        self.crashed = False
        self.spec = None          # last (dir, env) used, for restarts
        self.job = None           # Windows: the Job holding this channel's processes


class Supervisor:

    def __init__(self, engine_dir: Path):
        self.engine_dir = Path(engine_dir)
        self._channels = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._watch, daemon=True).start()

    # =========================================================================
    # PATHS — where a channel's files live
    # =========================================================================

    @staticmethod
    def hls_dir(channel_dir: Path) -> Path:
        return Path(channel_dir) / "data" / "hls"

    @staticmethod
    def db_path(channel_dir: Path) -> Path:
        # Same place the Docker bind mount put it, so an existing channel
        # keeps its database when it switches to native.
        return Path(channel_dir) / "data" / "broadcaster" / "staging.db"

    @staticmethod
    def log_path(channel_dir: Path) -> Path:
        return Path(channel_dir) / "data" / "logs" / "broadcaster.log"

    # =========================================================================
    # START / STOP
    # =========================================================================

    def start(self, name: str, channel_dir: Path, env_file: dict) -> dict:
        """
        Start a channel. `env_file` is its parsed .env.

        Problems a user can fix (missing folder, missing FFmpeg) are checked
        here and returned as a plain message, rather than left to show up
        as a traceback in the log.
        """
        channel_dir = Path(channel_dir)
        with self._lock:
            ch = self._channels.setdefault(name, _Channel())
            if ch.proc and ch.proc.poll() is None:
                return _fail(f"{name} is already running")

            problem = self._preflight(channel_dir, env_file)
            if problem:
                return _fail(problem)

            ch.spec = (channel_dir, self._build_env(name, channel_dir, env_file))
            ch.wanted, ch.crashed, ch.deaths = True, False, []
            try:
                self._spawn(name, ch)
            except OSError as e:
                # The system itself refused to run the broadcaster. On Windows
                # that is Smart App Control or an antivirus blocking the
                # program; say so, rather than fail with no explanation.
                ch.wanted = False
                self._close_log(ch)
                logger.error(f"Could not start {name}: {e}")
                return _fail(f"The system would not start {name}'s broadcaster: {e.strerror or e}. On Windows this "
                             "usually means Smart App Control or an antivirus is blocking TVV Man.")
            return {"ok": True, "stdout": f"{name} started", "stderr": "", "code": 0}

    def stop(self, name: str) -> dict:
        with self._lock:
            ch = self._channels.get(name)
            if not ch or not ch.proc or ch.proc.poll() is not None:
                if ch:
                    ch.wanted = False
                return {"ok": True, "stdout": f"{name} is not running", "stderr": "", "code": 0}
            ch.wanted = False
            proc = ch.proc

        # Outside the lock: this can take several seconds.
        self._terminate(proc, ch.job)
        with self._lock:
            self._close_log(ch)
        return {"ok": True, "stdout": f"{name} stopped", "stderr": "", "code": 0}

    def stop_all(self):
        for name in list(self._channels):
            self.stop(name)

    # =========================================================================
    # STATUS / CONTROL / LOGS
    # =========================================================================

    def status(self, name: str) -> dict:
        """Same shape the console already used for Docker containers."""
        ch = self._channels.get(name)
        if ch and ch.proc and ch.proc.poll() is None:
            since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ch.started_at))
            return {"status": "running", "since": since, "health": "none"}
        if ch and ch.crashed:
            return {"status": "crashed", "since": "", "health": ""}
        return {"status": "stopped", "since": "", "health": ""}

    def command(self, name: str, command: str) -> dict:
        """Send a control word (skip, pause, ...) to a running channel."""
        if command not in COMMANDS:
            return _fail(f"Unknown command: {command}")
        ch = self._channels.get(name)
        if not ch or not ch.proc or ch.proc.poll() is not None:
            return _fail(f"{name} is not running")
        try:
            ch.proc.stdin.write(f"{command}\n".encode())
            ch.proc.stdin.flush()
        except OSError as e:
            return _fail(f"Could not reach {name}: {e}")
        return {"ok": True, "stdout": f"{command} sent to {name}", "stderr": "", "code": 0}

    def logs(self, channel_dir: Path, lines: int = 150) -> dict:
        """Last N lines of the channel's log file."""
        path = self.log_path(channel_dir)
        if not path.exists():
            return {"ok": True, "stdout": "(no log yet — start the channel)", "stderr": "", "code": 0}
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))   # plenty for a few hundred lines
            tail = f.read().decode("utf-8", errors="replace").splitlines()
        return {"ok": True, "stdout": "\n".join(tail[-lines:]), "stderr": "", "code": 0}

    # =========================================================================
    # INTERNALS
    # =========================================================================

    def _preflight(self, channel_dir: Path, env_file: dict) -> str:
        """Return a human-readable problem, or '' if the channel can start."""
        if not (self.engine_dir / "main.py").exists():
            return f"Engine not found: {self.engine_dir / 'main.py'}"
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            return "FFmpeg is not installed, or not on PATH"
        if not (channel_dir / "shows.yaml").exists():
            return f"shows.yaml is missing from {channel_dir}"
        media = env_file.get("MEDIA_PATH", "")
        if not media:
            return "MEDIA_PATH is not set in this channel's settings"
        if not Path(media).is_dir():
            return (f"Media folder not found: {media} — is the drive connected? "
                    f"Fix MEDIA_PATH in Settings if it has moved.")
        return ""

    def _build_env(self, name: str, channel_dir: Path, env_file: dict) -> dict:
        """
        Environment for the child: this process's environment, plus the
        channel's .env, plus the paths docker-compose.yml used to supply.
        """
        env = dict(os.environ)
        env.update({k: v for k, v in env_file.items() if k not in _DOCKER_ONLY_KEYS})
        env.update({
            "CHANNEL_NAME":     name,
            "MEDIA_ROOT":       env_file["MEDIA_PATH"],
            "DB_PATH":          str(self.db_path(channel_dir)),
            "HLS_OUTPUT_DIR":   str(self.hls_dir(channel_dir)),
            "TVV_SUPERVISED":   "1",
            # Where its output is going, in case it has to reopen the file
            # itself (windowless packaged builds; see tvvman.py --engine).
            "TVV_LOG_PATH":     str(self.log_path(channel_dir)),
            "PYTHONUNBUFFERED": "1",   # log lines appear as they happen
            "PYTHONUTF8":       "1",   # Windows: UTF-8 files and log, as on Linux
        })
        return env

    def _spawn(self, name: str, ch: _Channel):
        """Start the child process. Caller holds the lock."""
        channel_dir, env = ch.spec
        log = self.log_path(channel_dir)
        log.parent.mkdir(parents=True, exist_ok=True)
        Path(env["DB_PATH"]).parent.mkdir(parents=True, exist_ok=True)
        self._close_log(ch)
        if log.exists() and log.stat().st_size > MAX_LOG_BYTES:
            log.replace(log.with_suffix(".log.1"))

        ch.log_file = open(log, "ab")
        ch.proc = subprocess.Popen(
            engine_command(self.engine_dir),
            cwd=str(channel_dir),            # main.py reads ./shows.yaml
            env=env,
            stdin=subprocess.PIPE,           # the command channel
            stdout=ch.log_file,
            stderr=subprocess.STDOUT,
            # Own process group: lets us kill the broadcaster AND its FFmpeg
            # together if it won't stop, and keeps a Ctrl+C in the console's
            # terminal from hitting every channel at once.
            start_new_session=(os.name == "posix"),
            # Windows: no console window flashing up for each channel.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Windows: the equivalent of the process group above. See winjob.py.
        ch.job = Job()
        ch.job.add(ch.proc)
        ch.started_at = time.time()
        logger.info(f"Started {name} (pid {ch.proc.pid})")

    def _terminate(self, proc: subprocess.Popen, job: Job = None):
        """Ask nicely, then insist."""
        try:
            proc.stdin.write(b"stop\n")
            proc.stdin.flush()
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=15)   # main.py gives FFmpeg up to ~8s to quit
            self._kill_group(proc, job)  # belt and braces: nothing it started may outlive it
            return
        except subprocess.TimeoutExpired:
            logger.warning(f"pid {proc.pid} did not stop when asked — killing")
        proc.kill()
        proc.wait()
        self._kill_group(proc, job)

    @staticmethod
    def _kill_group(proc: subprocess.Popen, job: Job = None):
        """
        Kill whatever a dead broadcaster left behind — in practice its
        FFmpeg, which keeps encoding into the stream if the broadcaster is
        killed outright. The child was started in its own process group, so
        the group ID is its PID and outlives it while FFmpeg is alive.
        On Windows the same job is done by the channel's Job (winjob.py).
        """
        if os.name != "posix":
            if job:
                job.terminate()
                job.close()
            return
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    @staticmethod
    def _close_log(ch: _Channel):
        if ch.log_file:
            ch.log_file.close()
            ch.log_file = None

    def _watch(self):
        """Background thread: restart channels that died but should be running."""
        while True:
            time.sleep(2)
            with self._lock:
                for name, ch in self._channels.items():
                    if not ch.wanted or not ch.proc or ch.proc.poll() is None:
                        continue
                    now = time.time()
                    if now - ch.started_at < RESTART_DELAY:
                        continue
                    code = ch.proc.returncode
                    self._kill_group(ch.proc, ch.job)
                    if code == EXIT_GAVE_UP:
                        # The broadcaster stopped itself because nothing
                        # would play. Starting it again would only repeat that.
                        ch.wanted, ch.crashed = False, True
                        self._note(ch, "stopped itself: several items in a row failed to play — "
                                       "see the FFmpeg errors above, fix the cause, then press Start")
                        logger.error(f"{name} gave up — left stopped")
                        continue
                    ch.deaths = [t for t in ch.deaths if now - t < RESTART_WINDOW] + [now]
                    if len(ch.deaths) > MAX_RESTARTS:
                        ch.wanted, ch.crashed = False, True
                        self._note(ch, f"exited with code {code}; gave up after "
                                       f"{MAX_RESTARTS} restarts — check the lines above")
                        logger.error(f"{name} keeps crashing — left stopped")
                        continue
                    self._note(ch, f"exited with code {code}; restarting "
                                   f"({len(ch.deaths)}/{MAX_RESTARTS})")
                    logger.warning(f"{name} exited with code {code} — restarting")
                    try:
                        self._spawn(name, ch)
                    except OSError as e:
                        # Refused by the system (see start). It must not end
                        # this thread, or no channel would ever be restarted
                        # again; the next pass tries once more, and after
                        # MAX_RESTARTS the channel is marked as crashed.
                        logger.error(f"Could not restart {name}: {e}")
                        self._note(ch, f"the system would not start the broadcaster: {e}")

    def _note(self, ch: _Channel, message: str):
        """Write a supervisor line into the channel's own log."""
        if ch.log_file:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            ch.log_file.write(f"{stamp}  supervisor            WARNING   {message}\n".encode())
            ch.log_file.flush()


def _fail(message: str) -> dict:
    return {"ok": False, "stdout": "", "stderr": message, "code": 1}
