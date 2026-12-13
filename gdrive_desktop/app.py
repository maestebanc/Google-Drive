"""Coordinador multicuenta (Adw.Application) que integra motores, cachés, IPC, bandeja y ventana."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .cache_manager import CacheManager
from .config import (
    ACCOUNT_PALETTE,
    APP_ID,
    HOME,
    RUNTIME_STATE_FILE,
    AccountConfig,
    Settings,
    atomic_write_json,
    delete_rclone_remote,
    ensure_nautilus_bookmark,
    format_bytes,
    format_speed,
    get_shared_custom_oauth_credentials,
    install_static_rclone,
    is_rclone_usable,
    list_rclone_drive_remotes,
    pick_next_accent_color,
    pins_file_for_account,
    remove_nautilus_bookmark,
    save_app_oauth_credentials,
    slugify_remote_name,
    update_rclone_remote_keys,
)
from .ipc import IPCServer
from .rclone_engine import RcloneEngine, STATE_MOUNTED, STATE_SYNCING, run_rclone_oauth_flow
from .tray import TrayController
from .window import GDriveWindow


@dataclass
class AccountSlot:
    account: AccountConfig
    engine: RcloneEngine
    cache_manager: CacheManager


def _fetch_profile_with_token_json(token_json: str) -> dict[str, str]:
    try:
        access_tok = json.loads(token_json).get("access_token", "")
        if not access_tok:
            return {}
        req = urllib.request.Request(
            "https://www.googleapis.com/drive/v3/about?fields=user(displayName,emailAddress)",
            headers={"Authorization": f"Bearer {access_tok}"},
        )
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            d = json.loads(resp.read().decode("utf-8", errors="replace"))
        u = d.get("user") or {}
        return {
            "display_name": str(u.get("displayName") or "").strip(),
            "email": str(u.get("emailAddress") or "").strip(),
        }
    except Exception:
        return {}


def _sanitize_folder_suffix(raw: str) -> str:
    cleaned = re.sub(r"[/\\:\x00]", "-", raw).strip().strip(".")
    return cleaned or "Secundaria"


class GDriveApplication(Adw.Application):
    """Aplicación/Demonio único multicuenta para Google Drive en Linux."""

    def __init__(
        self,
        start_hidden: bool = False,
        auto_reconnect: bool = False,
        open_add_wizard: bool = False,
    ):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.start_hidden = start_hidden
        self.auto_reconnect = auto_reconnect
        self.open_add_wizard = open_add_wizard

        self.settings = Settings.load()
        self.slots: dict[str, AccountSlot] = {}
        for acc in self.settings.accounts:
            self._create_slot_for_account(acc)

        self.ipc_server = IPCServer(self._handle_ipc_request)
        self.tray: TrayController | None = None
        self.window: GDriveWindow | None = None
        self._refresh_pending = False
        self._held = False

    def _create_slot_for_account(self, acc: AccountConfig) -> AccountSlot:
        eng = RcloneEngine(
            self.settings,
            acc,
            on_change=self._schedule_ui_refresh,
            on_auth_alert=self._on_auth_alert_from_thread,
            on_oauth_success=self._on_oauth_success_from_thread,
        )
        cm = CacheManager(
            self.settings,
            acc,
            eng,
            on_change=self._schedule_ui_refresh,
        )
        slot = AccountSlot(account=acc, engine=eng, cache_manager=cm)
        self.slots[acc.id] = slot
        bmark_label = "Google Drive" if acc.mount_dir.endswith("/Google Drive") else os.path.basename(acc.mount_dir)
        ensure_nautilus_bookmark(acc.mount_dir, bmark_label)
        self._apply_account_folder_icon(acc)
        return slot

    def _apply_account_folder_icon(self, acc: AccountConfig) -> None:
        icon_name = acc.folder_icon_name
        mount_dir = acc.mount_dir
        threading.Thread(
            target=lambda: subprocess.run(
                ["gio", "set", mount_dir, "metadata::custom-icon-name", icon_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ),
            daemon=True,
        ).start()

    def set_account_accent_color(self, account_id: str, color_key: str) -> None:
        if color_key not in ACCOUNT_PALETTE:
            return
        slot = self.slots.get(account_id)
        if not slot:
            return
        slot.account.accent_color = color_key
        self.settings.save()
        self._apply_account_folder_icon(slot.account)
        self._schedule_ui_refresh()

    def get_slot(self, account_id: str | None = None) -> AccountSlot | None:
        if account_id:
            if account_id in self.slots:
                return self.slots[account_id]
            for s in self.slots.values():
                if s.account.label.lower() == account_id.lower() or s.account.email.lower() == account_id.lower():
                    return s
        active = self.slots.get(self.settings.active_account_id)
        if active:
            return active
        return next(iter(self.slots.values()), None)

    def get_active_slot(self) -> AccountSlot | None:
        return self.get_slot()

    def select_active_account(self, account_id: str) -> None:
        if account_id in self.slots and self.settings.active_account_id != account_id:
            self.settings.active_account_id = account_id
            self.settings.save()
            self._schedule_ui_refresh()

    def find_slot_for_path(self, path: str) -> AccountSlot | None:
        if not path:
            return self.get_slot()
        norm_p = os.path.normpath(path)
        ordered = sorted(self.slots.values(), key=lambda s: len(s.account.mount_dir), reverse=True)
        for s in ordered:
            norm_m = os.path.normpath(s.account.mount_dir)
            if norm_p == norm_m or norm_p.startswith(norm_m + os.sep):
                return s
        return None

    # ------------------------------------------------------------------
    # Auto-configuración de escritorio en primer arranque y ciclo GLib
    # ------------------------------------------------------------------

    def _bootstrap_desktop_environment(self) -> None:
        """Activa automáticamente la extensión de bandeja de GNOME, el servicio systemd y rclone si faltase."""
        def _worker() -> None:
            # 1. Activar extensión AppIndicator en GNOME Shell si está instalada pero desactivada
            if shutil.which("gnome-extensions"):
                try:
                    res = subprocess.run(
                        ["gnome-extensions", "list"],
                        capture_output=True,
                        text=True,
                        timeout=4.0,
                        check=False,
                    )
                    installed_exts = set((res.stdout or "").splitlines())
                    for candidate in (
                        "appindicatorsupport@rgcjonas.gmail.com",
                        "ubuntu-appindicators@ubuntu.com",
                    ):
                        if candidate in installed_exts:
                            subprocess.run(
                                ["gnome-extensions", "enable", candidate],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=4.0,
                                check=False,
                            )
                            break
                except Exception:
                    pass

            # 2. Habilitar inicio automático systemd --user si existe la unidad instalada
            for unit_dir in (
                HOME / ".config" / "systemd" / "user",
                Path("/usr/lib/systemd/user"),
            ):
                if (unit_dir / "gdrive-desktop.service").is_file():
                    subprocess.run(
                        ["systemctl", "--user", "enable", "gdrive-desktop.service"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=4.0,
                        check=False,
                    )
                    break

            # 3. Descargar binario estático oficial de rclone si el sistema no dispone de él
            if not is_rclone_usable(self.settings.rclone_bin):
                try:
                    new_bin = install_static_rclone()
                    self.settings.rclone_bin = new_bin
                    self.settings.save()
                except Exception as exc:
                    print(f"[bootstrap] No se pudo auto-instalar rclone: {exc}")

        threading.Thread(target=_worker, name="desktop-bootstrap", daemon=True).start()

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self.hold()
        self._held = True

        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_unix_signal)

        self._bootstrap_desktop_environment()
        self.ipc_server.start()
        try:
            self.tray = TrayController(self)
        except Exception as exc:
            print(f"[app] No se pudo iniciar la bandeja: {exc}")

        self.write_unified_runtime_state()
        if self.settings.autostart_mount:
            for slot in self.slots.values():
                if slot.account.enabled:
                    slot.engine.start_mount()
                    slot.cache_manager.enqueue_all_pinned()

        GLib.timeout_add_seconds(2, self._periodic_tick)

        if self.auto_reconnect:
            GLib.idle_add(self.trigger_oauth_reconnect)

    def do_activate(self) -> None:
        # Si no hay ninguna cuenta aún en un equipo recién instalado, mostrar siempre la bienvenida
        if self.start_hidden and self.window is None and len(self.slots) > 0:
            self.start_hidden = False
            return
        self.start_hidden = False
        self.present_main_window(open_add_dialog=self.open_add_wizard)
        self.open_add_wizard = False

    def _ensure_gtk_ready(self) -> bool:
        if Gtk.is_initialized() and Gdk.Display.get_default() is not None:
            return True
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        if not os.environ.get("WAYLAND_DISPLAY"):
            w_sock = Path(runtime_dir) / "wayland-0"
            if w_sock.exists():
                os.environ["WAYLAND_DISPLAY"] = "wayland-0"
        if not os.environ.get("DISPLAY") and Path("/tmp/.X11-unix/X0").exists():
            os.environ["DISPLAY"] = ":0"
        ok = Gtk.init_check()
        if ok:
            Adw.init()
        return bool(ok and Gdk.Display.get_default() is not None)

    def present_main_window(self, open_add_dialog: bool = False) -> None:
        if not self._ensure_gtk_ready():
            return
        if self.window is None:
            win = GDriveWindow(self)
            win.connect("close-request", self._on_window_close_request)
            self.window = win
        else:
            self.window.sync_settings_inputs()
            self.window.refresh_all()
        self.window.present()
        if open_add_dialog and self.window:
            self.window.open_add_account_dialog()

    def _on_window_close_request(self, win: GDriveWindow) -> bool:
        self.window = None
        win.destroy()
        return True

    def _periodic_tick(self) -> bool:
        self.write_unified_runtime_state()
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
            self.write_unified_runtime_state()
            if self.tray:
                self.tray.refresh()
            if self.window and self.window.get_visible():
                self.window.refresh_all()
            return False

        GLib.idle_add(_do_refresh)

    def write_unified_runtime_state(self) -> None:
        mounts = [s.cache_manager.build_mount_state_dict() for s in self.slots.values()]
        primary = mounts[0] if mounts else {}
        payload = {
            "updated_at": time.time(),
            "mounts": mounts,
            # Claves de primer nivel por compatibilidad
            "mount_dir": primary.get("mount_dir", str(HOME / "Google Drive")),
            "state": primary.get("state", "STOPPED"),
            "vfs_dir": primary.get("vfs_dir", ""),
            "vfs_meta_dir": primary.get("vfs_meta_dir", ""),
            "pinned": primary.get("pinned", {}),
            "hydrating": primary.get("hydrating", []),
            "transferring": primary.get("transferring", []),
            "queued": primary.get("queued", []),
        }
        try:
            atomic_write_json(RUNTIME_STATE_FILE, payload)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Alta y Baja de Cuentas (Opción A: ~/Google Drive (Nombre))
    # ------------------------------------------------------------------

    def start_add_account_flow(
        self,
        alias: str,
        reuse_custom_client: bool,
        on_complete: Callable[[bool, str], None],
        custom_client_id: str = "",
        custom_client_secret: str = "",
    ) -> Callable[[], None]:
        """Inicia en segundo plano el flujo OAuth para añadir una cuenta y devuelve función de cancelación."""
        proc_holder: list[subprocess.Popen[str]] = []

        def _cancel() -> None:
            if proc_holder and proc_holder[0].poll() is None:
                try:
                    proc_holder[0].terminate()
                except OSError:
                    pass

        def _worker() -> None:
            if not is_rclone_usable(self.settings.rclone_bin):
                try:
                    self.settings.rclone_bin = install_static_rclone()
                    self.settings.save()
                except Exception as exc:
                    on_complete(False, f"No se pudo descargar rclone automáticamente: {exc}")
                    return

            cid, csec = (custom_client_id.strip(), custom_client_secret.strip())
            if cid and csec:
                save_app_oauth_credentials(cid, csec)
            elif reuse_custom_client:
                cid, csec = get_shared_custom_oauth_credentials(self.settings.rclone_config)

            ok, result = run_rclone_oauth_flow(
                rclone_bin=self.settings.rclone_bin,
                client_id=cid,
                client_secret=csec,
                scope="drive",
                on_auth_url=self.open_uri,
                on_proc_created=lambda p: proc_holder.append(p),
            )
            if not ok:
                on_complete(False, result)
                return

            prof = _fetch_profile_with_token_json(result)
            email = prof.get("email", "")
            disp_name = prof.get("display_name", "")

            if email:
                for existing_slot in self.slots.values():
                    if existing_slot.account.email and existing_slot.account.email.lower() == email.lower():
                        update_rclone_remote_keys(
                            self.settings.rclone_config,
                            existing_slot.account.remote_name,
                            {"token": result},
                        )
                        existing_slot.engine.restart_mount()
                        GLib.idle_add(self.select_active_account, existing_slot.account.id)
                        on_complete(True, f"Sesión renovada para la cuenta existente ({email})")
                        return

            is_first_account = len(self.slots) == 0
            existing_mounts = {os.path.normpath(a.mount_dir) for a in self.settings.accounts}
            existing_remotes = set(list_rclone_drive_remotes(self.settings.rclone_config)) | set(self.slots.keys())

            if is_first_account and not alias.strip():
                chosen_label = "Principal"
                mount_candidate = HOME / "Google Drive"
                remote_name = "gdrive" if "gdrive" not in existing_remotes else slugify_remote_name("principal", existing_remotes)
            else:
                chosen_label = alias.strip() or (email.split("@")[0] if email else disp_name) or "Principal"
                folder_tag = _sanitize_folder_suffix(alias.strip() or email or disp_name or chosen_label)
                base_mount = HOME / f"Google Drive ({folder_tag})"
                mount_candidate = base_mount
                n = 2
                while os.path.normpath(str(mount_candidate)) in existing_mounts:
                    mount_candidate = HOME / f"Google Drive ({folder_tag} {n})"
                    n += 1
                remote_name = slugify_remote_name(chosen_label, existing_remotes)

            kv: dict[str, str] = {
                "type": "drive",
                "scope": "drive",
                "token": result,
            }
            if cid and csec:
                kv["client_id"] = cid
                kv["client_secret"] = csec

            update_rclone_remote_keys(self.settings.rclone_config, remote_name, kv)

            next_color = pick_next_accent_color([a.color_key for a in self.settings.accounts])
            new_acc = AccountConfig(
                id=remote_name,
                label=chosen_label,
                remote_name=remote_name,
                mount_dir=str(mount_candidate),
                email=email,
                display_name=disp_name,
                vfs_cache_max_size="50G",
                bwlimit="",
                accent_color=next_color,
                enabled=True,
            )

            def _register_on_main() -> bool:
                self.settings.accounts.append(new_acc)
                self.settings.active_account_id = new_acc.id
                self.settings.save()
                slot = self._create_slot_for_account(new_acc)
                slot.engine.start_mount()
                self._schedule_ui_refresh()
                if self.window:
                    self.window.sync_settings_inputs()
                    self.window.refresh_all()
                self.send_desktop_notification(
                    "Cuenta conectada",
                    f"{new_acc.display_title} montada en {new_acc.mount_dir}",
                )
                return False

            GLib.idle_add(_register_on_main)
            on_complete(True, f"Cuenta «{new_acc.display_title}» lista en {mount_candidate.name}")

        threading.Thread(target=_worker, name="add-account-oauth", daemon=True).start()
        return _cancel

    def remove_account(self, account_id: str) -> tuple[bool, str]:
        if len(self.slots) <= 1:
            return False, "No se puede eliminar la única cuenta configurada."
        if account_id == "gdrive":
            return False, "La cuenta principal original no se puede desvincular desde aquí."

        slot = self.slots.get(account_id)
        if not slot:
            return False, "Cuenta no encontrada."

        acc = slot.account
        slot.cache_manager.shutdown()
        slot.engine.shutdown()

        del self.slots[account_id]
        self.settings.accounts = [a for a in self.settings.accounts if a.id != account_id]
        if self.settings.active_account_id == account_id and self.settings.accounts:
            self.settings.active_account_id = self.settings.accounts[0].id
        self.settings.save()

        delete_rclone_remote(self.settings.rclone_config, acc.remote_name)
        remove_nautilus_bookmark(acc.mount_dir)
        pf = pins_file_for_account(account_id)
        if pf.is_file():
            try:
                pf.unlink()
            except OSError:
                pass

        # Eliminar el directorio punto de montaje solo si ha quedado completamente vacío
        mp = Path(acc.mount_dir)
        if mp.is_dir():
            try:
                mp.rmdir()
            except OSError:
                pass

        self.write_unified_runtime_state()
        self._schedule_ui_refresh()
        return True, f"Cuenta «{acc.display_title}» desvinculada."

    # ------------------------------------------------------------------
    # Acciones globales y por cuenta
    # ------------------------------------------------------------------

    def _launch_with_window_focus(self, uri: str, parent_win: Gtk.Window | None) -> None:
        display = parent_win.get_display() if parent_win else Gdk.Display.get_default()
        ctx = display.get_app_launch_context() if display else None
        if ctx:
            ctx.set_timestamp(Gdk.CURRENT_TIME)
        try:
            Gio.AppInfo.launch_default_for_uri(uri, ctx)
        except Exception:
            subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def open_uri(self, uri: str) -> None:
        def _launch() -> bool:
            if not self._ensure_gtk_ready():
                self._launch_with_window_focus(uri, None)
                return False

            # 1. Si nuestra ventana o diálogo ya tiene el foco en Wayland, transferir el token directamente
            active_win = self.get_active_window()
            if active_win is None and self.window and self.window.get_visible():
                active_win = self.window

            if active_win is not None and active_win.is_active():
                self._launch_with_window_focus(uri, active_win)
                return False

            # 2. Si se invocó desde la bandeja superior sin ventana activa, crear una ventana puente 1x1
            #    para adquirir foco real de Wayland y emitir un XDG_ACTIVATION_TOKEN válido hacia Chrome/Nautilus
            try:
                bridge = Gtk.Window(application=self)
                bridge.set_default_size(1, 1)
                bridge.set_decorated(False)
                bridge.set_resizable(False)
                fired = False

                def _fire_once() -> bool:
                    nonlocal fired
                    if fired:
                        return False
                    fired = True
                    self._launch_with_window_focus(uri, bridge)
                    GLib.timeout_add(180, lambda: (bridge.destroy(), False)[1])
                    return False

                def _on_active_notify(w: Gtk.Window, _pspec: Any) -> None:
                    if w.is_active():
                        _fire_once()

                bridge.connect("notify::is-active", _on_active_notify)
                bridge.present()
                GLib.timeout_add(160, _fire_once)
            except Exception:
                self._launch_with_window_focus(uri, None)
            return False

        GLib.idle_add(_launch)

    def open_mount_folder(self, account_id: str | None = None) -> None:
        slot = self.get_slot(account_id)
        if not slot:
            return
        os.makedirs(slot.account.mount_dir, exist_ok=True)
        uri = Gio.File.new_for_path(slot.account.mount_dir).get_uri()
        self.open_uri(uri)

    def copy_text_to_clipboard(self, text: str) -> None:
        def _copy() -> bool:
            display = Gdk.Display.get_default()
            if display:
                display.get_clipboard().set(text)
            if shutil.which("wl-copy"):
                subprocess.Popen(["wl-copy", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return False

        GLib.idle_add(_copy)

    def trigger_oauth_reconnect(self, account_id: str | None = None) -> None:
        slot = self.get_slot(account_id)
        if slot:
            slot.engine.start_oauth_reconnect(open_browser=self.open_uri)

    def pause_account(self, account_id: str | None = None) -> None:
        slot = self.get_slot(account_id)
        if slot:
            slot.cache_manager.set_paused(True)
            threading.Thread(target=slot.engine.pause_sync, daemon=True).start()

    def resume_account(self, account_id: str | None = None) -> None:
        slot = self.get_slot(account_id)
        if slot:
            slot.cache_manager.set_paused(False)
            threading.Thread(target=slot.engine.resume_sync, daemon=True).start()

    def refresh_remote(self, account_id: str | None = None, rel_path: str = "") -> None:
        slot = self.get_slot(account_id)
        if not slot:
            return

        def _bg() -> None:
            try:
                slot.engine.refresh_directory(rel_path)
            except Exception:
                pass

        threading.Thread(target=_bg, daemon=True).start()

    def _on_unix_signal(self) -> bool:
        self.quit_daemon()
        return GLib.SOURCE_REMOVE

    def quit_daemon(self) -> None:
        self.ipc_server.stop()
        for slot in list(self.slots.values()):
            slot.cache_manager.shutdown()
            slot.engine.shutdown()
        if self._held:
            self._held = False
            self.release()
        self.quit()

    # ------------------------------------------------------------------
    # Notificaciones de escritorio
    # ------------------------------------------------------------------

    def send_desktop_notification(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        oauth_account_id: str | None = None,
    ) -> None:
        if not self.settings.notifications_enabled:
            return

        def _notify_worker() -> None:
            cmd = [
                "notify-send",
                "-a",
                "Google Drive",
                "-i",
                "google-drive",
                "-u",
                urgency,
            ]
            if oauth_account_id:
                cmd.extend(["-A", "reconnect=Reconectar cuenta", "-A", "panel=Abrir panel"])
            cmd.extend([title, body])
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
                chosen = (res.stdout or "").strip()
                if chosen == "reconnect" and oauth_account_id:
                    GLib.idle_add(self.select_active_account, oauth_account_id)
                    GLib.idle_add(self.present_main_window)
                    GLib.idle_add(self.trigger_oauth_reconnect, oauth_account_id)
                elif chosen == "panel":
                    if oauth_account_id:
                        GLib.idle_add(self.select_active_account, oauth_account_id)
                    GLib.idle_add(self.present_main_window)
            except Exception:
                pass

        threading.Thread(target=_notify_worker, daemon=True).start()

    def _on_auth_alert_from_thread(self, engine: RcloneEngine, message: str) -> None:
        self.send_desktop_notification(
            f"Sesión caducada ({engine.account.short_title})",
            message,
            urgency="critical",
            oauth_account_id=engine.account.id,
        )

    def _on_oauth_success_from_thread(self, engine: RcloneEngine) -> None:
        self.send_desktop_notification(
            f"Conectado ({engine.account.short_title})",
            f"Unidad montada en {engine.account.mount_dir}.",
            urgency="normal",
        )
        if self.window:
            GLib.idle_add(self.window.show_toast, f"¡Cuenta «{engine.account.short_title}» conectada!")

    # ------------------------------------------------------------------
    # Despachador IPC multicuenta
    # ------------------------------------------------------------------

    def _handle_ipc_request(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = req.get("cmd", "")
        req_acc = req.get("account")

        if cmd == "status":
            accounts_out = []
            for s in self.slots.values():
                used_b, cache_files = s.cache_manager.get_effective_cache_usage()
                accounts_out.append(
                    {
                        "id": s.account.id,
                        "label": s.account.short_title,
                        "email": s.account.email,
                        "remote": s.account.remote_name,
                        "mount_dir": s.account.mount_dir,
                        "state": s.engine.state,
                        "error": s.engine.error_message,
                        "speed": format_speed((s.engine.stats or {}).get("speed", 0)),
                        "cache_used": format_bytes(used_b),
                        "cache_files": cache_files,
                        "pinned_count": len(s.cache_manager.pinned),
                        "quota": {
                            "used": format_bytes((s.engine.quota or {}).get("used")),
                            "total": format_bytes((s.engine.quota or {}).get("total")),
                        },
                    }
                )
            return {
                "ok": True,
                "active_account": self.settings.active_account_id,
                "accounts": accounts_out,
            }

        if cmd == "open_ui":
            if req_acc:
                GLib.idle_add(self.select_active_account, req_acc)
            GLib.idle_add(self.present_main_window, False)
            return {"ok": True}

        if cmd == "open_folder":
            slot = self.get_slot(req_acc)
            if slot:
                GLib.idle_add(self.open_mount_folder, slot.account.id)
            else:
                GLib.idle_add(self.present_main_window, False)
            return {"ok": True}

        if cmd == "add_account":
            GLib.idle_add(self.present_main_window, len(self.slots) > 0)
            return {"ok": True}

        if cmd == "reconnect":
            slot = self.get_slot(req_acc)
            if slot:
                GLib.idle_add(self.select_active_account, slot.account.id)
                GLib.idle_add(self.present_main_window, False)
                GLib.idle_add(self.trigger_oauth_reconnect, slot.account.id)
            else:
                GLib.idle_add(self.present_main_window, False)
            return {"ok": True}

        if cmd == "pin":
            paths = req.get("paths") or []
            grouped: dict[str, list[str]] = {}
            for p in paths:
                s = self.find_slot_for_path(p)
                if s:
                    grouped.setdefault(s.account.id, []).append(p)
            added_all: list[str] = []
            for aid, ps in grouped.items():
                added_all.extend(self.slots[aid].cache_manager.pin_paths(ps))
            if added_all:
                self.send_desktop_notification(
                    "Disponible sin conexión",
                    f"Descargando copia local para {len(added_all)} elemento(s).",
                )
            return {"ok": True, "pinned": added_all}

        if cmd == "evict":
            paths = req.get("paths") or []
            grouped_ev: dict[str, list[str]] = {}
            for p in paths:
                s = self.find_slot_for_path(p)
                if s:
                    grouped_ev.setdefault(s.account.id, []).append(p)
            msgs: list[str] = []
            all_ok = True
            for aid, ps in grouped_ev.items():
                ok, msg = self.slots[aid].cache_manager.evict_paths(ps)
                all_ok = all_ok and ok
                msgs.append(msg)
            summary = " · ".join(msgs) if msgs else "Ruta fuera de Google Drive."
            self.send_desktop_notification("Espacio local", summary)
            return {"ok": all_ok, "message": summary}

        if cmd in ("open_web", "resolve_web_url"):
            raw_path = req.get("path", "")
            slot = self.find_slot_for_path(raw_path) or self.get_slot(req_acc)
            if not slot:
                return {"ok": False, "error": "Cuenta no encontrada."}
            rel = self._to_rel(raw_path, slot.account.mount_dir)
            try:
                url = (
                    slot.engine.get_drive_web_url(rel)
                    if slot.engine.state in (STATE_MOUNTED, STATE_SYNCING)
                    else "https://drive.google.com/drive/my-drive"
                )
                if cmd == "open_web":
                    self.open_uri(url)
                return {"ok": True, "url": url}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if cmd == "copy_link":
            raw_path = req.get("path", "")
            slot = self.find_slot_for_path(raw_path) or self.get_slot(req_acc)
            if not slot:
                return {"ok": False, "error": "Ruta fuera de Google Drive."}
            rel = self._to_rel(raw_path, slot.account.mount_dir)
            try:
                url = slot.engine.get_public_share_link(rel)
                self.copy_text_to_clipboard(url)
                self.send_desktop_notification("Enlace copiado", url)
                return {"ok": True, "url": url}
            except Exception as exc:
                self.send_desktop_notification("Error al crear enlace", str(exc))
                return {"ok": False, "error": str(exc)}

        if cmd == "refresh":
            raw_path = req.get("path", "")
            slot = self.find_slot_for_path(raw_path) or self.get_slot(req_acc)
            if slot:
                rel = self._to_rel(raw_path, slot.account.mount_dir)
                self.refresh_remote(slot.account.id, rel)
            return {"ok": True}

        if cmd == "pause":
            if req_acc:
                self.pause_account(req_acc)
            else:
                for aid in self.slots:
                    self.pause_account(aid)
            return {"ok": True}

        if cmd == "resume":
            if req_acc:
                self.resume_account(req_acc)
            else:
                for aid in self.slots:
                    self.resume_account(aid)
            return {"ok": True}

        if cmd == "quit":
            GLib.idle_add(self.quit_daemon)
            return {"ok": True}

        return {"ok": False, "error": f"Comando desconocido: {cmd}"}

    @staticmethod
    def _to_rel(path: str, mount_dir: str) -> str:
        if not path:
            return ""
        norm_p = os.path.normpath(path)
        norm_m = os.path.normpath(mount_dir)
        if norm_p == norm_m:
            return ""
        if norm_p.startswith(norm_m + os.sep):
            return norm_p[len(norm_m) + 1 :]
        return path.strip("/")
