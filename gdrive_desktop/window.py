"""Ventana principal multicuenta GTK4 + Libadwaita para Google Drive para Linux."""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING, Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .config import HOME, format_bytes, format_eta, format_speed, get_shared_custom_oauth_credentials
from .rclone_engine import (
    STATE_AUTH_IN_PROGRESS,
    STATE_AUTH_REQUIRED,
    STATE_ERROR,
    STATE_MOUNTED,
    STATE_PAUSED,
    STATE_STARTING,
    STATE_STOPPED,
    STATE_SYNCING,
)

if TYPE_CHECKING:
    from .app import AccountSlot, GDriveApplication


APP_CSS = """
.status-pill {
    padding: 4px 10px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 0.82rem;
}
.pill-ok {
    background-color: alpha(@success_color, 0.18);
    color: @success_color;
}
.pill-sync {
    background-color: alpha(@accent_color, 0.18);
    color: @accent_color;
}
.pill-warn {
    background-color: alpha(@warning_color, 0.20);
    color: @warning_color;
}
.pill-err {
    background-color: alpha(@error_color, 0.20);
    color: @error_color;
}
.log-view {
    font-family: monospace;
    font-size: 0.84rem;
    padding: 10px;
}
.account-btn-box {
    padding: 0 4px;
}
"""

CACHE_SIZE_OPTIONS = ["10G", "25G", "50G", "100G", "200G"]


def _parse_size_to_bytes(spec: str) -> int:
    s = (spec or "50G").strip().upper()
    mult = 1
    if s.endswith("T"):
        mult = 1024**4
        s = s[:-1]
    elif s.endswith("G"):
        mult = 1024**3
        s = s[:-1]
    elif s.endswith("M"):
        mult = 1024**2
        s = s[:-1]
    elif s.endswith("K"):
        mult = 1024
        s = s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return 50 * (1024**3)


class AddAccountDialog(Adw.Window):
    """Asistente modal para vincular una nueva cuenta de Google Drive en ~/Google Drive (Alias)."""

    def __init__(self, parent: "GDriveWindow", app: "GDriveApplication"):
        super().__init__(transient_for=parent, modal=True, title="Añadir cuenta de Google Drive")
        self.parent_win = parent
        self.app_ref = app
        self.set_default_size(480, 390)
        self._cancel_cb = None

        tb = Adw.ToolbarView()
        self.set_content(tb)
        hb = Adw.HeaderBar()
        tb.add_top_bar(hb)

        page = Adw.PreferencesPage()
        tb.set_content(page)

        grp = Adw.PreferencesGroup(
            title="Nueva unidad de Google Drive",
            description="Se montará en paralelo con tu cuenta actual sin interferir con ella.",
        )

        self.entry_alias = Adw.EntryRow(title="Nombre / Etiqueta (ej. Trabajo, UOC — opcional)")
        self.entry_alias.connect("changed", self._update_preview)
        grp.add(self.entry_alias)

        self.row_preview = Adw.ActionRow(
            title="Carpeta de montaje",
            subtitle=GLib.markup_escape_text(f"{HOME}/Google Drive (correo de la cuenta)"),
        )
        self.row_preview.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
        grp.add(self.row_preview)

        cid, _ = get_shared_custom_oauth_credentials(app.settings.rclone_config)
        self.switch_reuse_client = Adw.SwitchRow(
            title="Reutilizar mi Client ID propio de Google Cloud",
            subtitle="Recomendado: evita configurar otro proyecto en Google Cloud Console",
        )
        self.switch_reuse_client.set_active(bool(cid))
        self.switch_reuse_client.set_sensitive(bool(cid))
        grp.add(self.switch_reuse_client)

        self.row_action = Adw.ActionRow(
            title="Autorización OAuth en el navegador",
            subtitle="Se abrirá el navegador para elegir la cuenta de Google",
        )
        self.spinner = Gtk.Spinner()
        self.spinner.set_valign(Gtk.Align.CENTER)
        self.row_action.add_prefix(self.spinner)

        self.btn_start = Gtk.Button(label="Conectar con Google")
        self.btn_start.add_css_class("suggested-action")
        self.btn_start.set_valign(Gtk.Align.CENTER)
        self.btn_start.connect("clicked", self._on_start_clicked)
        self.row_action.add_suffix(self.btn_start)

        grp.add(self.row_action)
        page.add(grp)

        self.connect("close-request", self._on_close_req)

    def _update_preview(self, _entry: Adw.EntryRow) -> None:
        alias = self.entry_alias.get_text().strip()
        suffix = alias if alias else "correo de la cuenta"
        self.row_preview.set_subtitle(GLib.markup_escape_text(f"{HOME}/Google Drive ({suffix})"))

    def _on_start_clicked(self, _btn: Gtk.Button) -> None:
        alias = self.entry_alias.get_text().strip()
        reuse = self.switch_reuse_client.get_active()
        self.entry_alias.set_sensitive(False)
        self.switch_reuse_client.set_sensitive(False)
        self.btn_start.set_sensitive(False)
        self.btn_start.set_label("Autorizando…")
        self.spinner.start()
        self.row_action.set_subtitle("Completa el inicio de sesión en la pestaña del navegador…")

        def _done(ok: bool, msg: str) -> None:
            self.spinner.stop()
            if ok:
                self.parent_win.show_toast(msg)
                self.destroy()
            else:
                self.entry_alias.set_sensitive(True)
                self.btn_start.set_sensitive(True)
                self.btn_start.set_label("Reintentar con Google")
                self.row_action.set_subtitle(msg)

        self._cancel_cb = self.app_ref.start_add_account_flow(
            alias=alias,
            reuse_custom_client=reuse,
            on_complete=lambda ok, m: GLib.idle_add(_done, ok, m),
        )

    def _on_close_req(self, _win: Gtk.Window) -> bool:
        if self._cancel_cb:
            self._cancel_cb()
        return False


