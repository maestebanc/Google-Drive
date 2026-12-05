"""Motor de control de rclone mount, API RC local y reconexión OAuth en 1 clic."""

from __future__ import annotations

import base64
import collections
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import (
    DATA_DIR,
    Settings,
    inspect_token_metadata,
    read_rclone_remote,
    update_rclone_remote_keys,
)

STATE_STOPPED = "STOPPED"
STATE_STARTING = "STARTING"
STATE_MOUNTED = "MOUNTED"
STATE_SYNCING = "SYNCING"
STATE_PAUSED = "PAUSED"
STATE_AUTH_REQUIRED = "AUTH_REQUIRED"
STATE_AUTH_IN_PROGRESS = "AUTH_IN_PROGRESS"
STATE_ERROR = "ERROR"

OAUTH_ERROR_PATTERNS = (
    "invalid_grant",
    "couldn't fetch token",
    "maybe token expired",
    "token expired and there's no refresh token",
    "oauth2:",
    "unauthorized_client",
)

AUTH_URL_RE = re.compile(r"(http://127\.0\.0\.1:\d+/auth\?[^\s]+)")
PASTE_BLOCK_RE = re.compile(r"--->\s*(.+?)\s*<---End paste", re.DOTALL)


def extract_token_from_authorize_output(output: str) -> str | None:
    """Extrae el JSON del token OAuth tanto si rclone lo imprime en crudo como en base64 URL-safe."""
    m = PASTE_BLOCK_RE.search(output)
    if not m:
        return None
    raw_block = m.group(1).strip()
    if not raw_block:
        return None

    def _unwrap(obj: Any) -> str | None:
        if not isinstance(obj, dict):
            return None
        if "access_token" in obj:
            return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        if "token" in obj:
            inner = obj["token"]
            if isinstance(inner, dict) and "access_token" in inner:
                return json.dumps(inner, ensure_ascii=False, separators=(",", ":"))
            if isinstance(inner, str):
                parsed_inner = json.loads(inner)
                if isinstance(parsed_inner, dict) and "access_token" in parsed_inner:
                    return inner.strip()
        return None

    # Caso 1: JSON directo {...}
    if raw_block.startswith("{"):
        try:
            return _unwrap(json.loads(raw_block))
        except Exception:
            return None

    # Caso 2: Blob base64 URL-safe sin padding (formato por defecto de `rclone authorize <backend> <blob>`)
    compact = "".join(raw_block.split())
    padded = compact + ("=" * (-len(compact) % 4))
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            decoded_str = decoder(padded).decode("utf-8")
            res = _unwrap(json.loads(decoded_str))
            if res:
                return res
        except Exception:
            continue
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _is_mountpoint_in_proc(mount_dir: str) -> bool:
    target = os.path.realpath(mount_dir)
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    mp = parts[1].encode("utf-8").decode("unicode_escape")
                    if os.path.realpath(mp) == target:
                        return True
    except OSError:
        pass
    return False


