"""Ventana principal multicuenta GTK4 + Libadwaita con acentos pastel estéticos por cuenta."""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING, Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .config import (
    ACCOUNT_PALETTE,
    HOME,
    PALETTE_ORDER,
    format_bytes,
    format_eta,
    format_speed,
    get_shared_custom_oauth_credentials,
)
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


def _build_palette_css() -> str:
    rules: list[str] = []
    for key, meta in ACCOUNT_PALETTE.items():
        hx = meta["hex"]
        rules.append(
            f"""
            .avatar-badge.acc-{key} {{
                background-color: alpha({hx}, 0.20);
                color: {hx};
                border: 1px solid alpha({hx}, 0.48);
            }}
            .hero-card.acc-{key} {{
                border-color: alpha({hx}, 0.34);
            }}
            .smooth-bar.acc-{key} progress {{
                background-color: {hx};
            }}
            .accent-icon.acc-{key} {{
                color: {hx};
            }}
            .swatch-btn.acc-{key} {{
                background-color: {hx};
            }}
            """
        )
    return "\n".join(rules)


APP_CSS = (
    """
.hero-card {
    background-color: @card_bg_color;
    color: @card_fg_color;
    border-radius: 16px;
    padding: 18px 20px;
    border: 1px solid alpha(currentColor, 0.08);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.14);
}
.kpi-tile {
    background-color: @card_bg_color;
    color: @card_fg_color;
    border-radius: 14px;
    padding: 14px 16px;
    border: 1px solid alpha(currentColor, 0.07);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
}
.kpi-label {
    font-size: 0.75rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    opacity: 0.65;
}
.kpi-value {
    font-size: 1.25rem;
    font-weight: 800;
    font-feature-settings: "tnum";
}
.kpi-sub {
    font-size: 0.80rem;
    opacity: 0.68;
}
.kpi-icon-net {
    color: #7dcfff;
}
.kpi-icon-disk {
    color: #bb9af7;
}
.smooth-bar.bar-disk progress {
    background-color: #bb9af7;
}
.avatar-badge {
    min-width: 24px;
    min-height: 24px;
    border-radius: 999px;
    font-weight: 800;
    font-size: 0.78rem;
}
.avatar-badge-sm {
    min-width: 20px;
    min-height: 20px;
    font-size: 0.72rem;
}
.avatar-badge-lg {
    min-width: 32px;
    min-height: 32px;
    font-size: 0.88rem;
}
.swatch-btn {
    min-width: 16px;
    min-height: 16px;
    padding: 0;
    border-radius: 999px;
    border: 1.5px solid transparent;
    opacity: 0.62;
}
.swatch-btn:hover {
    opacity: 0.92;
}
.swatch-btn.swatch-active {
    opacity: 1.0;
    border-color: #ffffff;
    box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.45);
}
.status-pill {
    padding: 4px 12px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 0.78rem;
}
.pill-ok {
    background-color: alpha(#9ece6a, 0.18);
    color: #9ece6a;
}
.pill-sync {
    background-color: alpha(#7dcfff, 0.18);
    color: #7dcfff;
}
.pill-warn {
    background-color: alpha(#e0af68, 0.20);
    color: #e0af68;
}
.pill-err {
    background-color: alpha(#f7768e, 0.20);
    color: #f7768e;
}
.status-dot {
    min-width: 8px;
    min-height: 8px;
    border-radius: 999px;
}
.dot-ok {
    background-color: #9ece6a;
}
.dot-sync {
    background-color: #7dcfff;
}
.dot-warn {
    background-color: #e0af68;
}
.dot-err {
    background-color: #f7768e;
}
.smooth-bar trough {
    min-height: 7px;
    border-radius: 999px;
    background-color: alpha(currentColor, 0.12);
}
.smooth-bar progress {
    min-height: 7px;
    border-radius: 999px;
}
.popover-account-btn {
    border-radius: 10px;
    padding: 8px 10px;
}
.header-account-chip {
    padding: 2px 8px;
}
.nav-bar-strip {
    padding: 4px 12px 8px 12px;
    border-bottom: 1px solid alpha(currentColor, 0.08);
}
.log-view {
    font-family: monospace;
    font-size: 0.82rem;
    padding: 12px;
    background-color: alpha(black, 0.18);
}
"""
    + _build_palette_css()
)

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


def _dot_class_for_state(st: str) -> str:
    if st == STATE_MOUNTED:
        return "dot-ok"
    if st in (STATE_SYNCING, STATE_STARTING, STATE_AUTH_IN_PROGRESS):
        return "dot-sync"
    if st in (STATE_AUTH_REQUIRED, STATE_ERROR):
        return "dot-err"
    return "dot-warn"


def _make_avatar_badge(letter: str, color_key: str, size_cls: str = "") -> Gtk.Label:
    lbl = Gtk.Label(label=letter)
    lbl.set_valign(Gtk.Align.CENTER)
    lbl.set_halign(Gtk.Align.CENTER)
    lbl.add_css_class("avatar-badge")
    lbl.add_css_class(f"acc-{color_key}")
    if size_cls:
        lbl.add_css_class(size_cls)
    return lbl


def _set_accent_class(widget: Gtk.Widget, color_key: str) -> None:
    for k in PALETTE_ORDER:
        widget.remove_css_class(f"acc-{k}")
    widget.add_css_class(f"acc-{color_key}")


