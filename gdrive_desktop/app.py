"""Coordinador principal (Adw.Application) que integra motor, caché, IPC, bandeja y ventana."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib

from .cache_manager import CacheManager
from .config import APP_ID, Settings, format_bytes, format_speed
from .ipc import IPCServer
from .rclone_engine import RcloneEngine, STATE_MOUNTED, STATE_SYNCING
from .tray import TrayController
from .window import GDriveWindow


class GDriveApplication(Adw.Application):
    """Aplicación/Demonio único para Google Drive en Linux."""

    def __init__(self, start_hidden: bool = False, auto_reconnect: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.start_hidden = start_hidden
        self.auto_reconnect = auto_reconnect

        self.settings = Settings.load()
        self.engine = RcloneEngine(
            self.settings,
            on_change=self._schedule_ui_refresh,
            on_auth_alert=self._on_auth_alert_from_thread,
            on_oauth_success=self._on_oauth_success_from_thread,
        )
        self.cache_manager = CacheManager(
            self.settings,
            self.engine,
            on_change=self._schedule_ui_refresh,
        )
        self.ipc_server = IPCServer(self._handle_ipc_request)
        self.tray: TrayController | None = None
        self.window: GDriveWindow | None = None
        self._refresh_pending = False
        self._held = False

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        # Mantener el demonio vivo aunque se cierre la ventana principal
        self.hold()
        self._held = True

        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_unix_signal)

        self.ipc_server.start()
        try:
            self.tray = TrayController(self)
        except Exception as exc:
            print(f"[app] No se pudo iniciar la bandeja: {exc}")

        self.cache_manager.write_runtime_state()
        if self.settings.autostart_mount:
            self.engine.start_mount()
            self.cache_manager.enqueue_all_pinned()

        # Refresco periódico suave de estado para Nautilus y UI
        GLib.timeout_add_seconds(2, self._periodic_tick)

        if self.auto_reconnect:
            GLib.idle_add(self.trigger_oauth_reconnect)

    def do_activate(self) -> None:
        if self.start_hidden and self.window is None:
            # Primera activación arrancando como --daemon: permanecer en segundo plano
            self.start_hidden = False
            return
        self.present_main_window()

    def present_main_window(self) -> None:
        if self.window is None:
            self.window = GDriveWindow(self)
        self.window.refresh_all()
        self.window.present()

    def _periodic_tick(self) -> bool:
        self.cache_manager.write_runtime_state()
        if self.tray:
            self.tray.refresh()
        if self.window and self.window.get_visible():
            self.window.refresh_all()
        return True

    def _schedule_ui_refresh(self) -> None:
        if self._refresh_pending:
            return
        self._refresh_pending = True

        def _do_refresh() -> bool:
            self._refresh_pending = False
            self.cache_manager.write_runtime_state()
            if self.tray:
                self.tray.refresh()
            if self.window and self.window.get_visible():
                self.window.refresh_all()
            return False

        GLib.idle_add(_do_refresh)

    # ------------------------------------------------------------------
    # Acciones globales reutilizadas por Bandeja, Ventana, IPC y Nautilus
    # ------------------------------------------------------------------

    def open_uri(self, uri: str) -> None:
        def _launch() -> bool:
            try:
                Gio.AppInfo.launch_default_for_uri(uri, None)
            except Exception:
                subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return False

        GLib.idle_add(_launch)

    def open_mount_folder(self) -> None:
        os.makedirs(self.settings.mount_dir, exist_ok=True)
        uri = Gio.File.new_for_path(self.settings.mount_dir).get_uri()
        self.open_uri(uri)

    def copy_text_to_clipboard(self, text: str) -> None:
        def _copy() -> bool:
            display = Gdk.Display.get_default()
            if display:
                display.get_clipboard().set(text)
            if shutil.which("wl-copy"):
                subprocess.Popen(
                    ["wl-copy", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            return False

        GLib.idle_add(_copy)

    def trigger_oauth_reconnect(self) -> None:
        self.engine.start_oauth_reconnect(open_browser=self.open_uri)

    def pause_all(self) -> None:
        self.cache_manager.set_paused(True)
        threading.Thread(target=self.engine.pause_sync, daemon=True).start()

    def resume_all(self) -> None:
        self.cache_manager.set_paused(False)
        threading.Thread(target=self.engine.resume_sync, daemon=True).start()

    def refresh_remote(self, rel_path: str = "") -> None:
        def _bg() -> None:
            try:
                self.engine.refresh_directory(rel_path)
            except Exception:
                pass

        threading.Thread(target=_bg, daemon=True).start()

    def _on_unix_signal(self) -> bool:
        self.quit_daemon()
        return GLib.SOURCE_REMOVE

    def quit_daemon(self) -> None:
        self.ipc_server.stop()
        self.cache_manager.shutdown()
        self.engine.shutdown()
        if self._held:
            self._held = False
            self.release()
        self.quit()

    # ------------------------------------------------------------------
    # Notificaciones nativas con botones interactivos
    # ------------------------------------------------------------------

    def send_desktop_notification(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        with_oauth_actions: bool = False,
    ) -> None:
        if not self.settings.notifications_enabled:
            return

        def _notify_worker() -> None:
            cmd = [
                "notify-send",
                "-a",
                "Google Drive",
                "-i",
                "io.github.maec.GoogleDriveLinux",
                "-u",
                urgency,
            ]
            if with_oauth_actions:
                cmd.extend(
                    [
                        "-A",
                        "reconnect=Reconectar cuenta",
                        "-A",
                        "panel=Abrir panel",
                    ]
                )
            cmd.extend([title, body])
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
                chosen = (res.stdout or "").strip()
                if chosen == "reconnect":
                    GLib.idle_add(self.present_main_window)
                    GLib.idle_add(self.trigger_oauth_reconnect)
                elif chosen == "panel":
                    GLib.idle_add(self.present_main_window)
            except Exception:
                pass

        threading.Thread(target=_notify_worker, daemon=True).start()

    def _on_auth_alert_from_thread(self, message: str) -> None:
        self.send_desktop_notification(
            "⚠️ Sesión de Google Drive caducada",
            message,
            urgency="critical",
            with_oauth_actions=True,
        )

    def _on_oauth_success_from_thread(self) -> None:
        self.send_desktop_notification(
            "✓ Conectado a Google Drive",
            f"Tu cuenta se ha reconectado y la unidad se está montando en {self.settings.mount_dir}.",
            urgency="normal",
        )
        if self.window:
            GLib.idle_add(self.window.show_toast, "¡Cuenta de Google conectada con éxito!")

    # ------------------------------------------------------------------
    # Despachador IPC (usado por Nautilus y CLI)
    # ------------------------------------------------------------------

    def _handle_ipc_request(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = req.get("cmd", "")

        if cmd == "status":
            used_b, cache_files = self.cache_manager.get_effective_cache_usage()
            return {
                "ok": True,
                "state": self.engine.state,
                "error": self.engine.error_message,
                "mount_dir": self.settings.mount_dir,
                "remote": self.settings.remote_name,
                "speed": format_speed((self.engine.stats or {}).get("speed", 0)),
                "cache_used": format_bytes(used_b),
                "cache_files": cache_files,
                "pinned_count": len(self.cache_manager.pinned),
                "quota": {
                    "used": format_bytes((self.engine.quota or {}).get("used")),
                    "total": format_bytes((self.engine.quota or {}).get("total")),
                },
            }

        if cmd == "open_ui":
            GLib.idle_add(self.present_main_window)
            return {"ok": True}

        if cmd == "reconnect":
            GLib.idle_add(self.present_main_window)
            GLib.idle_add(self.trigger_oauth_reconnect)
            return {"ok": True}

        if cmd == "pin":
            paths = req.get("paths") or []
            added = self.cache_manager.pin_paths(paths)
            if added:
                self.send_desktop_notification(
                    "📌 Disponible sin conexión",
                    f"Descargando copia local para {len(added)} elemento(s).",
                )
            return {"ok": True, "pinned": added}

        if cmd == "evict":
            paths = req.get("paths") or []
            ok, msg = self.cache_manager.evict_paths(paths)
            self.send_desktop_notification(
                "☁️ Espacio local" if ok else "⚠️ No se pudo liberar espacio",
                msg,
            )
            return {"ok": ok, "message": msg}

        if cmd == "open_web":
            rel = self._to_rel(req.get("path", ""))
            try:
                if self.engine.state in (STATE_MOUNTED, STATE_SYNCING):
                    url = self.engine.get_drive_web_url(rel)
                else:
                    url = "https://drive.google.com/drive/my-drive"
                self.open_uri(url)
                return {"ok": True, "url": url}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if cmd == "copy_link":
            rel = self._to_rel(req.get("path", ""))
            try:
                url = self.engine.get_public_share_link(rel)
                self.copy_text_to_clipboard(url)
                self.send_desktop_notification("🔗 Enlace copiado", url)
                return {"ok": True, "url": url}
            except Exception as exc:
                self.send_desktop_notification("⚠️ Error al crear enlace", str(exc))
                return {"ok": False, "error": str(exc)}

        if cmd == "refresh":
            rel = self._to_rel(req.get("path", ""))
            self.refresh_remote(rel)
            return {"ok": True}

        if cmd == "pause":
            self.pause_all()
            return {"ok": True}

        if cmd == "resume":
            self.resume_all()
            return {"ok": True}

        if cmd == "quit":
            GLib.idle_add(self.quit_daemon)
            return {"ok": True}

        return {"ok": False, "error": f"Comando desconocido: {cmd}"}

    def _to_rel(self, path: str) -> str:
        if not path:
            return ""
        norm_p = os.path.normpath(path)
        norm_m = os.path.normpath(self.settings.mount_dir)
        if norm_p == norm_m:
            return ""
        if norm_p.startswith(norm_m + os.sep):
            return norm_p[len(norm_m) + 1 :]
        return path.strip("/")
