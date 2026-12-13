"""Configuración multicuenta, utilidades de formato, marcadores Nautilus y gestión segura de rclone.conf."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

APP_ID = "io.github.maec.GoogleDriveLinux"
HOME = Path.home()

import platform
import zipfile

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CANDIDATE_DATA = [
    PROJECT_ROOT / "data",
    Path("/usr/share/gdrive-desktop/data"),
    HOME / ".local" / "share" / "gdrive-desktop" / "data",
]
DATA_DIR = next((d for d in _CANDIDATE_DATA if d.is_dir()), PROJECT_ROOT / "data")

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "gdrive-desktop"
STATE_DIR = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local" / "share")) / "gdrive-desktop"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/gdrive-desktop-{os.getuid()}"))

SETTINGS_FILE = CONFIG_DIR / "settings.json"
OAUTH_CLIENT_FILE = CONFIG_DIR / "oauth_client.json"
PINS_FILE = STATE_DIR / "pins.json"
RUNTIME_STATE_FILE = STATE_DIR / "runtime_state.json"
SOCKET_PATH = RUNTIME_DIR / "gdrive-desktop.sock"
GTK_BOOKMARKS_FILE = HOME / ".config" / "gtk-3.0" / "bookmarks"


def detect_rclone_binary() -> str:
    candidates = [
        STATE_DIR / "bin" / "rclone",
        Path("/usr/lib/gdrive-desktop/bin/rclone"),
        HOME / ".local" / "bin" / "rclone",
    ]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    found = shutil.which("rclone")
    return found or str(STATE_DIR / "bin" / "rclone")


def is_rclone_usable(rclone_bin: str | None = None) -> bool:
    target = Path(rclone_bin or detect_rclone_binary())
    return target.is_file() and os.access(target, os.X_OK)


def install_static_rclone() -> str:
    """Descarga e instala automáticamente el binario estático oficial de rclone en ~/.local/share/gdrive-desktop/bin."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        arch = "amd64"
    elif machine in ("aarch64", "arm64"):
        arch = "arm64"
    else:
        raise RuntimeError(f"Arquitectura no soportada para descarga automática de rclone: {machine}")

    url = f"https://downloads.rclone.org/rclone-current-linux-{arch}.zip"
    dest_dir = STATE_DIR / "bin"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_bin = dest_dir / "rclone"

    with tempfile.TemporaryDirectory(prefix="gdrive-rclone-") as tmpd:
        zip_path = Path(tmpd) / "rclone.zip"
        urllib.request.urlretrieve(url, zip_path)
        with zipfile.ZipFile(zip_path, "r") as zf:
            rclone_member = next(
                (n for n in zf.namelist() if n.endswith("/rclone") and not n.endswith("/")),
                None,
            )
            if not rclone_member:
                raise RuntimeError("El archivo descargado de rclone no contiene el binario esperado.")
            tmp_bin = Path(tmpd) / "rclone_bin"
            with zf.open(rclone_member) as src, open(tmp_bin, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(tmp_bin, 0o755)
            os.replace(tmp_bin, dest_bin)

    return str(dest_bin)


def pins_file_for_account(account_id: str) -> Path:
    if account_id == "gdrive":
        return PINS_FILE
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", account_id)
    return STATE_DIR / f"pins_{safe}.json"


def slugify_remote_name(raw_label: str, existing: set[str]) -> str:
    norm = unicodedata.normalize("NFKD", raw_label).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_") or "cuenta"
    base = slug if slug.startswith("gdrive_") else f"gdrive_{slug}"
    candidate = base
    idx = 2
    while candidate in existing:
        candidate = f"{base}_{idx}"
        idx += 1
    return candidate


ACCOUNT_PALETTE: dict[str, dict[str, str]] = {
    "blue": {
        "name": "Zafiro",
        "hex": "#7aa2f7",
        "folder_icon": "folder-blue-google-drive",
    },
    "teal": {
        "name": "Turquesa",
        "hex": "#4fd1c5",
        "folder_icon": "folder-teal-google-drive",
    },
    "violet": {
        "name": "Lavanda",
        "hex": "#bb9af7",
        "folder_icon": "folder-violet-google-drive",
    },
    "amber": {
        "name": "Ámbar",
        "hex": "#e0af68",
        "folder_icon": "folder-orange-google-drive",
    },
    "rose": {
        "name": "Coral",
        "hex": "#f7768e",
        "folder_icon": "folder-pink-google-drive",
    },
    "green": {
        "name": "Salvia",
        "hex": "#9ece6a",
        "folder_icon": "folder-green-google-drive",
    },
}

PALETTE_ORDER = list(ACCOUNT_PALETTE.keys())


def pick_next_accent_color(used_colors: list[str]) -> str:
    for key in PALETTE_ORDER:
        if key not in used_colors:
            return key
    return PALETTE_ORDER[len(used_colors) % len(PALETTE_ORDER)]


@dataclass
class AccountConfig:
    id: str = "gdrive"
    label: str = "Principal"
    remote_name: str = "gdrive"
    mount_dir: str = str(HOME / "Google Drive")
    email: str = ""
    display_name: str = ""
    vfs_cache_max_size: str = "50G"
    bwlimit: str = ""
    accent_color: str = ""
    enabled: bool = True

    @property
    def display_title(self) -> str:
        if self.email and self.label and self.label != self.email:
            return f"{self.label} ({self.email})"
        return self.email or self.label or self.remote_name

    @property
    def short_title(self) -> str:
        return self.label or self.email or self.remote_name

    @property
    def color_key(self) -> str:
        return self.accent_color if self.accent_color in ACCOUNT_PALETTE else "blue"

    @property
    def accent_hex(self) -> str:
        return ACCOUNT_PALETTE[self.color_key]["hex"]

    @property
    def folder_icon_name(self) -> str:
        return ACCOUNT_PALETTE[self.color_key]["folder_icon"]

    @property
    def avatar_letter(self) -> str:
        if self.email and "@" in self.email:
            local, domain = self.email.split("@", 1)
            if not domain.lower().startswith("gmail."):
                return domain[0].upper()
            if local:
                return local[0].upper()
        src = (self.label or self.display_name or self.remote_name or "G").strip()
        return src[0].upper() if src else "G"


@dataclass
class Settings:
    rclone_config: str = str(HOME / ".config" / "rclone" / "rclone.conf")
    rclone_bin: str = field(default_factory=detect_rclone_binary)
    cache_dir: str = str(HOME / ".cache" / "rclone")
    vfs_cache_max_age: str = "720h"
    export_formats: str = "docx,xlsx,pptx,svg"
    poll_interval: str = "15s"
    notifications_enabled: bool = True
    autostart_mount: bool = True
    active_account_id: str = "gdrive"
    accounts: list[AccountConfig] = field(default_factory=list)

    def _ensure_distinct_colors(self) -> None:
        used: list[str] = []
        for acc in self.accounts:
            if acc.accent_color in ACCOUNT_PALETTE and acc.accent_color not in used:
                used.append(acc.accent_color)
            elif acc.accent_color in ACCOUNT_PALETTE:
                used.append(acc.accent_color)
            else:
                acc.accent_color = pick_next_accent_color(used)
                used.append(acc.accent_color)

    @classmethod
    def load(cls) -> "Settings":
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if SETTINGS_FILE.is_file():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                accounts_raw = raw.get("accounts")
                accounts: list[AccountConfig] = []
                if isinstance(accounts_raw, list):
                    acc_fields = set(AccountConfig.__dataclass_fields__.keys())
                    for item in accounts_raw:
                        if isinstance(item, dict):
                            accounts.append(AccountConfig(**{k: v for k, v in item.items() if k in acc_fields}))
                elif "remote_name" in raw:
                    rem = raw.get("remote_name", "gdrive")
                    mdir = raw.get("mount_dir", str(HOME / "Google Drive"))
                    accounts.append(
                        AccountConfig(
                            id=rem,
                            label="Principal",
                            remote_name=rem,
                            mount_dir=mdir,
                            vfs_cache_max_size=raw.get("vfs_cache_max_size", "50G"),
                            bwlimit=raw.get("bwlimit", ""),
                            accent_color="blue",
                            enabled=True,
                        )
                    )

                top_fields = {f for f in cls.__dataclass_fields__ if f != "accounts"}
                filtered = {k: v for k, v in raw.items() if k in top_fields}
                inst = cls(**filtered, accounts=accounts)
                if not is_rclone_usable(inst.rclone_bin):
                    inst.rclone_bin = detect_rclone_binary()
                inst._ensure_distinct_colors()
                if not any(a.id == inst.active_account_id for a in inst.accounts) and inst.accounts:
                    inst.active_account_id = inst.accounts[0].id
                inst.save()
                return inst
            except Exception:
                pass

        # Primer arranque en un equipo nuevo: importar remotos Drive si ya existen en rclone.conf;
        # si el equipo está completamente limpio, iniciar con `accounts=[]` (pantalla de bienvenida)
        default_conf = HOME / ".config" / "rclone" / "rclone.conf"
        discovered: list[AccountConfig] = []
        existing_rems = list_rclone_drive_remotes(default_conf)
        for idx, rem in enumerate(existing_rems):
            mdir = str(HOME / "Google Drive") if idx == 0 else str(HOME / f"Google Drive ({rem})")
            lbl = "Principal" if idx == 0 else rem
            discovered.append(
                AccountConfig(
                    id=rem,
                    label=lbl,
                    remote_name=rem,
                    mount_dir=mdir,
                    enabled=True,
                )
            )

        s = cls(
            active_account_id=discovered[0].id if discovered else "",
            accounts=discovered,
        )
        s._ensure_distinct_colors()
        s.save()
        return s

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = asdict(self)
        atomic_write_json(SETTINGS_FILE, payload)

    def get_account(self, account_id: str | None = None) -> AccountConfig | None:
        target = account_id or self.active_account_id
        for a in self.accounts:
            if a.id == target:
                return a
        return self.accounts[0] if self.accounts else None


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


# ------------------------------------------------------------------
# Marcadores de la barra lateral de Nautilus
# ------------------------------------------------------------------

def ensure_nautilus_bookmark(mount_dir: str, label: str) -> None:
    try:
        GTK_BOOKMARKS_FILE.parent.mkdir(parents=True, exist_ok=True)
        uri = "file://" + urllib.parse.quote(os.path.abspath(mount_dir))
        existing_lines = (
            GTK_BOOKMARKS_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            if GTK_BOOKMARKS_FILE.is_file()
            else []
        )
        for line in existing_lines:
            if line.split(" ", 1)[0] == uri:
                return
        existing_lines.append(f"{uri} {label}")
        GTK_BOOKMARKS_FILE.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def remove_nautilus_bookmark(mount_dir: str) -> None:
    if not GTK_BOOKMARKS_FILE.is_file():
        return
    try:
        uri = "file://" + urllib.parse.quote(os.path.abspath(mount_dir))
        lines = GTK_BOOKMARKS_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = [ln for ln in lines if ln.split(" ", 1)[0] != uri]
        if len(kept) != len(lines):
            GTK_BOOKMARKS_FILE.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------
# Lectura/edición segura de rclone.conf y perfil Google Drive API
# ------------------------------------------------------------------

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


def get_shared_custom_oauth_credentials(conf_path: str | Path) -> tuple[str, str]:
    """Busca `client_id` y `client_secret` en rclone.conf, archivos de configuración o variables de entorno."""
    for rem in list_rclone_drive_remotes(conf_path):
        cfg = read_rclone_remote(conf_path, rem)
        cid = cfg.get("client_id", "").strip()
        csec = cfg.get("client_secret", "").strip()
        if cid and csec:
            return cid, csec

    for candidate in (
        OAUTH_CLIENT_FILE,
        Path("/etc/gdrive-desktop/oauth_client.json"),
        DATA_DIR / "oauth_client.json",
    ):
        if candidate.is_file():
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                cid = str(raw.get("client_id") or "").strip()
                csec = str(raw.get("client_secret") or "").strip()
                if cid and csec:
                    return cid, csec
            except Exception:
                pass

    env_id = os.environ.get("GDRIVE_DESKTOP_CLIENT_ID", "").strip()
    env_sec = os.environ.get("GDRIVE_DESKTOP_CLIENT_SECRET", "").strip()
    if env_id and env_sec:
        return env_id, env_sec
    return "", ""


def save_app_oauth_credentials(client_id: str, client_secret: str) -> None:
    """Guarda credenciales OAuth por defecto para el usuario actual con permisos 0600."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(OAUTH_CLIENT_FILE, {"client_id": client_id.strip(), "client_secret": client_secret.strip()})
    try:
        os.chmod(OAUTH_CLIENT_FILE, 0o600)
    except OSError:
        pass


def update_rclone_remote_keys(conf_path: str | Path, remote_name: str, updates: dict[str, str]) -> None:
    """Actualiza o crea de forma atómica `[remote_name]` preservando el resto de rclone.conf."""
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
        if "type" not in updates:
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


def delete_rclone_remote(conf_path: str | Path, remote_name: str) -> None:
    """Elimina de forma atómica la sección `[remote_name]` de rclone.conf."""
    p = Path(conf_path)
    if not p.is_file():
        return
    old_mode = p.stat().st_mode & 0o777
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    header = f"[{remote_name}]"
    out: list[str] = []
    skip = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            skip = stripped == header
        if not skip:
            out.append(line)

    content = "\n".join(out).rstrip() + ("\n" if out else "")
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


def fetch_google_user_profile(conf_path: str | Path, remote_name: str) -> dict[str, str]:
    """Obtiene `displayName` y `emailAddress` de Google Drive API v3 usando el token actual."""
    cfg = read_rclone_remote(conf_path, remote_name)
    token_raw = cfg.get("token", "")
    if not token_raw:
        return {}
    try:
        access_token = json.loads(token_raw).get("access_token", "")
        if not access_token:
            return {}
        req = urllib.request.Request(
            "https://www.googleapis.com/drive/v3/about?fields=user(displayName,emailAddress)",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        user = data.get("user") or {}
        return {
            "display_name": str(user.get("displayName") or "").strip(),
            "email": str(user.get("emailAddress") or "").strip(),
        }
    except Exception:
        return {}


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