class AddAccountDialog(Adw.Window):
    """Asistente modal Libadwaita para vincular una nueva cuenta de Google Drive."""

    def __init__(self, parent: "GDriveWindow", app: "GDriveApplication"):
        super().__init__(transient_for=parent, modal=True, title="Añadir cuenta de Google Drive")
        self.parent_win = parent
        self.app_ref = app
        self.set_default_size(500, 420)
        self._cancel_cb = None

        tb = Adw.ToolbarView()
        self.set_content(tb)
        tb.add_top_bar(Adw.HeaderBar())

        page = Adw.PreferencesPage()
        tb.set_content(page)

        is_first = len(app.slots) == 0
        grp = Adw.PreferencesGroup(
            title="Conectar cuenta de Google Drive" if is_first else "Nueva unidad de Google Drive",
            description=(
                "Se montará directamente en tu carpeta personal con acceso desde Nautilus."
                if is_first
                else "Se montará en paralelo con un color distintivo propio."
            ),
        )

        self.entry_alias = Adw.EntryRow(
            title=(
                "Etiqueta opcional (vacío = ~/Google Drive)"
                if is_first
                else "Etiqueta opcional (ej. Trabajo, UOC)"
            )
        )
        self.entry_alias.connect("changed", self._update_preview)
        grp.add(self.entry_alias)

        default_preview = f"{HOME}/Google Drive" if is_first else f"{HOME}/Google Drive (correo de la cuenta)"
        self.row_preview = Adw.ActionRow(
            title="Carpeta de montaje",
            subtitle=GLib.markup_escape_text(default_preview),
        )
        self.row_preview.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
        grp.add(self.row_preview)

        cid, _ = get_shared_custom_oauth_credentials(app.settings.rclone_config)
        self._has_saved_client = bool(cid)
        self.switch_reuse_client: Adw.SwitchRow | None = None
        self.entry_custom_cid: Adw.EntryRow | None = None
        self.entry_custom_csec: Adw.PasswordEntryRow | None = None

        if self._has_saved_client:
            self.switch_reuse_client = Adw.SwitchRow(
                title="Reutilizar Client ID propio de Google Cloud",
                subtitle="Usa las credenciales OAuth propias ya guardadas en este equipo",
            )
            self.switch_reuse_client.set_active(True)
            grp.add(self.switch_reuse_client)
        else:
            exp = Adw.ExpanderRow(
                title="Usar Client ID propio de Google Cloud (Opcional)",
                subtitle="Recomendado para evitar límites compartidos; se guardará para futuras cuentas",
            )
            self.entry_custom_cid = Adw.EntryRow(title="Client ID")
            self.entry_custom_csec = Adw.PasswordEntryRow(title="Client Secret")
            exp.add_row(self.entry_custom_cid)
            exp.add_row(self.entry_custom_csec)
            grp.add(exp)

        self.row_action = Adw.ActionRow(
            title="Autorización en el navegador",
            subtitle="Se abrirá una pestaña para elegir tu cuenta de Google",
        )
        self.spinner = Gtk.Spinner()
        self.spinner.set_valign(Gtk.Align.CENTER)
        self.row_action.add_prefix(self.spinner)

        self.btn_start = Gtk.Button()
        self.btn_start.set_child(
            Adw.ButtonContent(icon_name="globe-symbolic", label="Conectar con Google")
        )
        self.btn_start.add_css_class("suggested-action")
        self.btn_start.set_valign(Gtk.Align.CENTER)
        self.btn_start.connect("clicked", self._on_start_clicked)
        self.row_action.add_suffix(self.btn_start)

        grp.add(self.row_action)
        page.add(grp)

        self.connect("close-request", self._on_close_req)

    def _update_preview(self, _entry: Adw.EntryRow) -> None:
        alias = self.entry_alias.get_text().strip()
        if len(self.app_ref.slots) == 0 and not alias:
            target = f"{HOME}/Google Drive"
        else:
            suffix = alias if alias else "correo de la cuenta"
            target = f"{HOME}/Google Drive ({suffix})"
        self.row_preview.set_subtitle(GLib.markup_escape_text(target))

    def _on_start_clicked(self, _btn: Gtk.Button) -> None:
        alias = self.entry_alias.get_text().strip()
        reuse = self.switch_reuse_client.get_active() if self.switch_reuse_client else True
        custom_cid = self.entry_custom_cid.get_text().strip() if self.entry_custom_cid else ""
        custom_csec = self.entry_custom_csec.get_text().strip() if self.entry_custom_csec else ""

        self.entry_alias.set_sensitive(False)
        if self.switch_reuse_client:
            self.switch_reuse_client.set_sensitive(False)
        if self.entry_custom_cid:
            self.entry_custom_cid.set_sensitive(False)
        if self.entry_custom_csec:
            self.entry_custom_csec.set_sensitive(False)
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
                if self.switch_reuse_client:
                    self.switch_reuse_client.set_sensitive(True)
                if self.entry_custom_cid:
                    self.entry_custom_cid.set_sensitive(True)
                if self.entry_custom_csec:
                    self.entry_custom_csec.set_sensitive(True)
                self.btn_start.set_sensitive(True)
                self.btn_start.set_label("Reintentar")
                self.row_action.set_subtitle(msg)

        self._cancel_cb = self.app_ref.start_add_account_flow(
            alias=alias,
            reuse_custom_client=reuse,
            custom_client_id=custom_cid,
            custom_client_secret=custom_csec,
            on_complete=lambda ok, m: GLib.idle_add(_done, ok, m),
        )

    def _on_close_req(self, _win: Gtk.Window) -> bool:
        if self._cancel_cb:
            self._cancel_cb()
        return False


