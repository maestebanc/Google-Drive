"""Extensión Nautilus 4.1 multicuenta para Google Drive para Linux."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
from pathlib import Path
from typing import Any

import gi

for _ver in ("4.1", "4.0"):
    try:
        gi.require_version("Nautilus", _ver)
        break
    except ValueError:
        pass

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Nautilus

HOME = Path.home()
STATE_FILE = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local" / "share")) / "gdrive-desktop" / "runtime_state.json"
SOCK_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/gdrive-desktop-{os.getuid()}")) / "gdrive-desktop.sock"
CLI_BIN = HOME / ".local" / "bin" / "gdrive-desktop"
DEFAULT_MOUNT_DIR = str(HOME / "Google Drive")


class _RuntimeStateCache:
    """Caché ultrarrápida en memoria del archivo local `runtime_state.json`."""

    def __init__(self) -> None:
        self._mtime_ns: int = -1
        self._mounts: list[dict[str, Any]] = [{"mount_dir": DEFAULT_MOUNT_DIR, "account_id": "gdrive", "label": "Principal"}]

    def get_mounts(self) -> list[dict[str, Any]]:
        try:
            st = STATE_FILE.stat()
            if st.st_mtime_ns != self._mtime_ns:
                raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    mounts = raw.get("mounts")
                    if isinstance(mounts, list) and mounts:
                        self._mounts = sorted(
                            mounts, key=lambda m: len(m.get("mount_dir", "")), reverse=True
                        )
                    elif raw.get("mount_dir"):
                        self._mounts = [raw]
                    self._mtime_ns = st.st_mtime_ns
        except Exception:
            pass
        return self._mounts

    def match_path(self, norm_path: str) -> dict[str, Any] | None:
        for m in self.get_mounts():
            md = os.path.normpath(m.get("mount_dir") or DEFAULT_MOUNT_DIR)
            if norm_path == md or norm_path.startswith(md + os.sep):
                return m
        return None


_STATE_CACHE = _RuntimeStateCache()


def _send_daemon_cmd_async(payload: dict[str, Any], files_to_refresh: list[Any] | None = None) -> None:
    def _worker() -> None:
        if not SOCK_PATH.exists() and CLI_BIN.is_file():
            subprocess.Popen([str(CLI_BIN), "--daemon"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(12.0)
                s.connect(str(SOCK_PATH))
                s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                s.recv(65536)
        except OSError:
            if payload.get("cmd") in ("open_ui", "reconnect", "add_account") and CLI_BIN.is_file():
                args = [str(CLI_BIN)]
                if payload.get("cmd") == "reconnect":
                    args.append("--reconnect")
                elif payload.get("cmd") == "add_account":
                    args.append("--add-account")
                subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if files_to_refresh:
            def _inv() -> bool:
                for f in files_to_refresh:
                    try:
                        f.invalidate_extension_info()
                    except Exception:
                        pass
                return False

            GLib.idle_add(_inv)

    threading.Thread(target=_worker, daemon=True).start()


def _open_web_focused_from_nautilus(path: str) -> None:
    """Resuelve el enlace remoto y lo abre desde el propio proceso enfocado de Nautilus en Wayland."""
    def _worker() -> None:
        url = "https://drive.google.com/drive/my-drive"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(12.0)
                s.connect(str(SOCK_PATH))
                s.sendall((json.dumps({"cmd": "resolve_web_url", "path": path}, ensure_ascii=False) + "\n").encode("utf-8"))
                raw = s.recv(65536).decode("utf-8", errors="replace").strip()
                if raw:
                    resp = json.loads(raw)
                    if resp.get("ok") and resp.get("url"):
                        url = resp["url"]
        except Exception:
            pass

        def _launch_on_ui() -> bool:
            display = Gdk.Display.get_default()
            ctx = display.get_app_launch_context() if display else None
            if ctx:
                ctx.set_timestamp(Gdk.CURRENT_TIME)
            try:
                Gio.AppInfo.launch_default_for_uri(url, ctx)
            except Exception:
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return False

        GLib.idle_add(_launch_on_ui)

    threading.Thread(target=_worker, daemon=True).start()


def _inspect_local_vfs_meta(meta_dir: str, rel_path: str) -> tuple[str, str]:
    if not meta_dir:
        return ("emblem-gdrive-cloud", "Solo en la nube")
    meta_file = os.path.join(meta_dir, rel_path)
    if not os.path.isfile(meta_file):
        return ("emblem-gdrive-cloud", "Solo en la nube")
    try:
        with open(meta_file, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("Dirty"):
            return ("emblem-gdrive-syncing", "Subiendo…")
        total = int(d.get("Size", 0))
        cached = sum(int(r.get("Size", 0)) for r in (d.get("Rs") or []))
        if total == 0 or cached >= total:
            return ("emblem-gdrive-cached", "En este dispositivo")
        if cached > 0:
            return ("emblem-gdrive-cloud", "Parcial en caché")
    except Exception:
        pass
    return ("emblem-gdrive-cloud", "Solo en la nube")


class GoogleDriveNautilusExtension(
    GObject.GObject,
    Nautilus.MenuProvider,
    Nautilus.InfoProvider,
    Nautilus.ColumnProvider,
):
    """Integra emblemas, columna de estado y submenú Google Drive en todas las cuentas montadas."""

    def get_columns(self) -> list[Nautilus.Column]:
        return [
            Nautilus.Column.new(
                "GDriveNautilus::status",
                "gdrive_status",
                "Estado Drive",
                "Disponibilidad local o en la nube en Google Drive",
            )
        ]

    def update_file_info(self, file: Nautilus.FileInfo) -> None:
        if file.get_uri_scheme() != "file":
            return
        loc = file.get_location()
        if not loc:
            return
        path = loc.get_path()
        if not path:
            return

        norm_path = os.path.normpath(path)
        mnt = _STATE_CACHE.match_path(norm_path)
        if not mnt:
            return

        mount_dir = os.path.normpath(mnt.get("mount_dir") or DEFAULT_MOUNT_DIR)
        daemon_state = mnt.get("state", "")

        # Emblema en la carpeta raíz de cualquiera de las cuentas vista desde ~
        if norm_path == mount_dir:
            if daemon_state in ("AUTH_REQUIRED", "ERROR"):
                file.add_emblem("emblem-gdrive-error")
                file.add_string_attribute("gdrive_status", "Sesión caducada")
            elif daemon_state in ("SYNCING", "STARTING", "AUTH_IN_PROGRESS"):
                file.add_emblem("emblem-gdrive-syncing")
                file.add_string_attribute("gdrive_status", "Sincronizando…")
            elif daemon_state == "MOUNTED":
                file.add_emblem("emblem-gdrive-pinned")
                file.add_string_attribute("gdrive_status", "Conectado")
            return

        rel = norm_path[len(mount_dir) + 1 :]
        transferring: list[str] = mnt.get("transferring") or []
        queued: list[str] = mnt.get("queued") or []
        hydrating: list[str] = mnt.get("hydrating") or []
        pinned: dict[str, bool] = mnt.get("pinned") or {}

        for active in (*transferring, *queued, *hydrating):
            if rel == active or rel.startswith(active + "/") or active.startswith(rel + "/"):
                file.add_emblem("emblem-gdrive-syncing")
                file.add_string_attribute("gdrive_status", "Sincronizando…")
                return

        matched_pin: str | None = None
        if rel in pinned:
            matched_pin = rel
        else:
            for pk in pinned:
                if rel.startswith(pk + "/"):
                    matched_pin = pk
                    break

        if matched_pin is not None:
            is_hydrated = bool(pinned.get(matched_pin))
            if is_hydrated or file.is_directory():
                file.add_emblem("emblem-gdrive-pinned")
                file.add_string_attribute("gdrive_status", "Disponible sin conexión")
            else:
                file.add_emblem("emblem-gdrive-syncing")
                file.add_string_attribute("gdrive_status", "Pendiente sin conexión…")
            return

        if not file.is_directory():
            emblem, label = _inspect_local_vfs_meta(mnt.get("vfs_meta_dir", ""), rel)
            file.add_emblem(emblem)
            file.add_string_attribute("gdrive_status", label)
        else:
            file.add_string_attribute("gdrive_status", "En la nube")

    # ------------------------------------------------------------------
    # Menús contextuales multicuenta
    # ------------------------------------------------------------------

    def get_file_items(self, files: list[Nautilus.FileInfo]) -> list[Nautilus.MenuItem]:
        if not files:
            return []

        valid_paths: list[str] = []
        valid_files: list[Nautilus.FileInfo] = []
        matched_mount: dict[str, Any] | None = None
        is_root_only = False

        for f in files:
            if f.get_uri_scheme() != "file" or not f.get_location():
                return []
            p = f.get_location().get_path()
            if not p:
                return []
            np = os.path.normpath(p)
            mnt = _STATE_CACHE.match_path(np)
            if not mnt:
                return []
            if matched_mount is None:
                matched_mount = mnt
            md = os.path.normpath(mnt.get("mount_dir") or DEFAULT_MOUNT_DIR)
            if np == md:
                is_root_only = True
            valid_paths.append(np)
            valid_files.append(f)

        assert matched_mount is not None
        acc_id = matched_mount.get("account_id", "")
        acc_label = matched_mount.get("label", "")
        total_mounts = len(_STATE_CACHE.get_mounts())
        menu_title = f"Google Drive ({acc_label})" if total_mounts > 1 and acc_label else "Google Drive"

        root_item = Nautilus.MenuItem.new(
            "GDriveNautilus::root_menu",
            menu_title,
            "Opciones de Google Drive para Linux",
            "io.github.maec.GoogleDriveLinux",
        )
        submenu = Nautilus.Menu()
        root_item.set_submenu(submenu)

        if matched_mount.get("state") == "AUTH_REQUIRED":
            it_reconn = Nautilus.MenuItem.new(
                "GDriveNautilus::reconnect",
                "🔑 Reconectar esta cuenta…",
                "Renovar el token OAuth en el navegador",
                "dialog-password-symbolic",
            )
            it_reconn.connect(
                "activate", lambda _m, aid=acc_id: _send_daemon_cmd_async({"cmd": "reconnect", "account": aid})
            )
            submenu.append_item(it_reconn)

        if not is_root_only:
            it_pin = Nautilus.MenuItem.new(
                "GDriveNautilus::pin",
                "📌 Disponible sin conexión",
                "Descargar y mantener siempre una copia local en este dispositivo",
                "starred-symbolic",
            )
            it_pin.connect(
                "activate",
                lambda _m, ps=list(valid_paths), fs=list(valid_files): _send_daemon_cmd_async(
                    {"cmd": "pin", "paths": ps}, fs
                ),
            )
            submenu.append_item(it_pin)

            it_evict = Nautilus.MenuItem.new(
                "GDriveNautilus::evict",
                "☁️ Liberar espacio (solo en la nube)",
                "Eliminar la copia en caché local manteniendo el archivo en Google Drive",
                "weather-overcast-symbolic",
            )
            it_evict.connect(
                "activate",
                lambda _m, ps=list(valid_paths), fs=list(valid_files): _send_daemon_cmd_async(
                    {"cmd": "evict", "paths": ps}, fs
                ),
            )
            submenu.append_item(it_evict)

            if len(valid_paths) == 1:
                single = valid_paths[0]
                it_link = Nautilus.MenuItem.new(
                    "GDriveNautilus::copy_link",
                    "🔗 Copiar enlace para compartir",
                    "Generar o recuperar el enlace de Google Drive en el portapapeles",
                    "insert-link-symbolic",
                )
                it_link.connect(
                    "activate",
                    lambda _m, p=single: _send_daemon_cmd_async({"cmd": "copy_link", "path": p}),
                )
                submenu.append_item(it_link)

                it_web = Nautilus.MenuItem.new(
                    "GDriveNautilus::open_web",
                    "🌐 Abrir en Google Drive web",
                    "Abrir directamente este elemento en drive.google.com",
                    "web-browser-symbolic",
                )
                it_web.connect(
                    "activate",
                    lambda _m, p=single: _open_web_focused_from_nautilus(p),
                )
                submenu.append_item(it_web)

        it_panel = Nautilus.MenuItem.new(
            "GDriveNautilus::open_panel",
            "🪟 Abrir panel de esta cuenta",
            "Mostrar transferencias, cuota y preferencias",
            "preferences-system-symbolic",
        )
        it_panel.connect(
            "activate", lambda _m, aid=acc_id: _send_daemon_cmd_async({"cmd": "open_ui", "account": aid})
        )
        submenu.append_item(it_panel)

        return [root_item]

    def get_background_items(self, current_folder: Nautilus.FileInfo) -> list[Nautilus.MenuItem]:
        if not current_folder or current_folder.get_uri_scheme() != "file" or not current_folder.get_location():
            return []
        p = current_folder.get_location().get_path()
        if not p:
            return []

        np = os.path.normpath(p)
        mnt = _STATE_CACHE.match_path(np)
        if not mnt:
            return []

        acc_id = mnt.get("account_id", "")
        acc_label = mnt.get("label", "")
        total_mounts = len(_STATE_CACHE.get_mounts())
        menu_title = f"Google Drive ({acc_label})" if total_mounts > 1 and acc_label else "Google Drive"

        root_item = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_root",
            menu_title,
            "Acciones de Google Drive en esta carpeta",
            "io.github.maec.GoogleDriveLinux",
        )
        submenu = Nautilus.Menu()
        root_item.set_submenu(submenu)

        if mnt.get("state") == "AUTH_REQUIRED":
            it_reconn = Nautilus.MenuItem.new(
                "GDriveNautilus::bg_reconnect",
                "🔑 Reconectar esta cuenta…",
                "Renovar el token OAuth en el navegador",
                "dialog-password-symbolic",
            )
            it_reconn.connect(
                "activate", lambda _m, aid=acc_id: _send_daemon_cmd_async({"cmd": "reconnect", "account": aid})
            )
            submenu.append_item(it_reconn)

        it_refresh = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_refresh",
            "🔄 Buscar cambios remotos aquí",
            "Forzar comprobación inmediata de cambios en la nube",
            "view-refresh-symbolic",
        )
        it_refresh.connect("activate", lambda _m, path=np: _send_daemon_cmd_async({"cmd": "refresh", "path": path}))
        submenu.append_item(it_refresh)

        it_web = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_web",
            "🌐 Abrir esta carpeta en Google Drive web",
            "Abrir en el navegador",
            "web-browser-symbolic",
        )
        it_web.connect("activate", lambda _m, path=np: _open_web_focused_from_nautilus(path))
        submenu.append_item(it_web)

        it_add = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_add_acc",
            "➕ Añadir otra cuenta de Google…",
            "Vincular una cuenta adicional en ~/Google Drive (Nombre)",
            "list-add-symbolic",
        )
        it_add.connect("activate", lambda _m: _send_daemon_cmd_async({"cmd": "add_account"}))
        submenu.append_item(it_add)

        it_panel = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_panel",
            "🪟 Abrir panel de Google Drive",
            "Mostrar el centro de control de Google Drive",
            "preferences-system-symbolic",
        )
        it_panel.connect(
            "activate", lambda _m, aid=acc_id: _send_daemon_cmd_async({"cmd": "open_ui", "account": aid})
        )
        submenu.append_item(it_panel)

        return [root_item]