class RcloneEngine:
    """Gestiona el ciclo de vida de `rclone mount`, consultas RC y flujo OAuth."""

    def __init__(
        self,
        settings: Settings,
        on_change: Callable[[], None] | None = None,
        on_auth_alert: Callable[[str], None] | None = None,
        on_oauth_success: Callable[[], None] | None = None,
    ):
        self.settings = settings
        self.on_change = on_change
        self.on_auth_alert = on_auth_alert
        self.on_oauth_success = on_oauth_success

        self._lock = threading.RLock()
        self.state: str = STATE_STOPPED
        self.error_message: str = ""
        self.auth_url: str = ""

        self._proc: subprocess.Popen[str] | None = None
        self._oauth_proc: subprocess.Popen[str] | None = None
        self._rc_port: int = 0
        self._rc_user: str = "gdrive"
        self._rc_pass: str = ""
        self._intentional_stop: bool = False
        self._oauth_alert_sent: bool = False
        self._retry_timer: threading.Timer | None = None
        self._retry_count: int = 0

        self.logs: collections.deque[str] = collections.deque(maxlen=250)

        # Métricas actualizadas por el hilo de sondeo
        self.stats: dict[str, Any] = {}
        self.transferred: list[dict[str, Any]] = []
        self.vfs_stats: dict[str, Any] = {}
        self.vfs_queue: list[dict[str, Any]] = []
        self.quota: dict[str, Any] = {}
        self._last_quota_ts: float = 0.0

        self._stop_poller = threading.Event()
        self._poller_thread = threading.Thread(target=self._poll_loop, name="rclone-poller", daemon=True)
        self._poller_thread.start()

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{ts}] {msg}")

    def _notify_change(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    def _set_state(self, new_state: str, error_msg: str = "") -> None:
        changed = False
        with self._lock:
            if self.state != new_state or self.error_message != error_msg:
                self.state = new_state
                self.error_message = error_msg
                changed = True
        if changed:
            self._notify_change()

    # ------------------------------------------------------------------
    # Ciclo de vida del montaje FUSE
    # ------------------------------------------------------------------

    def start_mount(self) -> None:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            if self.state == STATE_AUTH_IN_PROGRESS:
                return
            if self._retry_timer:
                self._retry_timer.cancel()
                self._retry_timer = None
            self._intentional_stop = False

        mount_path = Path(self.settings.mount_dir)
        # Limpiar posible montaje huérfano antes de crear directorio o montar
        if _is_mountpoint_in_proc(str(mount_path)):
            subprocess.run(["fusermount3", "-uz", str(mount_path)], check=False, capture_output=True)
            time.sleep(0.2)
        mount_path.mkdir(parents=True, exist_ok=True)
        Path(self.settings.cache_dir).mkdir(parents=True, exist_ok=True)

        remote_cfg = read_rclone_remote(self.settings.rclone_config, self.settings.remote_name)
        if not remote_cfg:
            self._log(f"No se encontró el remoto [{self.settings.remote_name}] en {self.settings.rclone_config}")
            self._set_state(
                STATE_AUTH_REQUIRED,
                f"No existe el remoto '{self.settings.remote_name}:' en rclone.conf.",
            )
            return

        self._rc_port = _pick_free_port()
        self._rc_pass = secrets.token_urlsafe(18)

        cmd = [
            self.settings.rclone_bin,
            "mount",
            f"{self.settings.remote_name}:",
            str(mount_path),
            "--config",
            self.settings.rclone_config,
            "--vfs-cache-mode",
            "full",
            "--vfs-cache-max-size",
            self.settings.vfs_cache_max_size or "50G",
            "--vfs-cache-max-age",
            self.settings.vfs_cache_max_age or "720h",
            "--vfs-cache-poll-interval",
            "15s",
            "--vfs-read-chunk-size",
            "32M",
            "--vfs-read-chunk-size-limit",
            "1G",
            "--vfs-read-ahead",
            "256M",
            "--vfs-fast-fingerprint",
            "--vfs-refresh",
            "--buffer-size",
            "64M",
            "--dir-cache-time",
            "1000h",
            "--poll-interval",
            self.settings.poll_interval or "15s",
            "--attr-timeout",
            "1s",
            "--transfers",
            "8",
            "--checkers",
            "16",
            "--drive-chunk-size",
            "128M",
            "--drive-pacer-min-sleep",
            "10ms",
            "--drive-pacer-burst",
            "200",
            "--cache-dir",
            self.settings.cache_dir,
            "--volname",
            "Google Drive",
            "--umask",
            "022",
            "--stats",
            "1s",
            "--log-level",
            "NOTICE",
            "--rc",
            "--rc-addr",
            f"127.0.0.1:{self._rc_port}",
            "--rc-user",
            self._rc_user,
            "--rc-pass",
            self._rc_pass,
        ]
        if self.settings.export_formats:
            cmd.extend(["--drive-export-formats", self.settings.export_formats])
        if self.settings.bwlimit:
            cmd.extend(["--bwlimit", self.settings.bwlimit])

        self._set_state(STATE_STARTING, "")
        self._log(f"Iniciando montaje de {self.settings.remote_name}: en {mount_path} (RC 127.0.0.1:{self._rc_port})")

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except Exception as exc:
            self._log(f"Error al ejecutar rclone: {exc}")
            self._set_state(STATE_ERROR, f"No se pudo iniciar rclone: {exc}")
            return

        with self._lock:
            self._proc = proc

        threading.Thread(target=self._watch_mount_process, args=(proc,), name="rclone-watch", daemon=True).start()

    def _watch_mount_process(self, proc: subprocess.Popen[str]) -> None:
        oauth_detected = False
        last_err_line = ""
        if proc.stdout:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                self._log(line)
                lower = line.lower()
                if any(pat in lower for pat in OAUTH_ERROR_PATTERNS):
                    oauth_detected = True
                    last_err_line = line
                    self._handle_oauth_failure(line)
                elif "critical:" in lower or "error :" in lower or "failed" in lower:
                    last_err_line = line

        rc = proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
            intentional = self._intentional_stop
            cur_state = self.state

        if intentional or cur_state == STATE_AUTH_IN_PROGRESS:
            if cur_state not in (STATE_AUTH_IN_PROGRESS, STATE_AUTH_REQUIRED):
                self._set_state(STATE_STOPPED, "")
            return

        if oauth_detected or cur_state == STATE_AUTH_REQUIRED:
            self._handle_oauth_failure(last_err_line or "El token OAuth de Google Drive ha caducado.")
            return

        self._log(f"rclone mount terminó con código {rc}")
        msg = last_err_line or f"rclone finalizó inesperadamente (código {rc})"
        self._set_state(STATE_ERROR, msg)

        # Reintento con backoff exponencial suave si fue fallo de red transitorio
        delay = min(60, 5 * (2 ** min(self._retry_count, 3)))
        self._retry_count += 1
        self._log(f"Reintentando conexión en {delay} s…")
        timer = threading.Timer(delay, self.start_mount)
        timer.daemon = True
        with self._lock:
            self._retry_timer = timer
        timer.start()

    def _handle_oauth_failure(self, detail: str) -> None:
        friendly = (
            "El token OAuth de Google Drive ha caducado o fue revocado (invalid_grant). "
            "Pulsa «Reconectar con Google» para autorizar de nuevo en un clic."
        )
        self._set_state(STATE_AUTH_REQUIRED, friendly)
        if not self._oauth_alert_sent:
            self._oauth_alert_sent = True
            if self.on_auth_alert:
                try:
                    self.on_auth_alert(friendly)
                except Exception:
                    pass

    def stop_mount(self, lazy_unmount: bool = True) -> bool:
        """Detiene el montaje actual. Si `lazy_unmount=False`, falla sin desmontar si hay archivos abiertos."""
        with self._lock:
            self._intentional_stop = True
            if self._retry_timer:
                self._retry_timer.cancel()
                self._retry_timer = None
            proc = self._proc

        mount_dir = self.settings.mount_dir
        if _is_mountpoint_in_proc(mount_dir):
            flags = ["-uz"] if lazy_unmount else ["-u"]
            res = subprocess.run(["fusermount3", *flags, mount_dir], capture_output=True, text=True, check=False)
            if res.returncode != 0 and not lazy_unmount:
                with self._lock:
                    self._intentional_stop = False
                return False

        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)

        with self._lock:
            self._proc = None
        self._set_state(STATE_STOPPED, "")
        self._log("Montaje detenido limpiamente.")
        return True

    def restart_mount(self) -> None:
        def _worker() -> None:
            self.stop_mount(lazy_unmount=True)
            time.sleep(0.3)
            self.start_mount()

        threading.Thread(target=_worker, daemon=True).start()

    def shutdown(self) -> None:
        self._stop_poller.set()
        self.cancel_oauth_reconnect()
        self.stop_mount(lazy_unmount=True)

    # ------------------------------------------------------------------
    # Cliente HTTP para el servidor RC de rclone
    # ------------------------------------------------------------------

    def rc_call(self, endpoint: str, params: dict[str, Any] | None = None, timeout: float = 4.0) -> dict[str, Any]:
        with self._lock:
            port = self._rc_port
            user = self._rc_user
            pw = self._rc_pass
            proc = self._proc
        if not port or not proc or proc.poll() is not None:
            raise RuntimeError("El motor rclone no está activo.")

        url = f"http://127.0.0.1:{port}/{endpoint.lstrip('/')}"
        body = json.dumps(params or {}).encode("utf-8")
        token = base64.b64encode(f"{user}:{pw}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Basic {token}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8", errors="replace")
            if any(pat in err_body.lower() for pat in OAUTH_ERROR_PATTERNS):
                self._handle_oauth_failure(err_body)
            raise RuntimeError(f"RC {endpoint}: {err_body or err}") from err

    def _poll_loop(self) -> None:
        while not self._stop_poller.is_set():
            try:
                self._poll_once()
            except Exception:
                pass
            self._stop_poller.wait(1.5)

    def _poll_once(self) -> None:
        with self._lock:
            proc = self._proc
            cur_state = self.state

        if not proc or proc.poll() is not None:
            return
        if cur_state in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            return

        try:
            core_stats = self.rc_call("core/stats", timeout=2.5)
            vfs_st = self.rc_call("vfs/stats", timeout=2.5)
            vfs_q = self.rc_call("vfs/queue", timeout=2.5)
            trans_hist = self.rc_call("core/transferred", timeout=2.5)
        except Exception:
            return

        self._retry_count = 0
        self._oauth_alert_sent = False

        disk_cache = vfs_st.get("diskCache") or {}
        transferring = core_stats.get("transferring") or []
        uploads_busy = int(disk_cache.get("uploadsInProgress", 0)) + int(disk_cache.get("uploadsQueued", 0))
        queue_items = vfs_q.get("queue") or []
        hist_items = (trans_hist.get("transferred") or [])[-30:]
        hist_items.reverse()

        with self._lock:
            self.stats = core_stats
            self.vfs_stats = vfs_st
            self.vfs_queue = queue_items
            self.transferred = hist_items

            if self.state != STATE_PAUSED:
                is_busy = bool(transferring) or uploads_busy > 0
                new_st = STATE_SYNCING if is_busy else STATE_MOUNTED
                self.state = new_st
                self.error_message = ""

        now = time.monotonic()
        if now - self._last_quota_ts > 60.0 or not self.quota:
            self._last_quota_ts = now
            try:
                about = self.rc_call(
                    "operations/about",
                    {"fs": f"{self.settings.remote_name}:"},
                    timeout=10.0,
                )
                if about:
                    with self._lock:
                        self.quota = about
            except Exception:
                pass

        self._notify_change()

    # ------------------------------------------------------------------
    # Pausa / Reanudación y Acciones Remotas (Web, Enlace, Refresco)
    # ------------------------------------------------------------------

    def pause_sync(self) -> None:
        if self.state not in (STATE_MOUNTED, STATE_SYNCING):
            return
        try:
            self.rc_call("vfs/poll-interval", {"interval": "0"})
            self.rc_call("core/bwlimit", {"rate": "1k:off"})
            q = self.rc_call("vfs/queue").get("queue") or []
            for item in q:
                if "id" in item:
                    self.rc_call(
                        "vfs/queue-set-expiry",
                        {"id": item["id"], "expiry": 86400.0, "relative": True},
                    )
            self._log("Sincronización en pausa (el disco sigue accesible).")
            self._set_state(STATE_PAUSED, "")
        except Exception as exc:
            self._log(f"Error al pausar sincronización: {exc}")

    def resume_sync(self) -> None:
        if self.state != STATE_PAUSED:
            return
        try:
            rate = self.settings.bwlimit.strip() if self.settings.bwlimit else "off"
            self.rc_call("core/bwlimit", {"rate": rate})
            self.rc_call("vfs/poll-interval", {"interval": self.settings.poll_interval or "15s"})
            q = self.rc_call("vfs/queue").get("queue") or []
            for item in q:
                if "id" in item:
                    self.rc_call(
                        "vfs/queue-set-expiry",
                        {"id": item["id"], "expiry": -86400.0, "relative": True},
                    )
            self.rc_call("vfs/refresh", {"recursive": False}, timeout=8.0)
            self._log("Sincronización reanudada.")
            self._set_state(STATE_MOUNTED, "")
        except Exception as exc:
            self._log(f"Error al reanudar sincronización: {exc}")

    def refresh_directory(self, rel_path: str = "") -> None:
        params: dict[str, Any] = {}
        clean = rel_path.strip("/")
        if clean:
            params["dir"] = clean
        else:
            params["recursive"] = False
        self.rc_call("vfs/refresh", params, timeout=15.0)
        self._log(f"Directorio refrescado: /{clean}")

    def get_drive_web_url(self, rel_path: str) -> str:
        clean = rel_path.strip("/")
        if not clean:
            return "https://drive.google.com/drive/my-drive"
        res = self.rc_call(
            "operations/stat",
            {"fs": f"{self.settings.remote_name}:", "remote": clean},
            timeout=12.0,
        )
        item = res.get("item") or {}
        file_id = item.get("ID")
        if not file_id:
            return "https://drive.google.com/drive/my-drive"
        if item.get("IsDir"):
            return f"https://drive.google.com/drive/folders/{file_id}"
        return f"https://drive.google.com/open?id={file_id}"

    def get_public_share_link(self, rel_path: str) -> str:
        clean = rel_path.strip("/")
        if not clean:
            return "https://drive.google.com/drive/my-drive"
        res = self.rc_call(
            "operations/publiclink",
            {"fs": f"{self.settings.remote_name}:", "remote": clean},
            timeout=15.0,
        )
        url = res.get("url")
        if not url:
            raise RuntimeError("Google Drive no devolvió un enlace público para este elemento.")
        return str(url)

    # ------------------------------------------------------------------
    # Reconexión OAuth en 1 clic sin terminal
    # ------------------------------------------------------------------

    def start_oauth_reconnect(self, open_browser: Callable[[str], None] | None = None) -> None:
        with self._lock:
            if self._oauth_proc and self._oauth_proc.poll() is None:
                if self.auth_url and open_browser:
                    open_browser(self.auth_url)
                return

        def _oauth_worker() -> None:
            # Detener montaje activo antes de renovar credenciales
            self.stop_mount(lazy_unmount=True)
            self.auth_url = ""
            self._set_state(STATE_AUTH_IN_PROGRESS, "Esperando autorización en el navegador…")

            cfg = read_rclone_remote(self.settings.rclone_config, self.settings.remote_name)
            payload: dict[str, str] = {"scope": cfg.get("scope", "drive") or "drive"}
            if cfg.get("client_id"):
                payload["client_id"] = cfg["client_id"]
            if cfg.get("client_secret"):
                payload["client_secret"] = cfg["client_secret"]

            blob = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")
            template_file = DATA_DIR / "oauth_template.html"

            cmd = [
                self.settings.rclone_bin,
                "authorize",
                "drive",
                blob,
                "--auth-no-open-browser",
            ]
            if template_file.is_file():
                cmd.extend(["--template", str(template_file)])

            self._log("Iniciando servidor local OAuth (rclone authorize)…")
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
            except Exception as exc:
                self._set_state(STATE_AUTH_REQUIRED, f"No se pudo lanzar rclone authorize: {exc}")
                return

            with self._lock:
                self._oauth_proc = proc

            collected: list[str] = []
            in_secret_paste = False
            if proc.stdout:
                for raw in proc.stdout:
                    line = raw.rstrip("\n")
                    collected.append(line)
                    stripped = line.strip()
                    if "<---End paste" in stripped:
                        in_secret_paste = False
                    elif stripped and not in_secret_paste:
                        self._log(stripped)
                    if "--->" in stripped:
                        in_secret_paste = True
                    m = AUTH_URL_RE.search(line)
                    if m and not self.auth_url:
                        self.auth_url = m.group(1)
                        self._notify_change()
                        if open_browser:
                            try:
                                open_browser(self.auth_url)
                            except Exception:
                                pass

            rc = proc.wait()
            with self._lock:
                if self._oauth_proc is proc:
                    self._oauth_proc = None

            full_out = "\n".join(collected)
            token_json = extract_token_from_authorize_output(full_out)
            if rc == 0 and token_json:
                try:
                    update_rclone_remote_keys(
                        self.settings.rclone_config,
                        self.settings.remote_name,
                        {"token": token_json},
                    )
                    self._log("Nuevo token OAuth guardado correctamente en rclone.conf.")
                    self.auth_url = ""
                    self._oauth_alert_sent = False
                    if self.on_oauth_success:
                        try:
                            self.on_oauth_success()
                        except Exception:
                            pass
                    self.start_mount()
                    return
                except Exception as exc:
                    self._log(f"Error guardando nuevo token: {exc}")
                    self._set_state(STATE_AUTH_REQUIRED, f"Error al guardar el token: {exc}")
                    return

            if self.state == STATE_AUTH_IN_PROGRESS:
                self._set_state(
                    STATE_AUTH_REQUIRED,
                    "La autorización OAuth fue cancelada o no se completó.",
                )

        threading.Thread(target=_oauth_worker, name="oauth-worker", daemon=True).start()

    def cancel_oauth_reconnect(self) -> None:
        with self._lock:
            proc = self._oauth_proc
            self._oauth_proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self.auth_url = ""
        if self.state == STATE_AUTH_IN_PROGRESS:
            self._set_state(STATE_AUTH_REQUIRED, "Autorización cancelada por el usuario.")

    def get_token_info(self) -> dict[str, Any]:
        return inspect_token_metadata(self.settings.rclone_config, self.settings.remote_name)