class GDriveWindow(Adw.ApplicationWindow):
    """Centro de control multicuenta Libadwaita con identidad cromática por cuenta."""

    def __init__(self, app: "GDriveApplication"):
        super().__init__(application=app, title="Google Drive")
        self.app_ref = app
        self.set_default_size(840, 700)
        self.set_size_request(620, 520)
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

        self.header = Adw.HeaderBar()
        self.header_welcome_title = Adw.WindowTitle(
            title="Google Drive",
            subtitle="Configuración inicial",
        )
        self.view_stack = Adw.ViewStack()

        # Selector de cuenta centrado con insignia pastel de la cuenta activa
        self.account_popover = Gtk.Popover()
        self.account_popover.set_has_arrow(True)
        self.account_popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.account_popover_box.set_margin_top(6)
        self.account_popover_box.set_margin_bottom(6)
        self.account_popover_box.set_margin_start(6)
        self.account_popover_box.set_margin_end(6)
        self.account_popover.set_child(self.account_popover_box)

        self.account_menu_btn = Gtk.MenuButton(popover=self.account_popover)
        self.account_menu_btn.set_tooltip_text("Cambiar de cuenta de Google o vincular otra")
        chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chip.add_css_class("header-account-chip")
        self.header_avatar = _make_avatar_badge("G", "blue", "avatar-badge-sm")
        chip.append(self.header_avatar)
        self.lbl_header_account = Gtk.Label(label="Principal")
        self.lbl_header_account.set_max_width_chars(38)
        self.lbl_header_account.set_ellipsize(Pango.EllipsizeMode.END)
        chip.append(self.lbl_header_account)
        chip.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        self.account_menu_btn.set_child(chip)
        self.header.set_title_widget(self.account_menu_btn)

        self.btn_add_top = Gtk.Button(
            icon_name="list-add-symbolic",
            tooltip_text="Añadir otra cuenta de Google Drive",
        )
        self.btn_add_top.connect("clicked", lambda _b: self.open_add_account_dialog())
        self.header.pack_start(self.btn_add_top)

        self.btn_refresh = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Forzar búsqueda de cambios remotos",
        )
        self.btn_refresh.connect("clicked", lambda _b: self._on_refresh_clicked())
        self.header.pack_start(self.btn_refresh)

        toolbar_view.add_top_bar(self.header)

        # Franja completa para las 4 pestañas (0 recortes)
        self.nav_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.nav_strip.set_halign(Gtk.Align.FILL)
        self.nav_strip.add_css_class("nav-bar-strip")
        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        switcher.set_hexpand(True)
        switcher.set_halign(Gtk.Align.CENTER)
        self.nav_strip.append(switcher)
        toolbar_view.add_top_bar(self.nav_strip)

        self.auth_banner = Adw.Banner()
        self.auth_banner.set_revealed(False)
        self.auth_banner.connect("button-clicked", self._on_banner_action)
        toolbar_view.add_top_bar(self.auth_banner)

        self.root_stack = Gtk.Stack()
        self.root_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.root_stack.add_named(self._build_welcome_page(), "welcome")
        self.root_stack.add_named(self.view_stack, "dashboard")
        toolbar_view.set_content(self.root_stack)

        self.view_stack.add_titled_with_icon(
            self._build_activity_page(), "activity", "Resumen", "network-transmit-receive-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_offline_page(), "offline", "Sin conexión", "view-pin-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_account_page(), "account", "Cuentas", "avatar-default-symbolic"
        )
        self.view_stack.add_titled_with_icon(
            self._build_settings_page(), "settings", "Ajustes", "emblem-system-symbolic"
        )

    def _build_welcome_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        hero_grp = Adw.PreferencesGroup()
        hero_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        hero_box.add_css_class("hero-card")
        hero_box.add_css_class("acc-blue")
        hero_box.set_halign(Gtk.Align.FILL)

        logo = Gtk.Image.new_from_icon_name("io.github.maec.GoogleDriveLinux")
        logo.set_pixel_size(64)
        logo.set_halign(Gtk.Align.CENTER)
        logo.set_margin_top(6)
        hero_box.append(logo)

        lbl_title = Gtk.Label(label="Bienvenido a Google Drive para Linux")
        lbl_title.add_css_class("title-2")
        lbl_title.set_wrap(True)
        lbl_title.set_justify(Gtk.Justification.CENTER)
        hero_box.append(lbl_title)

        lbl_desc = Gtk.Label(
            label=(
                "Accede a tus unidades en streaming directamente desde Nautilus, fija carpetas clave "
                "para trabajar sin conexión y añade tantas cuentas de Google como necesites."
            )
        )
        lbl_desc.add_css_class("dim-label")
        lbl_desc.set_wrap(True)
        lbl_desc.set_justify(Gtk.Justification.CENTER)
        lbl_desc.set_margin_bottom(4)
        hero_box.append(lbl_desc)

        hero_grp.add(hero_box)
        page.add(hero_grp)

        setup_grp = Adw.PreferencesGroup(
            title="Conectar tu primera cuenta",
            description=f"Se montará automáticamente en {HOME}/Google Drive con marcador en Nautilus.",
        )

        saved_cid, _ = get_shared_custom_oauth_credentials(self.app_ref.settings.rclone_config)
        self.welcome_oauth_expander = Adw.ExpanderRow(
            title="Credenciales OAuth propias de Google Cloud (Opcional)",
            subtitle=(
                "Credenciales propias ya detectadas en este equipo"
                if saved_cid
                else "Recomendado para evitar límites de cuota compartidos"
            ),
        )
        self.welcome_oauth_expander.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))

        self.welcome_entry_cid = Adw.EntryRow(title="Client ID (.apps.googleusercontent.com)")
        self.welcome_entry_csec = Adw.PasswordEntryRow(title="Client Secret")
        self.welcome_oauth_expander.add_row(self.welcome_entry_cid)
        self.welcome_oauth_expander.add_row(self.welcome_entry_csec)

        row_console = Adw.ActionRow(
            title="Crear credenciales OAuth de Escritorio gratis",
            subtitle="Habilita Google Drive API y crea un ID de cliente tipo «Aplicación de escritorio»",
        )
        btn_console = Gtk.Button(label="Google Cloud Console")
        btn_console.set_valign(Gtk.Align.CENTER)
        btn_console.connect(
            "clicked",
            lambda _b: self.app_ref.open_uri("https://console.cloud.google.com/apis/credentials"),
        )
        row_console.add_suffix(btn_console)
        self.welcome_oauth_expander.add_row(row_console)
        setup_grp.add(self.welcome_oauth_expander)

        self.welcome_row_connect = Adw.ActionRow(
            title="Autorización segura en el navegador",
            subtitle="Se abrirá una pestaña de Google para autorizar el acceso a tu unidad",
        )
        self.welcome_spinner = Gtk.Spinner()
        self.welcome_spinner.set_valign(Gtk.Align.CENTER)
        self.welcome_row_connect.add_prefix(self.welcome_spinner)

        self.btn_welcome_connect = Gtk.Button()
        self.btn_welcome_connect.set_child(
            Adw.ButtonContent(icon_name="globe-symbolic", label="Iniciar sesión con Google")
        )
        self.btn_welcome_connect.add_css_class("suggested-action")
        self.btn_welcome_connect.set_valign(Gtk.Align.CENTER)
        self.btn_welcome_connect.connect("clicked", self._on_welcome_connect_clicked)
        self.welcome_row_connect.add_suffix(self.btn_welcome_connect)
        setup_grp.add(self.welcome_row_connect)

        page.add(setup_grp)
        self._welcome_cancel_cb = None
        return page

    def _on_welcome_connect_clicked(self, _btn: Gtk.Button) -> None:
        cid = self.welcome_entry_cid.get_text().strip()
        csec = self.welcome_entry_csec.get_text().strip()
        self.welcome_entry_cid.set_sensitive(False)
        self.welcome_entry_csec.set_sensitive(False)
        self.btn_welcome_connect.set_sensitive(False)
        self.welcome_spinner.start()
        self.welcome_row_connect.set_subtitle("Completa el inicio de sesión en tu navegador web…")

        def _done(ok: bool, msg: str) -> None:
            self.welcome_spinner.stop()
            self.welcome_entry_cid.set_sensitive(True)
            self.welcome_entry_csec.set_sensitive(True)
            self.btn_welcome_connect.set_sensitive(True)
            if ok:
                self.welcome_row_connect.set_subtitle(
                    "Se abrirá una pestaña de Google para autorizar el acceso a tu unidad"
                )
                self.sync_settings_inputs()
                self.refresh_all()
                self.show_toast(msg)
            else:
                self.welcome_row_connect.set_subtitle(msg)
                self.show_toast(msg)

        self._welcome_cancel_cb = self.app_ref.start_add_account_flow(
            alias="",
            reuse_custom_client=True,
            custom_client_id=cid,
            custom_client_secret=csec,
            on_complete=lambda ok, m: GLib.idle_add(_done, ok, m),
        )

    def _build_activity_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        dash_grp = Adw.PreferencesGroup()
        dash_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        # 1. Hero Card coloreada suavemente según la cuenta activa
        self.hero_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.hero_card.add_css_class("hero-card")

        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.hero_folder_icon = Gtk.Image.new_from_icon_name("folder-blue-google-drive")
        self.hero_folder_icon.set_pixel_size(44)
        self.hero_folder_icon.set_valign(Gtk.Align.CENTER)
        hero_top.append(self.hero_folder_icon)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_col.set_hexpand(True)
        title_col.set_valign(Gtk.Align.CENTER)
        self.lbl_hero_title = Gtk.Label(label="Google Drive", xalign=0.0)
        self.lbl_hero_title.add_css_class("title-3")
        self.lbl_hero_title.set_ellipsize(Pango.EllipsizeMode.END)
        title_col.append(self.lbl_hero_title)

        self.lbl_hero_sub = Gtk.Label(label="~/Google Drive", xalign=0.0)
        self.lbl_hero_sub.add_css_class("dim-label")
        self.lbl_hero_sub.add_css_class("caption")
        self.lbl_hero_sub.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        title_col.append(self.lbl_hero_sub)
        hero_top.append(title_col)

        self.lbl_pill = Gtk.Label(label="Sincronizado")
        self.lbl_pill.set_valign(Gtk.Align.CENTER)
        self.lbl_pill.add_css_class("status-pill")
        self.lbl_pill.add_css_class("pill-ok")
        hero_top.append(self.lbl_pill)
        self.hero_card.append(hero_top)

        actions_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_folder = Gtk.Button()
        self.btn_folder_content = Adw.ButtonContent(icon_name="folder-open-symbolic", label="Abrir carpeta")
        self.btn_folder_content.add_css_class("accent-icon")
        btn_folder.set_child(self.btn_folder_content)
        btn_folder.connect("clicked", lambda _b: self.app_ref.open_mount_folder())
        actions_bar.append(btn_folder)

        btn_web = Gtk.Button()
        btn_web.set_child(Adw.ButtonContent(icon_name="globe-symbolic", label="Drive Web"))
        btn_web.connect("clicked", lambda _b: self.app_ref.open_uri("https://drive.google.com/drive/my-drive"))
        actions_bar.append(btn_web)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        actions_bar.append(spacer)

        self.btn_toggle_pause = Gtk.Button()
        self.btn_toggle_pause_content = Adw.ButtonContent(
            icon_name="media-playback-pause-symbolic", label="Pausar"
        )
        self.btn_toggle_pause.set_child(self.btn_toggle_pause_content)
        self.btn_toggle_pause.connect("clicked", self._on_toggle_pause_clicked)
        actions_bar.append(self.btn_toggle_pause)

        self.hero_card.append(actions_bar)
        dash_outer.append(self.hero_card)

        # 2. Tira de 3 métricas KPI con iconos pastel armónicos
        kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)

        t_net = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        t_net.add_css_class("kpi-tile")
        net_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ic_net = Gtk.Image.new_from_icon_name("network-transmit-receive-symbolic")
        ic_net.add_css_class("kpi-icon-net")
        net_hdr.append(ic_net)
        lbl_nh = Gtk.Label(label="TRÁFICO ACTUAL", xalign=0.0)
        lbl_nh.add_css_class("kpi-label")
        net_hdr.append(lbl_nh)
        t_net.append(net_hdr)
        self.lbl_kpi_speed = Gtk.Label(label="0 B/s", xalign=0.0)
        self.lbl_kpi_speed.add_css_class("kpi-value")
        t_net.append(self.lbl_kpi_speed)
        self.lbl_kpi_speed_sub = Gtk.Label(label="0 operaciones activas", xalign=0.0)
        self.lbl_kpi_speed_sub.add_css_class("kpi-sub")
        t_net.append(self.lbl_kpi_speed_sub)
        kpi_row.append(t_net)

        t_quota = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        t_quota.add_css_class("kpi-tile")
        q_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.ic_kpi_cloud = Gtk.Image.new_from_icon_name("drive-harddisk-symbolic")
        self.ic_kpi_cloud.add_css_class("accent-icon")
        q_hdr.append(self.ic_kpi_cloud)
        lbl_qh = Gtk.Label(label="NUBE GOOGLE", xalign=0.0)
        lbl_qh.add_css_class("kpi-label")
        q_hdr.append(lbl_qh)
        t_quota.append(q_hdr)
        self.lbl_kpi_quota = Gtk.Label(label="—", xalign=0.0)
        self.lbl_kpi_quota.add_css_class("kpi-value")
        t_quota.append(self.lbl_kpi_quota)
        self.kpi_quota_bar = Gtk.ProgressBar()
        self.kpi_quota_bar.add_css_class("smooth-bar")
        t_quota.append(self.kpi_quota_bar)
        self.lbl_kpi_quota_sub = Gtk.Label(label="Consultando cuota…", xalign=0.0)
        self.lbl_kpi_quota_sub.add_css_class("kpi-sub")
        t_quota.append(self.lbl_kpi_quota_sub)
        kpi_row.append(t_quota)

        t_cache = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        t_cache.add_css_class("kpi-tile")
        c_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ic_disk = Gtk.Image.new_from_icon_name("drive-harddisk-solidstate-symbolic")
        ic_disk.add_css_class("kpi-icon-disk")
        c_hdr.append(ic_disk)
        lbl_ch = Gtk.Label(label="CACHÉ EN DISCO", xalign=0.0)
        lbl_ch.add_css_class("kpi-label")
        c_hdr.append(lbl_ch)
        t_cache.append(c_hdr)
        self.lbl_kpi_cache = Gtk.Label(label="0 B", xalign=0.0)
        self.lbl_kpi_cache.add_css_class("kpi-value")
        t_cache.append(self.lbl_kpi_cache)
        self.kpi_cache_bar = Gtk.ProgressBar()
        self.kpi_cache_bar.add_css_class("smooth-bar")
        self.kpi_cache_bar.add_css_class("bar-disk")
        t_cache.append(self.kpi_cache_bar)
        self.lbl_kpi_cache_sub = Gtk.Label(label="0 archivos locales", xalign=0.0)
        self.lbl_kpi_cache_sub.add_css_class("kpi-sub")
        t_cache.append(self.lbl_kpi_cache_sub)
        kpi_row.append(t_cache)

        dash_outer.append(kpi_row)
        dash_grp.add(dash_outer)
        page.add(dash_grp)

        self.grp_transfers = Adw.PreferencesGroup(
            title="Transferencias activas",
            description="Archivos sincronizándose con Google Drive en tiempo real",
        )
        self.row_no_transfers = Adw.ActionRow(
            title="Todo sincronizado",
            subtitle="No hay descargas ni subidas pendientes en este momento",
        )
        self.row_no_transfers.add_prefix(Gtk.Image.new_from_icon_name("emblem-ok-symbolic"))
        self.grp_transfers.add(self.row_no_transfers)
        page.add(self.grp_transfers)

        self.grp_recent = Adw.PreferencesGroup(title="Historial reciente")
        self.row_no_recent = Adw.ActionRow(
            title="Sin transferencias recientes en esta sesión",
            subtitle="Los archivos transferidos aparecerán listados aquí",
        )
        self.row_no_recent.add_prefix(Gtk.Image.new_from_icon_name("document-open-recent-symbolic"))
        self.grp_recent.add(self.row_no_recent)
        page.add(self.grp_recent)

        return page

    def _build_offline_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        grp_cache = Adw.PreferencesGroup(
            title="Uso de caché VFS en disco",
            description="Bloques descargados bajo demanda y copias fijadas en ~/.cache/rclone",
        )
        self.row_cache_usage = Adw.ActionRow(title="Calculando caché…", subtitle="")
        ic_cache = Gtk.Image.new_from_icon_name("drive-harddisk-solidstate-symbolic")
        ic_cache.add_css_class("kpi-icon-disk")
        self.row_cache_usage.add_prefix(ic_cache)
        btn_clear_cache = Gtk.Button()
        btn_clear_cache.set_child(Adw.ButtonContent(icon_name="edit-clear-all-symbolic", label="Limpiar temporales"))
        btn_clear_cache.set_valign(Gtk.Align.CENTER)
        btn_clear_cache.connect("clicked", self._on_clear_cache_clicked)
        self.row_cache_usage.add_suffix(btn_clear_cache)
        grp_cache.add(self.row_cache_usage)

        bar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bar_box.set_margin_top(10)
        bar_box.set_margin_bottom(10)
        bar_box.set_margin_start(14)
        bar_box.set_margin_end(14)
        self.cache_bar = Gtk.ProgressBar()
        self.cache_bar.add_css_class("smooth-bar")
        self.cache_bar.add_css_class("bar-disk")
        bar_box.append(self.cache_bar)

        row_bar_wrap = Adw.PreferencesRow()
        row_bar_wrap.set_child(bar_box)
        grp_cache.add(row_bar_wrap)
        page.add(grp_cache)

        self.grp_pins = Adw.PreferencesGroup(
            title="Elementos fijados sin conexión",
            description="También puedes fijar o liberar elementos desde Nautilus con clic derecho → Google Drive",
        )
        header_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_pin_file = Gtk.Button()
        btn_pin_file.set_child(Adw.ButtonContent(icon_name="document-new-symbolic", label="Fijar archivo"))
        btn_pin_file.connect("clicked", lambda _b: self._pick_to_pin(folder=False))
        btn_pin_dir = Gtk.Button()
        btn_pin_dir.set_child(Adw.ButtonContent(icon_name="folder-new-symbolic", label="Fijar carpeta"))
        btn_pin_dir.connect("clicked", lambda _b: self._pick_to_pin(folder=True))
        header_btns.append(btn_pin_file)
        header_btns.append(btn_pin_dir)
        self.grp_pins.set_header_suffix(header_btns)

        self.row_no_pins = Adw.ActionRow(
            title="Ningún elemento fijado en esta cuenta",
            subtitle="Fija carpetas o archivos clave para mantenerlos siempre disponibles sin red",
        )
        self.row_no_pins.add_prefix(Gtk.Image.new_from_icon_name("view-pin-symbolic"))
        self.grp_pins.add(self.row_no_pins)
        page.add(self.grp_pins)

        return page

    def _build_account_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        self.grp_accounts_list = Adw.PreferencesGroup(
            title="Cuentas de Google vinculadas",
            description="Elige un color pastel para cada cuenta (actualiza el menú superior, el panel y la carpeta en Nautilus)",
        )
        btn_add_acc = Gtk.Button()
        btn_add_acc.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Añadir cuenta"))
        btn_add_acc.add_css_class("suggested-action")
        btn_add_acc.connect("clicked", lambda _b: self.open_add_account_dialog())
        self.grp_accounts_list.set_header_suffix(btn_add_acc)
        page.add(self.grp_accounts_list)

        self.grp_quota = Adw.PreferencesGroup(title="Almacenamiento de la cuenta seleccionada")
        self.row_quota = Adw.ActionRow(title="Consultando cuota…", subtitle="")
        self.ic_account_quota = Gtk.Image.new_from_icon_name("drive-harddisk-symbolic")
        self.ic_account_quota.add_css_class("accent-icon")
        self.row_quota.add_prefix(self.ic_account_quota)
        self.grp_quota.add(self.row_quota)

        qbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        qbox.set_margin_top(10)
        qbox.set_margin_bottom(10)
        qbox.set_margin_start(14)
        qbox.set_margin_end(14)
        self.quota_bar = Gtk.ProgressBar()
        self.quota_bar.add_css_class("smooth-bar")
        qbox.append(self.quota_bar)
        qwrap = Adw.PreferencesRow()
        qwrap.set_child(qbox)
        self.grp_quota.add(qwrap)
        page.add(self.grp_quota)

        grp_oauth = Adw.PreferencesGroup(title="Credenciales OAuth")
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
        self.btn_cancel_oauth.connect("clicked", self._on_cancel_oauth_clicked)
        self.row_token_meta.add_suffix(self.btn_cancel_oauth)
        grp_oauth.add(self.row_token_meta)

        page.add(grp_oauth)
        return page

    def _on_cancel_oauth_clicked(self, _btn: Gtk.Button) -> None:
        slot = self._active_slot()
        if slot:
            slot.engine.cancel_oauth_reconnect()

    def _build_settings_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        grp_cfg = Adw.PreferencesGroup(title="Preferencias de sincronización")

        model_sizes = Gtk.StringList.new(CACHE_SIZE_OPTIONS)
        self.combo_cache_max = Adw.ComboRow(
            title="Límite de caché local (esta cuenta)",
            subtitle="Tamaño máximo en disco antes de purgar bloques antiguos no fijados",
            model=model_sizes,
        )
        grp_cfg.add(self.combo_cache_max)

        self.entry_bwlimit = Adw.EntryRow(title="Límite de ancho de banda (ej. 20M o vacío = sin límite)")
        grp_cfg.add(self.entry_bwlimit)

        self.switch_notif = Adw.SwitchRow(
            title="Notificaciones del sistema",
            subtitle="Avisos de escritorio ante caducidad de sesión o tareas completadas",
        )
        grp_cfg.add(self.switch_notif)

        row_save = Adw.ActionRow(
            title="Guardar configuración",
            subtitle="Aplica los cambios en caliente sobre el motor de sincronización",
        )
        btn_save = Gtk.Button(label="Guardar y aplicar")
        btn_save.add_css_class("suggested-action")
        btn_save.set_valign(Gtk.Align.CENTER)
        btn_save.connect("clicked", self._on_save_settings)
        row_save.add_suffix(btn_save)
        grp_cfg.add(row_save)
        page.add(grp_cfg)

        grp_logs = Adw.PreferencesGroup(title="Registro técnico en vivo")
        btn_copy_logs = Gtk.Button()
        btn_copy_logs.set_child(Adw.ButtonContent(icon_name="edit-copy-symbolic", label="Copiar"))
        btn_copy_logs.connect("clicked", self._on_copy_logs)
        grp_logs.set_header_suffix(btn_copy_logs)

        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(180)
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
    # Sincronización reactiva con identidad de color por cuenta
    # ------------------------------------------------------------------

    def _active_slot(self) -> "AccountSlot | None":
        return self.app_ref.get_active_slot()

    def sync_settings_inputs(self) -> None:
        slot = self._active_slot()
        self._updating_controls = True
        try:
            self.switch_notif.set_active(bool(self.app_ref.settings.notifications_enabled))
            if slot is not None:
                cur_sz = slot.account.vfs_cache_max_size
                idx = CACHE_SIZE_OPTIONS.index(cur_sz) if cur_sz in CACHE_SIZE_OPTIONS else 2
                self.combo_cache_max.set_selected(idx)
                self.entry_bwlimit.set_text(slot.account.bwlimit or "")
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
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("popover-account-btn")

            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row_box.append(_make_avatar_badge(acc.avatar_letter, acc.color_key))

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text_col.set_hexpand(True)
            primary_txt = acc.email or acc.short_title
            text_col.append(Gtk.Label(label=primary_txt, xalign=0.0))

            sub_txt = acc.mount_dir.replace(str(HOME), "~")
            lbl_sub = Gtk.Label(label=sub_txt, xalign=0.0)
            lbl_sub.add_css_class("dim-label")
            lbl_sub.add_css_class("caption")
            text_col.append(lbl_sub)
            row_box.append(text_col)

            if acc.id == active_id:
                chk = Gtk.Image.new_from_icon_name("object-select-symbolic")
                chk.add_css_class("accent-icon")
                _set_accent_class(chk, acc.color_key)
                row_box.append(chk)

            btn.set_child(row_box)
            btn.connect("clicked", lambda _b, aid=acc.id: self._on_switch_account_clicked(aid))
            self.account_popover_box.append(btn)

        self.account_popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        btn_add = Gtk.Button()
        btn_add.add_css_class("flat")
        btn_add.add_css_class("popover-account-btn")
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add_box.append(Gtk.Label(label="Añadir otra cuenta…", xalign=0.0))
        btn_add.set_child(add_box)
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
        if slot is None:
            self.root_stack.set_visible_child_name("welcome")
            if self.header.get_title_widget() is not self.header_welcome_title:
                self.header.set_title_widget(self.header_welcome_title)
            self.nav_strip.set_visible(False)
            self.btn_add_top.set_visible(False)
            self.btn_refresh.set_visible(False)
            self.auth_banner.set_revealed(False)
            return

        self.root_stack.set_visible_child_name("dashboard")
        if self.header.get_title_widget() is not self.account_menu_btn:
            self.header.set_title_widget(self.account_menu_btn)
        self.nav_strip.set_visible(True)
        self.btn_add_top.set_visible(True)
        self.btn_refresh.set_visible(True)

        acc = slot.account
        eng = slot.engine
        cm = slot.cache_manager
        st = eng.state
        ckey = acc.color_key

        # Actualizar chip superior y acentos de color de la cuenta activa
        self.lbl_header_account.set_label(acc.email or acc.short_title)
        self.header_avatar.set_label(acc.avatar_letter)
        _set_accent_class(self.header_avatar, ckey)
        _set_accent_class(self.hero_card, ckey)
        _set_accent_class(self.btn_folder_content, ckey)
        _set_accent_class(self.ic_kpi_cloud, ckey)
        _set_accent_class(self.kpi_quota_bar, ckey)
        _set_accent_class(self.ic_account_quota, ckey)
        _set_accent_class(self.quota_bar, ckey)
        self.hero_folder_icon.set_from_icon_name(acc.folder_icon_name)
        self._rebuild_header_account_popover()

        # Banner de alerta
        expired_slots = [s for s in self.app_ref.slots.values() if s.engine.state == STATE_AUTH_REQUIRED]
        if st == STATE_AUTH_REQUIRED:
            self.auth_banner.set_title(
                f"La sesión de {acc.email or acc.short_title} ha caducado. Reconecta tu cuenta para reanudar el acceso."
            )
            self.auth_banner.set_button_label("Reconectar ahora")
            self.auth_banner.set_revealed(True)
        elif st == STATE_AUTH_IN_PROGRESS:
            self.auth_banner.set_title("Completa el inicio de sesión de Google en tu navegador web…")
            self.auth_banner.set_button_label("Abrir enlace")
            self.auth_banner.set_revealed(True)
        elif expired_slots:
            other = expired_slots[0].account
            self.auth_banner.set_title(f"La cuenta {other.email or other.short_title} requiere reconexión OAuth.")
            self.auth_banner.set_button_label("Cambiar a esa cuenta")
            self.auth_banner.set_revealed(True)
        elif st == STATE_ERROR and eng.error_message:
            self.auth_banner.set_title(eng.error_message)
            self.auth_banner.set_button_label("Reintentar")
            self.auth_banner.set_revealed(True)
        else:
            self.auth_banner.set_revealed(False)

        self.lbl_hero_title.set_label(acc.email or acc.short_title)
        short_mp = acc.mount_dir.replace(str(HOME), "~")
        sub_parts = [short_mp]
        if acc.display_name:
            sub_parts.insert(0, acc.display_name)
        self.lbl_hero_sub.set_label("  ·  ".join(sub_parts))

        for cls in ("pill-ok", "pill-sync", "pill-warn", "pill-err"):
            self.lbl_pill.remove_css_class(cls)

        if st == STATE_MOUNTED:
            self.lbl_pill.set_label("Sincronizado")
            self.lbl_pill.add_css_class("pill-ok")
            self.btn_toggle_pause_content.set_icon_name("media-playback-pause-symbolic")
            self.btn_toggle_pause_content.set_label("Pausar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_SYNCING:
            self.lbl_pill.set_label("Sincronizando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause_content.set_icon_name("media-playback-pause-symbolic")
            self.btn_toggle_pause_content.set_label("Pausar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_PAUSED:
            self.lbl_pill.set_label("En pausa")
            self.lbl_pill.add_css_class("pill-warn")
            self.btn_toggle_pause_content.set_icon_name("media-playback-start-symbolic")
            self.btn_toggle_pause_content.set_label("Reanudar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_STARTING:
            self.lbl_pill.set_label("Conectando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause.set_sensitive(False)
        elif st == STATE_AUTH_REQUIRED:
            self.lbl_pill.set_label("Sesión caducada")
            self.lbl_pill.add_css_class("pill-err")
            self.btn_toggle_pause_content.set_icon_name("dialog-password-symbolic")
            self.btn_toggle_pause_content.set_label("Reconectar")
            self.btn_toggle_pause.set_sensitive(True)
        elif st == STATE_AUTH_IN_PROGRESS:
            self.lbl_pill.set_label("Autorizando")
            self.lbl_pill.add_css_class("pill-sync")
            self.btn_toggle_pause.set_sensitive(False)
        else:
            self.lbl_pill.set_label("Desmontado")
            self.lbl_pill.add_css_class("pill-warn")
            self.btn_toggle_pause_content.set_icon_name("media-playback-start-symbolic")
            self.btn_toggle_pause_content.set_label("Conectar")
            self.btn_toggle_pause.set_sensitive(True)

        # KPIs
        speed = float((eng.stats or {}).get("speed") or 0.0)
        transferring = list((eng.stats or {}).get("transferring") or [])
        disk_cache = (eng.vfs_stats or {}).get("diskCache") or {}
        up_q = int(disk_cache.get("uploadsQueued", 0)) + int(disk_cache.get("uploadsInProgress", 0))
        hydrating_map = dict(cm.hydrating)
        active_total = len(transferring) + len(hydrating_map)

        self.lbl_kpi_speed.set_label(format_speed(speed))
        self.lbl_kpi_speed_sub.set_label(
            f"{active_total} activa{'s' if active_total != 1 else ''} · {up_q} en cola"
        )

        q = eng.quota or {}
        q_used = q.get("used")
        q_tot = q.get("total")
        if q_used is not None and q_tot:
            q_frac = max(0.0, min(1.0, float(q_used) / float(q_tot)))
            self.lbl_kpi_quota.set_label(format_bytes(q_used))
            self.kpi_quota_bar.set_fraction(q_frac)
            self.lbl_kpi_quota_sub.set_label(f"de {format_bytes(q_tot)} ({q_frac * 100:.1f}%)")
        else:
            self.lbl_kpi_quota.set_label("—")
            self.kpi_quota_bar.set_fraction(0.0)
            self.lbl_kpi_quota_sub.set_label("Sin datos de cuota")

        c_used, c_files = cm.get_effective_cache_usage()
        c_max = max(1, _parse_size_to_bytes(acc.vfs_cache_max_size))
        c_frac = max(0.0, min(1.0, c_used / c_max))
        self.lbl_kpi_cache.set_label(format_bytes(c_used))
        self.kpi_cache_bar.set_fraction(c_frac)
        self.lbl_kpi_cache_sub.set_label(f"{c_files} archivos · máx. {acc.vfs_cache_max_size}")

        self._rebuild_transfers_list(transferring, hydrating_map, ckey)
        self._rebuild_recent_list(eng.transferred)
        self._refresh_offline_tab(slot, c_used, c_files, c_frac)
        self._refresh_accounts_tab(slot)

        log_text = "\n".join(eng.logs)
        if self.log_buffer.get_char_count() != len(log_text):
            self.log_buffer.set_text(log_text)

    def _rebuild_transfers_list(
        self,
        transferring: list[dict[str, Any]],
        hydrating_map: dict[str, dict[str, Any]],
        ckey: str,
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
            ic = Gtk.Image.new_from_icon_name("emblem-synchronizing-symbolic")
            ic.add_css_class("accent-icon")
            _set_accent_class(ic, ckey)
            row.add_prefix(ic)
            pb = Gtk.ProgressBar()
            pb.add_css_class("smooth-bar")
            _set_accent_class(pb, ckey)
            pb.set_fraction(max(0.0, min(1.0, pct / 100.0)))
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_size_request(120, -1)
            row.add_suffix(pb)
            self.grp_transfers.add(row)
            self._dynamic_transfer_rows.append(row)

        for rel, h in list(hydrating_map.items())[:8]:
            done = int(h.get("done", 0))
            tot = max(1, int(h.get("total", 1)))
            frac = max(0.0, min(1.0, done / tot))
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(f"Descarga offline: {os.path.basename(rel)}"),
                subtitle=f"{format_bytes(done)} de {format_bytes(tot)}",
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("view-pin-symbolic"))
            pb = Gtk.ProgressBar()
            pb.add_css_class("smooth-bar")
            _set_accent_class(pb, ckey)
            pb.set_fraction(frac)
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_size_request(120, -1)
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

    def _refresh_offline_tab(self, slot: "AccountSlot", used_b: int, files_cnt: int, frac: float) -> None:
        cm = slot.cache_manager
        self.row_cache_usage.set_title(
            f"{format_bytes(used_b)} utilizados de {slot.account.vfs_cache_max_size} máximos"
        )
        self.row_cache_usage.set_subtitle(
            f"{files_cnt} archivos almacenados en caché local ({slot.account.email or slot.account.short_title})"
        )
        self.cache_bar.set_fraction(frac)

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
                "Descargando copia local…"
                if in_prog
                else ("Disponible sin conexión" if hydrated else "En cola de descarga")
            )
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(os.path.basename(rel) or rel),
                subtitle=GLib.markup_escape_text(f"{rel}  ·  {st_txt}"),
            )
            icon_name = "folder-symbolic" if is_dir else "text-x-generic-symbolic"
            row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))

            btn_evict = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text="Liberar espacio local (dejar solo en la nube)",
            )
            btn_evict.add_css_class("flat")
            btn_evict.set_valign(Gtk.Align.CENTER)
            btn_evict.connect("clicked", lambda _b, r=rel, aid=slot.account.id: self._on_evict_single_pin(aid, r))
            row.add_suffix(btn_evict)

            self.grp_pins.add(row)
            self._dynamic_pin_rows.append(row)

    def _refresh_accounts_tab(self, active_slot: "AccountSlot") -> None:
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
            short_mp = a.mount_dir.replace(str(HOME), "~")
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(a.email or a.short_title),
                subtitle=GLib.markup_escape_text(f"{short_mp}  ·  {q_str}"),
            )
            row.add_prefix(_make_avatar_badge(a.avatar_letter, a.color_key, "avatar-badge-lg"))

            # Selector de color pastel por cuenta (6 puntos clicables)
            swatch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            swatch_box.set_valign(Gtk.Align.CENTER)
            swatch_box.set_margin_end(6)
            for pkey in PALETTE_ORDER:
                pmeta = ACCOUNT_PALETTE[pkey]
                sw = Gtk.Button(tooltip_text=f"Color {pmeta['name']}")
                sw.add_css_class("swatch-btn")
                sw.add_css_class(f"acc-{pkey}")
                if pkey == a.color_key:
                    sw.add_css_class("swatch-active")
                sw.set_valign(Gtk.Align.CENTER)
                sw.connect("clicked", lambda _b, aid=a.id, ck=pkey: self._on_swatch_clicked(aid, ck))
                swatch_box.append(sw)
            row.add_suffix(swatch_box)

            if a.id != active_slot.account.id:
                btn_sel = Gtk.Button(label="Ver")
                btn_sel.set_valign(Gtk.Align.CENTER)
                btn_sel.connect("clicked", lambda _b, aid=a.id: self._on_switch_account_clicked(aid))
                row.add_suffix(btn_sel)

            btn_dir = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Abrir carpeta en Nautilus")
            btn_dir.add_css_class("flat")
            btn_dir.set_valign(Gtk.Align.CENTER)
            btn_dir.connect("clicked", lambda _b, aid=a.id: self.app_ref.open_mount_folder(aid))
            row.add_suffix(btn_dir)

            if total_accounts > 1 and a.id != "gdrive":
                btn_rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Desvincular cuenta")
                btn_rm.add_css_class("flat")
                btn_rm.set_valign(Gtk.Align.CENTER)
                btn_rm.connect(
                    "clicked",
                    lambda _b, aid=a.id, t=(a.email or a.short_title): self._confirm_remove_account(aid, t),
                )
                row.add_suffix(btn_rm)

            self.grp_accounts_list.add(row)
            self._dynamic_account_rows.append(row)

        eng = active_slot.engine
        acc = active_slot.account
        self.grp_quota.set_title(f"Almacenamiento — {acc.email or acc.short_title}")

        q = eng.quota or {}
        used = q.get("used")
        total = q.get("total")
        free = q.get("free")
        trashed = q.get("trashed")
        if used is not None and total:
            pct = (float(used) / float(total)) * 100.0
            self.row_quota.set_title(f"{format_bytes(used)} usados de {format_bytes(total)} ({pct:.1f}%)")
            sub = f"Disponible: {format_bytes(free)}"
            if trashed is not None:
                sub += f"  ·  Papelera: {format_bytes(trashed)}"
            self.row_quota.set_subtitle(sub)
            self.quota_bar.set_fraction(max(0.0, min(1.0, float(used) / float(total))))
        else:
            self.row_quota.set_title("Cuota no disponible")
            self.row_quota.set_subtitle("Se consulta automáticamente al conectar con Google Drive")
            self.quota_bar.set_fraction(0.0)

        self.row_remote.set_title(GLib.markup_escape_text(f"Sección rclone: [{acc.remote_name}]"))
        self.row_remote.set_subtitle(
            GLib.markup_escape_text(
                f"{acc.display_name} ({acc.email})" if acc.email else self.app_ref.settings.rclone_config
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
            self.row_token_meta.set_subtitle(eng.auth_url or "Servidor local activo en 127.0.0.1")
        else:
            exp = (tok.get("expiry") or "")[:19].replace("T", " ")
            self.row_token_meta.set_title(f"Credenciales activas · {client_note}")
            self.row_token_meta.set_subtitle(f"Renovación automática activa (última validez: {exp or 'auto'})")

    # ------------------------------------------------------------------
    # Manejadores de acciones
    # ------------------------------------------------------------------

    def _on_swatch_clicked(self, account_id: str, color_key: str) -> None:
        self.app_ref.set_account_accent_color(account_id, color_key)
        self.refresh_all()

    def _confirm_remove_account(self, account_id: str, title: str) -> None:
        dlg = Adw.AlertDialog.new(
            f"¿Desvincular {title}?",
            (
                "Se desmontará su carpeta local y se eliminará la credencial de este equipo. "
                "Tus archivos en Google Drive permanecerán intactos."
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
        if slot is None:
            return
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
        if slot is None:
            return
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
        if slot is None:
            return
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
        if slot is None:
            return
        self.app_ref.refresh_remote(slot.account.id)
        self.show_toast(f"Buscando cambios en {slot.account.email or slot.account.short_title}…")

    def _on_clear_cache_clicked(self, _btn: Gtk.Button) -> None:
        slot = self._active_slot()
        if slot is None:
            return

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
        if slot is None:
            return
        dlg = Gtk.FileDialog()
        dlg.set_title("Seleccionar carpeta sin conexión" if folder else "Seleccionar archivo sin conexión")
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
            self.show_toast("Selecciona una ruta dentro de alguna carpeta de Google Drive")
            return
        slot.cache_manager.pin_paths([path])
        self.show_toast(f"Fijado sin conexión: {os.path.basename(path)}")

    def _on_save_settings(self, _btn: Gtk.Button) -> None:
        if self._updating_controls:
            return
        slot = self._active_slot()
        if slot is None:
            return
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
                self.show_toast(f"Ajustes guardados y unidad {acc.short_title} remontada")
                return
            try:
                slot.engine.rc_call("core/bwlimit", {"rate": new_bw or "off"})
            except Exception:
                pass
        self.show_toast("Ajustes guardados")

    def _on_copy_logs(self, _btn: Gtk.Button) -> None:
        slot = self._active_slot()
        if slot is None:
            return
        txt = "\n".join(slot.engine.logs)
        self.app_ref.copy_text_to_clipboard(txt)
        self.show_toast("Registro copiado al portapapeles")
