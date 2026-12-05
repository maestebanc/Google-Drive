"""Configuración persistente, utilidades de formato y lectura/actualización segura de rclone.conf."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

APP_ID = "io.github.maec.GoogleDriveLinux"
HOME = Path.home()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "gdrive-desktop"
STATE_DIR = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local" / "share")) / "gdrive-desktop"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/gdrive-desktop-{os.getuid()}"))

SETTINGS_FILE = CONFIG_DIR / "settings.json"
PINS_FILE = STATE_DIR / "pins.json"
RUNTIME_STATE_FILE = STATE_DIR / "runtime_state.json"
SOCKET_PATH = RUNTIME_DIR / "gdrive-desktop.sock"


def detect_rclone_binary() -> str:
    local_bin = HOME / ".local" / "bin" / "rclone"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    found = shutil.which("rclone")
    return found or str(local_bin)


@dataclass
class Settings:
    remote_name: str = "gdrive"
    mount_dir: str = str(HOME / "Google Drive")
    rclone_config: str = str(HOME / ".config" / "rclone" / "rclone.conf")
    rclone_bin: str = field(default_factory=detect_rclone_binary)
    cache_dir: str = str(HOME / ".cache" / "rclone")
    vfs_cache_max_size: str = "50G"
    vfs_cache_max_age: str = "720h"
    bwlimit: str = ""
    export_formats: str = "docx,xlsx,pptx,svg"
    poll_interval: str = "15s"
    notifications_enabled: bool = True
    autostart_mount: bool = True

    @classmethod
    def load(cls) -> "Settings":
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if SETTINGS_FILE.is_file():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                valid_keys = {f for f in cls.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in valid_keys}
                return cls(**filtered)
            except Exception:
                pass
        s = cls()
        s.save()
        return s

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write_json(SETTINGS_FILE, asdict(self))


def atomic_write_json(target: Path, payload: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_rclone_remote(conf_path: str | Path, remote_name: str) -> dict[str, str]:
    """Lee las claves de `[remote_name]` en rclone.conf sin alterar formato ni comentarios."""
    p = Path(conf_path)
    if not p.is_file():
        return {}
    in_section = False
    result: dict[str, str] = {}
    header = f"[{remote_name}]"
    for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_section = stripped == header
            continue
        if in_section and "=" in raw_line:
            k, v = raw_line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def list_rclone_drive_remotes(conf_path: str | Path) -> list[str]:
    """Lista los nombres de remotos tipo `drive` en rclone.conf."""
    p = Path(conf_path)
    if not p.is_file():
        return []
    remotes: list[str] = []
    current: str | None = None
    current_type: str | None = None
    for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current and current_type == "drive":
                remotes.append(current)
            current = stripped[1:-1].strip()
            current_type = None
        elif current and "=" in raw_line and not stripped.startswith(("#", ";")):
            k, v = raw_line.split("=", 1)
            if k.strip() == "type":
                current_type = v.strip()
    if current and current_type == "drive":
        remotes.append(current)
    return remotes


def update_rclone_remote_keys(conf_path: str | Path, remote_name: str, updates: dict[str, str]) -> None:
    """Actualiza de forma atómica claves dentro de `[remote_name]` preservando el resto del archivo."""
    p = Path(conf_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    old_mode = p.stat().st_mode & 0o777 if p.is_file() else 0o600
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines() if p.is_file() else []

    header = f"[{remote_name}]"
    out: list[str] = []
    in_section = False
    section_found = False
    written_keys: set[str] = set()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section:
                for k, v in updates.items():
                    if k not in written_keys:
                        out.append(f"{k} = {v}")
                        written_keys.add(k)
            in_section = stripped == header
            if in_section:
                section_found = True
            out.append(line)
            continue

        if in_section and "=" in line and not stripped.startswith(("#", ";")):
            k = line.split("=", 1)[0].strip()
            if k in updates:
                out.append(f"{k} = {updates[k]}")
                written_keys.add(k)
                continue
        out.append(line)

    if in_section:
        for k, v in updates.items():
            if k not in written_keys:
                out.append(f"{k} = {v}")
                written_keys.add(k)

    if not section_found:
        if out and out[-1].strip():
            out.append("")
        out.append(header)
        out.append("type = drive")
        if "scope" not in updates:
            out.append("scope = drive")
        for k, v in updates.items():
            out.append(f"{k} = {v}")

    content = "\n".join(out) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".rclone.conf.", dir=str(p.parent))
    try:
        os.chmod(fd, old_mode or 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def inspect_token_metadata(conf_path: str | Path, remote_name: str) -> dict[str, Any]:
    """Extrae metadatos no sensibles del token OAuth (caducidad, client_id propio, etc.)."""
    cfg = read_rclone_remote(conf_path, remote_name)
    if not cfg:
        return {"configured": False, "has_custom_client": False, "expiry": None, "expired": True}

    client_id = cfg.get("client_id", "")
    token_raw = cfg.get("token", "")
    expiry_str = None
    expired = False
    has_refresh = False

    if token_raw:
        try:
            tok = json.loads(token_raw)
            expiry_str = tok.get("expiry")
            has_refresh = bool(tok.get("refresh_token"))
            if expiry_str:
                exp_dt = datetime.fromisoformat(expiry_str)
                now = datetime.now(exp_dt.tzinfo)
                expired = exp_dt <= now
        except Exception:
            expired = True
    else:
        expired = True

    masked_client = ""
    if client_id:
        prefix = client_id.split(".")[0]
        masked_client = prefix[:14] + "…" if len(prefix) > 14 else prefix

    return {
        "configured": True,
        "scope": cfg.get("scope", "drive"),
        "has_custom_client": bool(client_id),
        "masked_client_id": masked_client,
        "has_refresh_token": has_refresh,
        "expiry": expiry_str,
        "access_token_expired": expired,
    }


def format_bytes(num_bytes: int | float | None) -> str:
    if num_bytes is None or num_bytes < 0:
        return "—"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(val)} B"
            return f"{val:,.1f} {unit}".replace(",", "X").replace(".", ",").replace("X", ".")
        val /= 1024.0
    return f"{val:.1f} PB"


def format_speed(bytes_per_sec: int | float | None) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return "0 B/s"
    return f"{format_bytes(bytes_per_sec)}/s"


def format_eta(seconds: int | float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    m, sec = divmod(s, 60)
    if m < 60:
        return f"{m} min {sec:02d} s"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d} min"
