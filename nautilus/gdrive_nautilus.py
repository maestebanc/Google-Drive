"""Extensión Nautilus 4.1 para Google Drive para Linux (emblemas, columna y menú contextual)."""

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

from gi.repository import Gio, GLib, GObject, Nautilus

HOME = Path.home()
STATE_FILE = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local" / "share")) / "gdrive-desktop" / "runtime_state.json"
SOCK_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/gdrive-desktop-{os.getuid()}")) / "gdrive-desktop.sock"
CLI_BIN = HOME / ".local" / "bin" / "gdrive-desktop"
DEFAULT_MOUNT_DIR = str(HOME / "Google Drive")


class _RuntimeStateCache:
    """Caché ultrarrápida en memoria del archivo local `runtime_state.json`."""

    def __init__(self) -> None:
        self._mtime_ns: int = -1
        self._data: dict[str, Any] = {"mount_dir": DEFAULT_MOUNT_DIR}

    def get(self) -> dict[str, Any]:
        try:
            st = STATE_FILE.stat()
            if st.st_mtime_ns != self._mtime_ns:
                raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._data = raw
                    self._mtime_ns = st.st_mtime_ns
        except OSError:
            pass
        except Exception:
            pass
        return self._data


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
            if payload.get("cmd") in ("open_ui", "reconnect") and CLI_BIN.is_file():
                args = [str(CLI_BIN), "--reconnect"] if payload.get("cmd") == "reconnect" else [str(CLI_BIN)]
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


def _inspect_local_vfs_meta(meta_dir: str, rel_path: str) -> tuple[str, str]:
    """Devuelve `(emblem_name, status_label)` leyendo únicamente el JSON local de `vfsMeta`."""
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
    """Integra emblemas, columna de estado y submenú Google Drive en Nautilus."""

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

        st = _STATE_CACHE.get()
        mount_dir = os.path.normpath(st.get("mount_dir") or DEFAULT_MOUNT_DIR)
        norm_path = os.path.normpath(path)
        daemon_state = st.get("state", "")

        # Emblema en la propia carpeta raíz ~/Google Drive vista desde ~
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

        if not norm_path.startswith(mount_dir + os.sep):
            return

        rel = norm_path[len(mount_dir) + 1 :]
        transferring: list[str] = st.get("transferring") or []
        queued: list[str] = st.get("queued") or []
        hydrating: list[str] = st.get("hydrating") or []
        pinned: dict[str, bool] = st.get("pinned") or {}

        # 1. ¿Está sincronizándose o hidratándose ahora mismo?
        for active in (*transferring, *queued, *hydrating):
            if rel == active or rel.startswith(active + "/") or active.startswith(rel + "/"):
                file.add_emblem("emblem-gdrive-syncing")
                file.add_string_attribute("gdrive_status", "Sincronizando…")
                return

        # 2. ¿Está fijado como "Disponible sin conexión" (él o una carpeta padre)?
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

        # 3. Archivos normales: inspeccionar `vfsMeta` en SSD local (0 llamadas a FUSE)
        if not file.is_directory():
            emblem, label = _inspect_local_vfs_meta(st.get("vfs_meta_dir", ""), rel)
            file.add_emblem(emblem)
            file.add_string_attribute("gdrive_status", label)
        else:
            file.add_string_attribute("gdrive_status", "En la nube")

    # ------------------------------------------------------------------
    # Menús contextuales (clic derecho sobre archivos/carpetas o fondo)
    # ------------------------------------------------------------------

    def get_file_items(self, files: list[Nautilus.FileInfo]) -> list[Nautilus.MenuItem]:
        if not files:
            return []

        st = _STATE_CACHE.get()
        mount_dir = os.path.normpath(st.get("mount_dir") or DEFAULT_MOUNT_DIR)

        valid_paths: list[str] = []
        valid_files: list[Nautilus.FileInfo] = []
        is_root_only = False

        for f in files:
            if f.get_uri_scheme() != "file" or not f.get_location():
                return []
            p = f.get_location().get_path()
            if not p:
                return []
            np = os.path.normpath(p)
            if np == mount_dir:
                is_root_only = True
                valid_paths.append(np)
                valid_files.append(f)
            elif np.startswith(mount_dir + os.sep):
                valid_paths.append(np)
                valid_files.append(f)
            else:
                return []

        root_item = Nautilus.MenuItem.new(
            "GDriveNautilus::root_menu",
            "Google Drive",
            "Opciones de Google Drive para Linux",
            "io.github.maec.GoogleDriveLinux",
        )
        submenu = Nautilus.Menu()
        root_item.set_submenu(submenu)

        daemon_state = st.get("state", "")
        if daemon_state == "AUTH_REQUIRED":
            it_reconn = Nautilus.MenuItem.new(
                "GDriveNautilus::reconnect",
                "🔑 Reconectar cuenta de Google…",
                "Renovar el token OAuth en el navegador",
                "dialog-password-symbolic",
            )
            it_reconn.connect("activate", lambda _m: _send_daemon_cmd_async({"cmd": "reconnect"}))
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
                    lambda _m, p=single: _send_daemon_cmd_async({"cmd": "open_web", "path": p}),
                )
                submenu.append_item(it_web)

        it_panel = Nautilus.MenuItem.new(
            "GDriveNautilus::open_panel",
            "🪟 Abrir panel de Google Drive",
            "Mostrar transferencias, cuota y preferencias",
            "preferences-system-symbolic",
        )
        it_panel.connect("activate", lambda _m: _send_daemon_cmd_async({"cmd": "open_ui"}))
        submenu.append_item(it_panel)

        return [root_item]

    def get_background_items(self, current_folder: Nautilus.FileInfo) -> list[Nautilus.MenuItem]:
        if not current_folder or current_folder.get_uri_scheme() != "file" or not current_folder.get_location():
            return []
        p = current_folder.get_location().get_path()
        if not p:
            return []

        st = _STATE_CACHE.get()
        mount_dir = os.path.normpath(st.get("mount_dir") or DEFAULT_MOUNT_DIR)
        np = os.path.normpath(p)
        if np != mount_dir and not np.startswith(mount_dir + os.sep):
            return []

        root_item = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_root",
            "Google Drive",
            "Acciones de Google Drive en esta carpeta",
            "io.github.maec.GoogleDriveLinux",
        )
        submenu = Nautilus.Menu()
        root_item.set_submenu(submenu)

        if st.get("state") == "AUTH_REQUIRED":
            it_reconn = Nautilus.MenuItem.new(
                "GDriveNautilus::bg_reconnect",
                "🔑 Reconectar cuenta de Google…",
                "Renovar el token OAuth en el navegador",
                "dialog-password-symbolic",
            )
            it_reconn.connect("activate", lambda _m: _send_daemon_cmd_async({"cmd": "reconnect"}))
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
        it_web.connect("activate", lambda _m, path=np: _send_daemon_cmd_async({"cmd": "open_web", "path": path}))
        submenu.append_item(it_web)

        it_panel = Nautilus.MenuItem.new(
            "GDriveNautilus::bg_panel",
            "🪟 Abrir panel de Google Drive",
            "Mostrar el centro de control de Google Drive",
            "preferences-system-symbolic",
        )
        it_panel.connect("activate", lambda _m: _send_daemon_cmd_async({"cmd": "open_ui"}))
        submenu.append_item(it_panel)

        return [root_item]