class GDriveWindow(Adw.ApplicationWindow):
    """Panel de control multicuenta estilo Google Drive for Desktop."""

    def __init__(self, app: "GDriveApplication"):
        super().__init__(application=app, title="Google Drive")
        self.app_ref = app
        self.set_default_size(800, 660)
        self.set_size_request(560, 480)
        self.set_icon_name("io.github.maec.GoogleDriveLinux")

        self._install_css()
        self._dynamic_transfer_rows: list[Gtk.Widget] = []
        self._dynamic_recent_rows: list[Gtk.Widget] = []
        self._dynamic_pin_rows: list[Gtk.Widget] = []
        self._dynamic_account_rows: list[Gtk.Widget] = []
        self._updating_controls: bool = False

        self._build_ui()
        self.sync_settings_inputs()
        self.refresh_all()

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)

    def open_add_account_dialog(self) -> None:
        dlg = AddAccountDialog(self, self.app_ref)
        dlg.present()

    # ------------------------------------------------------------------
    # Construcción de la interfaz
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self.toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        self.view_stack = Adw.ViewStack()

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        # Selector rápido de cuenta en la cabecera (estilo Drive for Windows)
        self.account_popover = Gtk.Popover()
        self.account_popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.account_popover_box.set_margin_top(6)
        self.account_popover_box.set_margin_bottom(6)
        self.account_popover_box.set_margin_start(6)
        self.account_popover_box.set_margin_end(6)
        self.account_popover.set_child(self.account_popover_box)

        self.account_menu_btn = Gtk.MenuButton(popover=self.account_popover)
        self.account_menu_btn.set_tooltip_text("Cambiar de cuenta de Google o añadir una nueva")
        acc_btn_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        acc_btn_inner.add_css_class("account-btn-box")
        acc_btn_inner.append(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
        self.lbl_header_account = Gtk.Label(label="Principal")
        acc_btn_inner.append(self.lbl_header_account)
        acc_btn_inner.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        self.account_menu_btn.set_child(acc_btn_inner)
        header.pack_start(self.account_menu_btn)

        btn_open_folder = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Abrir carpeta de esta cuenta en Nautilus")
        btn_open_folder.connect("clicked", lambda _b: self.app_ref.open_mount_folder())
        header.pack_start(btn_open_folder)

        btn_refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Buscar cambios remotos en esta cuenta")
        btn_refresh.connect("clicked", lambda _b: self._on_refresh_clicked())
        header.pack_end(btn_refresh)

        toolbar_view.add_top_bar(header)

        self.auth_banner = Adw.Banner()
        self.auth_banner.set_revealed(False)
        self.auth_banner.connect("button-clicked", self._on_banner_action)
        toolbar_view.add_top_bar(self.auth_banner)

        toolbar_view.set_content(self.view_stack)

        self.view_stack.add_titled_with_icon(
            self._build_activity_page(), "activity", "Actividad", "network-transmit-receive-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_offline_page(), "offline", "Sin conexión", "starred-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_account_page(), "account", "Cuentas", "drive-harddisk-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_settings_page(), "settings", "Ajustes", "emblem-system-symbolic"
        )

    def _build_activity_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        grp_status = Adw.PreferencesGroup(title="Estado de la cuenta seleccionada")
        self.row_status = Adw.ActionRow(title="Comprobando estado…", subtitle="")
        self.status_icon = Gtk.Image.new_from_icon_name("io.github.maec.GoogleDriveLinux")
        self.status_icon.set_pixel_size(32)
        self.row_status.add_prefix(self.status_icon)

        self.lbl_pill = Gtk.Label(label="Iniciando")
        self.lbl_pill.set_valign(Gtk.Align.CENTER)
        self.lbl_pill.add_css_class("status-pill")
        self.lbl_pill.add_css_class("pill-sync")
        self.row_status.add_suffix(self.lbl_pill)

        self.btn_toggle_pause = Gtk.Button(label="Pausar")
        self.btn_toggle_pause.set_valign(Gtk.Align.CENTER)
        self.btn_toggle_pause.connect("clicked", self._on_toggle_pause_clicked)
        self.row_status.add_suffix(self.btn_toggle_pause)
        grp_status.add(self.row_status)

        self.row_metrics = Adw.ActionRow(
            title="Velocidad actual: 0 B/s",
            subtitle="0 transferencias activas · 0 en cola de subida",
        )
        self.row_metrics.add_prefix(Gtk.Image.new_from_icon_name("network-workgroup-symbolic"))
        btn_web = Gtk.Button(label="Abrir Drive Web")
        btn_web.set_valign(Gtk.Align.CENTER)
        btn_web.connect("clicked", lambda _b: self.app_ref.open_uri("https://drive.google.com/drive/my-drive"))
        self.row_metrics.add_suffix(btn_web)
        grp_status.add(self.row_metrics)

        page.add(grp_status)

        self.grp_transfers = Adw.PreferencesGroup(
            title="Transferencias en curso",
            description="Subidas, descargas y descargas sin conexión activas en esta cuenta",
        )
        self.row_no_transfers = Adw.ActionRow(
            title="Todo está al día",
            subtitle="No hay archivos sincronizándose en este momento",
        )
        self.row_no_transfers.add_prefix(Gtk.Image.new_from_icon_name("emblem-ok-symbolic"))
        self.grp_transfers.add(self.row_no_transfers)
        page.add(self.grp_transfers)

        self.grp_recent = Adw.PreferencesGroup(
            title="Actividad reciente",
            description="Últimos archivos transferidos en esta cuenta",
        )
        self.row_no_recent = Adw.ActionRow(
            title="Sin actividad reciente todavía",
            subtitle="Los archivos que abras, edites o subas aparecerán aquí",
        )
        self.grp_recent.add(self.row_no_recent)
        page.add(self.grp_recent)

        return page

    def _build_offline_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        grp_cache = Adw.PreferencesGroup(
            title="Espacio en caché local (VFS)",
            description="Caché local en disco correspondiente a la cuenta seleccionada",
        )
        self.row_cache_usage = Adw.ActionRow(title="Calculando caché…", subtitle="")
        self.row_cache_usage.add_prefix(Gtk.Image.new_from_icon_name("drive-harddisk-solidstate-symbolic"))
        btn_clear_cache = Gtk.Button(label="Liberar no fijados")
        btn_clear_cache.set_valign(Gtk.Align.CENTER)
        btn_clear_cache.connect("clicked", self._on_clear_cache_clicked)
        self.row_cache_usage.add_suffix(btn_clear_cache)
        grp_cache.add(self.row_cache_usage)

        bar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bar_box.set_margin_top(8)
        bar_box.set_margin_bottom(8)
        bar_box.set_margin_start(12)
        bar_box.set_margin_end(12)
        self.cache_bar = Gtk.LevelBar()
        self.cache_bar.set_min_value(0.0)
        self.cache_bar.set_max_value(1.0)
        bar_box.append(self.cache_bar)

        row_bar_wrap = Adw.PreferencesRow()
        row_bar_wrap.set_child(bar_box)
        grp_cache.add(row_bar_wrap)
        page.add(grp_cache)

        self.grp_pins = Adw.PreferencesGroup(
            title="Disponibles sin conexión (Fijados)",
            description="También puedes fijar o liberar archivos con clic derecho → Google Drive en Nautilus",
        )
        header_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_pin_file = Gtk.Button(label="Fijar archivo…")
        btn_pin_file.connect("clicked", lambda _b: self._pick_to_pin(folder=False))
        btn_pin_dir = Gtk.Button(label="Fijar carpeta…")
        btn_pin_dir.connect("clicked", lambda _b: self._pick_to_pin(folder=True))
        header_btns.append(btn_pin_file)
        header_btns.append(btn_pin_dir)
        self.grp_pins.set_header_suffix(header_btns)

        self.row_no_pins = Adw.ActionRow(
            title="Ningún elemento fijado en esta cuenta",
            subtitle="Fija carpetas o documentos clave para tenerlos siempre disponibles sin internet",
        )
        self.row_no_pins.add_prefix(Gtk.Image.new_from_icon_name("starred-symbolic"))
        self.grp_pins.add(self.row_no_pins)
        page.add(self.grp_pins)

        return page

    def _build_account_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        # Lista multicuenta
        self.grp_accounts_list = Adw.PreferencesGroup(
            title="Cuentas vinculadas en este equipo",
            description="Cada cuenta se monta de forma simultánea en su propia carpeta ~/Google Drive (Nombre)",
        )
        btn_add_acc = Gtk.Button(label="➕ Añadir cuenta…")
        btn_add_acc.add_css_class("suggested-action")
        btn_add_acc.connect("clicked", lambda _b: self.open_add_account_dialog())
        self.grp_accounts_list.set_header_suffix(btn_add_acc)
        page.add(self.grp_accounts_list)

        # Cuota de la cuenta activa
        self.grp_quota = Adw.PreferencesGroup(title="Almacenamiento de la cuenta seleccionada")
        self.row_quota = Adw.ActionRow(title="Consultando cuota…", subtitle="")
        self.row_quota.add_prefix(Gtk.Image.new_from_icon_name("drive-multidisk-symbolic"))
        self.grp_quota.add(self.row_quota)

        qbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        qbox.set_margin_top(8)
        qbox.set_margin_bottom(8)
        qbox.set_margin_start(12)
        qbox.set_margin_end(12)
        self.quota_bar = Gtk.LevelBar()
        self.quota_bar.set_min_value(0.0)
        self.quota_bar.set_max_value(1.0)
        qbox.append(self.quota_bar)
        qwrap = Adw.PreferencesRow()
        qwrap.set_child(qbox)
        self.grp_quota.add(qwrap)
        page.add(self.grp_quota)

        # Detalle OAuth de la cuenta activa
        grp_oauth = Adw.PreferencesGroup(title="Sesión OAuth de la cuenta seleccionada")
        self.row_remote = Adw.ActionRow(title="", subtitle="")
        self.row_remote.add_prefix(Gtk.Image.new_from_icon_name("dialog-password-symbolic"))
        self.btn_reconnect = Gtk.Button(label="Reconectar con Google")
        self.btn_reconnect.set_valign(Gtk.Align.CENTER)
        self.btn_reconnect.connect("clicked", lambda _b: self._on_reconnect_clicked())
        self.row_remote.add_suffix(self.btn_reconnect)
        grp_oauth.add(self.row_remote)

        self.row_token_meta = Adw.ActionRow(title="Estado del token", subtitle="Verificando…")
        self.row_token_meta.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        self.btn_cancel_oauth = Gtk.Button(label="Cancelar")
        self.btn_cancel_oauth.set_valign(Gtk.Align.CENTER)
        self.btn_cancel_oauth.set_visible(False)
        self.btn_cancel_oauth.connect("clicked", lambda _b: self._active_slot().engine.cancel_oauth_reconnect())
        self.row_token_meta.add_suffix(self.btn_cancel_oauth)
        grp_oauth.add(self.row_token_meta)

        page.add(grp_oauth)
        return page

    def _build_settings_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        grp_cfg = Adw.PreferencesGroup(title="Preferencias de la cuenta seleccionada y globales")

        model_sizes = Gtk.StringList.new(CACHE_SIZE_OPTIONS)
        self.combo_cache_max = Adw.ComboRow(
            title="Tamaño máximo de caché local (esta cuenta)",
            subtitle="Espacio máximo usado antes de descartar bloques antiguos no fijados",
            model=model_sizes,
        )
        grp_cfg.add(self.combo_cache_max)

        self.entry_bwlimit = Adw.EntryRow(title="Límite de ancho de banda de esta cuenta (ej. 10M o vacío)")
        grp_cfg.add(self.entry_bwlimit)

        self.switch_notif = Adw.SwitchRow(
            title="Notificaciones de escritorio (global)",
            subtitle="Avisar cuando caduque alguna sesión OAuth o se completen acciones",
        )
        grp_cfg.add(self.switch_notif)

        row_save = Adw.ActionRow(
            title="Aplicar cambios",
            subtitle="Guarda las preferencias y actualiza el motor de esta cuenta",
        )
        btn_save = Gtk.Button(label="Guardar y aplicar")
        btn_save.add_css_class("suggested-action")
        btn_save.set_valign(Gtk.Align.CENTER)
        btn_save.connect("clicked", self._on_save_settings)
        row_save.add_suffix(btn_save)
        grp_cfg.add(row_save)
        page.add(grp_cfg)

        grp_logs = Adw.PreferencesGroup(title="Registro en vivo de la cuenta seleccionada")
        btn_copy_logs = Gtk.Button(label="Copiar registro")
        btn_copy_logs.connect("clicked", self._on_copy_logs)
        grp_logs.set_header_suffix(btn_copy_logs)

        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(170)
        scroller.set_has_frame(True)
        self.log_buffer = Gtk.TextBuffer()
        log_view = Gtk.TextView(buffer=self.log_buffer)
        log_view.set_editable(False)
        log_view.set_monospace(True)
        log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        log_view.add_css_class("log-view")
        scroller.set_child(log_view)

        log_row = Adw.PreferencesRow()
        log_row.set_child(scroller)
        grp_logs.add(log_row)
        page.add(grp_logs)

        return page

    # ------------------------------------------------------------------
    # Sincronización de UI con la cuenta activa
    # ------------------------------------------------------------------

    def _active_slot(self) -> "AccountSlot":
        return self.app_ref.get_active_slot()

    def sync_settings_inputs(self) -> None:
        slot = self._active_slot()
        self._updating_controls = True
        try:
            cur_sz = slot.account.vfs_cache_max_size
            idx = CACHE_SIZE_OPTIONS.index(cur_sz) if cur_sz in CACHE_SIZE_OPTIONS else 2
            self.combo_cache_max.set_selected(idx)
            self.entry_bwlimit.set_text(slot.account.bwlimit or "")
            self.switch_notif.set_active(bool(self.app_ref.settings.notifications_enabled))
        finally:
            self._updating_controls = False

    def _rebuild_header_account_popover(self) -> None:
        child = self.account_popover_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.account_popover_box.remove(child)
            child = nxt

        active_id = self.app_ref.settings.active_account_id
        for slot in self.app_ref.slots.values():
            acc = slot.account
            st = slot.engine.state
            dot = "🟢" if st in (STATE_MOUNTED, STATE_SYNCING) else ("🔴" if st in (STATE_AUTH_REQUIRED, STATE_ERROR) else "⚪")
            mark = " ✓" if acc.id == active_id else ""
            btn = Gtk.Button()
            btn.add_css_class("flat")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl_top = Gtk.Label(label=f"{dot} {acc.short_title}{mark}", xalign=0.0)
            box.append(lbl_top)
            if acc.email:
                lbl_sub = Gtk.Label(label=acc.email, xalign=0.0)
                lbl_sub.add_css_class("dim-label")
                lbl_sub.add_css_class("caption")
                box.append(lbl_sub)
            btn.set_child(box)
            btn.connect("clicked", lambda _b, aid=acc.id: self._on_switch_account_clicked(aid))
            self.account_popover_box.append(btn)

        self.account_popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        btn_add = Gtk.Button(label="➕ Añadir otra cuenta…")
        btn_add.add_css_class("flat")
        btn_add.connect("clicked", self._on_popover_add_clicked)
        self.account_popover_box.append(btn_add)

    def _on_switch_account_clicked(self, account_id: str) -> None:
        self.account_popover.popdown()
        self.app_ref.select_active_account(account_id)
        self.sync_settings_inputs()
        self.refresh_all()

    def _on_popover_add_clicked(self, _btn: Gtk.Button) -> None:
        self.account_popover.popdown()
        self.open_add_account_dialog()

    def refresh_all(self) -> None:
        slot = self._active_slot()
        acc = slot.account
        eng = slot.engine
        cm = slot.cache_manager
        st = eng.state

        self.lbl_header_account.set_label(acc.short_title)
        self._rebuild_header_account_popover()

        # Banner de alerta (muestra si la cuenta activa o alguna otra requiere OAuth)
        expired_slots = [s for s in self.app_ref.slots.values() if s.engine.state == STATE_AUTH_REQUIRED]
        if st == STATE_AUTH_REQUIRED:
            self.auth_banner.set_title(
                f"La sesión de «{acc.display_title}» ha caducado. Reconecta tu cuenta para reanudar el acceso."
            )
            self.auth_banner.set_button_label("Reconectar ahora")
            self.auth_banner.set_revealed(True)
        elif st == STATE_AUTH_IN_PROGRESS:
            self.auth_banner.set_title("Completa el inicio de sesión de Google en tu navegador web…")
            self.auth_banner.set_button_label("Abrir / Copiar enlace")
            self.auth_banner.set_revealed(True)
        elif expired_slots:
            other = expired_slots[0].account
            self.auth_banner.set_title(f"La cuenta «{other.display_title}» requiere reconexión OAuth.")
            self.auth_banner.set_button_label("Ir a esa cuenta")
            self.auth_banner.set_revealed(True)
        elif st == STATE_ERROR and eng.error_message:
            self.auth_banner.set_title(eng.error_message)
            self.auth_banner.set_button_label("Reintentar")
            self.auth_banner.set_revealed(True)
        else:
            self.auth_banner.set_revealed(False)

        for cls in ("pill-ok", "pill-sync", "pill-warn", "pill-err"):
            self.lbl_pill.remove_css_class(cls)

        title_prefix = acc.display_title
        if st == STATE_MOUNTED:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Conectado"))
            self.lbl_pill.set_label("Sincronizado")
            self.lbl_pill.add_css_class("pill-ok")
            self.btn_toggle_pause.set_label("Pausar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_SYNCING:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Sincronizando…"))
            self.lbl_pill.set_label("Sincronizando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause.set_label("Pausar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_PAUSED:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — En pausa"))
            self.lbl_pill.set_label("En pausa")
            self.lbl_pill.add_css_class("pill-warn")
            self.btn_toggle_pause.set_label("Reanudar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_STARTING:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Montando unidad…"))
            self.lbl_pill.set_label("Conectando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause.set_sensitive(False)
        elif st == STATE_AUTH_REQUIRED:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Sesión caducada"))
            self.lbl_pill.set_label("Desconectado")
            self.lbl_pill.add_css_class("pill-err")
            self.btn_toggle_pause.set_label("Reconectar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_AUTH_IN_PROGRESS:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Autorizando…"))
            self.lbl_pill.set_label("Autorizando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause.set_sensitive(False)
        else:
            self.row_status.set_title(GLib.markup_escape_text(f"{title_prefix} — Unidad desmontada"))
            self.lbl_pill.set_label("Detenido")
            self.lbl_pill.add_css_class("pill-warn")
            self.btn_toggle_pause.set_label("Conectar")
            self.btn_toggle_pause.set_sensitive(True)

        self.row_status.set_subtitle(GLib.markup_escape_text(acc.mount_dir))

        speed = (eng.stats or {}).get("speed") or 0.0
        transferring = list((eng.stats or {}).get("transferring") or [])
        disk_cache = (eng.vfs_stats or {}).get("diskCache") or {}
        up_q = int(disk_cache.get("uploadsQueued", 0)) + int(disk_cache.get("uploadsInProgress", 0))
        hydrating_map = dict(cm.hydrating)

        active_total = len(transferring) + len(hydrating_map)
        self.row_metrics.set_title(f"Velocidad actual: {format_speed(speed)}")
        self.row_metrics.set_subtitle(f"{active_total} operaciones activas · {up_q} cambios pendientes de subir")

        self._rebuild_transfers_list(transferring, hydrating_map)
        self._rebuild_recent_list(eng.transferred)
        self._refresh_offline_tab(slot)
        self._refresh_accounts_tab(slot)

        log_text = "\n".join(eng.logs)
        if self.log_buffer.get_char_count() != len(log_text):
            self.log_buffer.set_text(log_text)

    def _rebuild_transfers_list(
        self, transferring: list[dict[str, Any]], hydrating_map: dict[str, dict[str, Any]]
    ) -> None:
        for w in self._dynamic_transfer_rows:
            self.grp_transfers.remove(w)
        self._dynamic_transfer_rows.clear()

        has_any = bool(transferring or hydrating_map)
        self.row_no_transfers.set_visible(not has_any)
        if not has_any:
            return

        for t in transferring[:12]:
            name = os.path.basename(t.get("name", "Archivo"))
            pct = float(t.get("percentage", 0))
            spd = format_speed(t.get("speed", 0))
            eta = format_eta(t.get("eta"))
            sub_parts = [f"{int(pct)}% ({format_bytes(t.get('bytes', 0))} / {format_bytes(t.get('size', 0))})", spd]
            if eta:
                sub_parts.append(f"resta {eta}")
            row = Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=" · ".join(sub_parts))
            row.add_prefix(Gtk.Image.new_from_icon_name("emblem-synchronizing-symbolic"))
            pb = Gtk.ProgressBar()
            pb.set_fraction(max(0.0, min(1.0, pct / 100.0)))
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_size_request(110, -1)
            row.add_suffix(pb)
            self.grp_transfers.add(row)
            self._dynamic_transfer_rows.append(row)

        for rel, h in list(hydrating_map.items())[:8]:
            done = int(h.get("done", 0))
            tot = max(1, int(h.get("total", 1)))
            frac = max(0.0, min(1.0, done / tot))
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(f"📌 Fijando: {os.path.basename(rel)}"),
                subtitle=f"Descargando para uso sin conexión ({format_bytes(done)} / {format_bytes(tot)})",
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("folder-download-symbolic"))
            pb = Gtk.ProgressBar()
            pb.set_fraction(frac)
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_size_request(110, -1)
            row.add_suffix(pb)
            self.grp_transfers.add(row)
            self._dynamic_transfer_rows.append(row)

    def _rebuild_recent_list(self, transferred: list[dict[str, Any]]) -> None:
        for w in self._dynamic_recent_rows:
            self.grp_recent.remove(w)
        self._dynamic_recent_rows.clear()

        self.row_no_recent.set_visible(not bool(transferred))
        for item in transferred[:10]:
            name = os.path.basename(item.get("name", "")) or item.get("name", "Archivo")
            err = item.get("error", "")
            sz = format_bytes(item.get("size", 0))
            comp = (item.get("completed_at") or "")[11:19]
            sub = f"Error: {err}" if err else f"{sz} · Completado a las {comp}"
            row = Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=GLib.markup_escape_text(sub))
            icon = "dialog-error-symbolic" if err else "emblem-ok-symbolic"
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
            self.grp_recent.add(row)
            self._dynamic_recent_rows.append(row)

    def _refresh_offline_tab(self, slot: "AccountSlot") -> None:
        cm = slot.cache_manager
        used_b, files_cnt = cm.get_effective_cache_usage()
        max_b = max(1, _parse_size_to_bytes(slot.account.vfs_cache_max_size))
        self.row_cache_usage.set_title(
            f"{format_bytes(used_b)} en disco de {slot.account.vfs_cache_max_size} máx."
        )
        self.row_cache_usage.set_subtitle(f"{files_cnt} archivos en caché local ({slot.account.short_title})")
        self.cache_bar.set_value(max(0.0, min(1.0, used_b / max_b)))

        for w in self._dynamic_pin_rows:
            self.grp_pins.remove(w)
        self._dynamic_pin_rows.clear()

        pins = dict(cm.pinned)
        self.row_no_pins.set_visible(not bool(pins))
        for rel, meta in sorted(pins.items()):
            is_dir = bool(meta.get("is_dir"))
            hydrated = bool(meta.get("hydrated"))
            in_prog = rel in cm.hydrating
            st_txt = (
                "⏳ Descargando copia local…"
                if in_prog
                else ("📌 Disponible sin conexión" if hydrated else "En cola sin conexión")
            )
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(os.path.basename(rel) or rel),
                subtitle=GLib.markup_escape_text(f"{rel}  ·  {st_txt}"),
            )
            icon_name = "folder-symbolic" if is_dir else "text-x-generic-symbolic"
            row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))

            btn_evict = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Liberar espacio local")
            btn_evict.add_css_class("flat")
            btn_evict.set_valign(Gtk.Align.CENTER)
            btn_evict.connect("clicked", lambda _b, r=rel, aid=slot.account.id: self._on_evict_single_pin(aid, r))
            row.add_suffix(btn_evict)

            self.grp_pins.add(row)
            self._dynamic_pin_rows.append(row)

    def _refresh_accounts_tab(self, active_slot: "AccountSlot") -> None:
        # 1. Lista de todas las cuentas vinculadas
        for w in self._dynamic_account_rows:
            self.grp_accounts_list.remove(w)
        self._dynamic_account_rows.clear()

        total_accounts = len(self.app_ref.slots)
        for s in self.app_ref.slots.values():
            a = s.account
            q = s.engine.quota or {}
            q_str = (
                f"{format_bytes(q.get('used'))} / {format_bytes(q.get('total'))}"
                if q.get("used") is not None and q.get("total")
                else "Cuota pendiente"
            )
            sub = f"{a.mount_dir}  ·  {q_str}"
            title = a.display_title + ("  —  Activa en panel" if a.id == active_slot.account.id else "")
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(title),
                subtitle=GLib.markup_escape_text(sub),
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("io.github.maec.GoogleDriveLinux"))

            if a.id != active_slot.account.id:
                btn_sel = Gtk.Button(label="Seleccionar")
                btn_sel.set_valign(Gtk.Align.CENTER)
                btn_sel.connect("clicked", lambda _b, aid=a.id: self._on_switch_account_clicked(aid))
                row.add_suffix(btn_sel)

            btn_dir = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Abrir carpeta")
            btn_dir.add_css_class("flat")
            btn_dir.set_valign(Gtk.Align.CENTER)
            btn_dir.connect("clicked", lambda _b, aid=a.id: self.app_ref.open_mount_folder(aid))
            row.add_suffix(btn_dir)

            if total_accounts > 1 and a.id != "gdrive":
                btn_rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Desvincular esta cuenta")
                btn_rm.add_css_class("flat")
                btn_rm.set_valign(Gtk.Align.CENTER)
                btn_rm.connect("clicked", lambda _b, aid=a.id, t=a.display_title: self._confirm_remove_account(aid, t))
                row.add_suffix(btn_rm)

            self.grp_accounts_list.add(row)
            self._dynamic_account_rows.append(row)

        # 2. Cuota y token de la cuenta activa
        eng = active_slot.engine
        acc = active_slot.account
        self.grp_quota.set_title(f"Almacenamiento — {acc.display_title}")

        q = eng.quota or {}
        used = q.get("used")
        total = q.get("total")
        free = q.get("free")
        trashed = q.get("trashed")
        if used is not None and total:
            pct = (float(used) / float(total)) * 100.0
            self.row_quota.set_title(f"{format_bytes(used)} usados de {format_bytes(total)} ({pct:.1f}%)")
            sub = f"Libre: {format_bytes(free)}"
            if trashed is not None:
                sub += f"  ·  En papelera: {format_bytes(trashed)}"
            self.row_quota.set_subtitle(sub)
            self.quota_bar.set_value(max(0.0, min(1.0, float(used) / float(total))))
        else:
            self.row_quota.set_title("Cuota no disponible aún")
            self.row_quota.set_subtitle("Se actualiza automáticamente al conectar la cuenta")
            self.quota_bar.set_value(0.0)

        self.row_remote.set_title(GLib.markup_escape_text(f"Remoto rclone: [{acc.remote_name}]"))
        self.row_remote.set_subtitle(
            GLib.markup_escape_text(
                f"{acc.display_name} <{acc.email}>" if acc.email else self.app_ref.settings.rclone_config
            )
        )

        tok = eng.get_token_info()
        in_oauth = eng.state == STATE_AUTH_IN_PROGRESS
        self.btn_cancel_oauth.set_visible(in_oauth)
        self.btn_reconnect.set_label("Abrir enlace OAuth" if in_oauth else "Reconectar con Google")

        client_note = (
            f"Client ID propio ({tok.get('masked_client_id')})"
            if tok.get("has_custom_client")
            else "Client ID compartido"
        )
        if eng.state == STATE_AUTH_REQUIRED:
            self.row_token_meta.set_title("Token caducado o revocado (invalid_grant)")
            self.row_token_meta.set_subtitle(f"{client_note} · Requiere nueva autorización")
        elif in_oauth:
            self.row_token_meta.set_title("Esperando confirmación OAuth en tu navegador…")
            self.row_token_meta.set_subtitle(eng.auth_url or "Iniciando servidor local en 127.0.0.1…")
        else:
            exp = (tok.get("expiry") or "")[:19].replace("T", " ")
            self.row_token_meta.set_title(f"Credenciales activas · {client_note}")
            self.row_token_meta.set_subtitle(f"Renovación automática activa (expira access_token: {exp or 'auto'})")

    # ------------------------------------------------------------------
    # Acciones de interfaz
    # ------------------------------------------------------------------

    def _confirm_remove_account(self, account_id: str, title: str) -> None:
        dlg = Adw.AlertDialog.new(
            f"¿Desvincular «{title}»?",
            (
                "Se desmontará su carpeta local y se eliminará la credencial de este equipo. "
                "Tus archivos en la nube de Google Drive no sufrirán ningún cambio."
            ),
        )
        dlg.add_response("cancel", "Cancelar")
        dlg.add_response("remove", "Desvincular")
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.connect("response", lambda _d, resp: self._do_remove_account(account_id) if resp == "remove" else None)
        dlg.present(self)

    def _do_remove_account(self, account_id: str) -> None:
        ok, msg = self.app_ref.remove_account(account_id)
        self.sync_settings_inputs()
        self.refresh_all()
        self.show_toast(msg if ok else f"Error: {msg}")

    def _on_banner_action(self, _banner: Adw.Banner) -> None:
        slot = self._active_slot()
        st = slot.engine.state
        if st in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            self._on_reconnect_clicked()
            return
        expired = [s for s in self.app_ref.slots.values() if s.engine.state == STATE_AUTH_REQUIRED]
        if expired:
            self._on_switch_account_clicked(expired[0].account.id)
            return
        slot.engine.start_mount()

    def _on_reconnect_clicked(self) -> None:
        slot = self._active_slot()
        eng = slot.engine
        if eng.state == STATE_AUTH_IN_PROGRESS and eng.auth_url:
            self.app_ref.copy_text_to_clipboard(eng.auth_url)
            self.app_ref.open_uri(eng.auth_url)
            self.show_toast("Enlace OAuth abierto y copiado al portapapeles")
            return
        self.app_ref.trigger_oauth_reconnect(slot.account.id)
        self.show_toast("Abriendo navegador para conectar con Google Drive…")

    def _on_toggle_pause_clicked(self, _btn: Gtk.Button) -> None:
        slot = self._active_slot()
        st = slot.engine.state
        aid = slot.account.id
        if st in (STATE_MOUNTED, STATE_SYNCING):
            self.app_ref.pause_account(aid)
            self.show_toast("Sincronización en pausa")
        elif st == STATE_PAUSED:
            self.app_ref.resume_account(aid)
            self.show_toast("Sincronización reanudada")
        elif st == STATE_AUTH_REQUIRED:
            self._on_reconnect_clicked()
        else:
            slot.engine.start_mount()

    def _on_refresh_clicked(self) -> None:
        slot = self._active_slot()
        self.app_ref.refresh_remote(slot.account.id)
        self.show_toast(f"Refrescando cambios de {slot.account.short_title}…")

    def _on_clear_cache_clicked(self, _btn: Gtk.Button) -> None:
        slot = self._active_slot()

        def _bg() -> None:
            _ok, msg = slot.cache_manager.clear_unpinned_cache()
            GLib.idle_add(self.show_toast, msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _on_evict_single_pin(self, account_id: str, rel_path: str) -> None:
        slot = self.app_ref.get_slot(account_id)
        if not slot:
            return

        def _bg() -> None:
            _ok, msg = slot.cache_manager.evict_paths([rel_path])
            GLib.idle_add(self.show_toast, msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _pick_to_pin(self, folder: bool) -> None:
        slot = self._active_slot()
        dlg = Gtk.FileDialog()
        dlg.set_title("Seleccionar carpeta para uso sin conexión" if folder else "Seleccionar archivo para uso sin conexión")
        if os.path.isdir(slot.account.mount_dir):
            dlg.set_initial_folder(Gio.File.new_for_path(slot.account.mount_dir))

        if folder:
            dlg.select_folder(self, None, self._on_folder_picked)
        else:
            dlg.open(self, None, self._on_file_picked)

    def _on_folder_picked(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            gfile = dlg.select_folder_finish(res)
            if gfile and gfile.get_path():
                self._pin_selected_path(gfile.get_path())
        except GLib.Error:
            pass

    def _on_file_picked(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            gfile = dlg.open_finish(res)
            if gfile and gfile.get_path():
                self._pin_selected_path(gfile.get_path())
        except GLib.Error:
            pass

    def _pin_selected_path(self, path: str) -> None:
        slot = self.app_ref.find_slot_for_path(path)
        if not slot:
            self.show_toast("Selecciona un archivo o carpeta dentro de alguna unidad de Google Drive")
            return
        slot.cache_manager.pin_paths([path])
        self.show_toast(f"Fijado sin conexión en {slot.account.short_title}: {os.path.basename(path)}")

    def _on_save_settings(self, _btn: Gtk.Button) -> None:
        if self._updating_controls:
            return
        slot = self._active_slot()
        acc = slot.account
        sel_idx = self.combo_cache_max.get_selected()
        new_max = CACHE_SIZE_OPTIONS[sel_idx] if 0 <= sel_idx < len(CACHE_SIZE_OPTIONS) else "50G"
        new_bw = self.entry_bwlimit.get_text().strip()
        need_remount = new_max != acc.vfs_cache_max_size

        acc.vfs_cache_max_size = new_max
        acc.bwlimit = new_bw
        self.app_ref.settings.notifications_enabled = self.switch_notif.get_active()
        self.app_ref.settings.save()

        if slot.engine.state in (STATE_MOUNTED, STATE_SYNCING):
            if need_remount:
                slot.engine.restart_mount()
                self.show_toast(f"Ajustes guardados y unidad «{acc.short_title}» remontada")
                return
            try:
                slot.engine.rc_call("core/bwlimit", {"rate": new_bw or "off"})
            except Exception:
                pass
        self.show_toast("Ajustes guardados correctamente")

    def _on_copy_logs(self, _btn: Gtk.Button) -> None:
        txt = "\n".join(self._active_slot().engine.logs)
        self.app_ref.copy_text_to_clipboard(txt)
        self.show_toast("Registro copiado al portapapeles")
