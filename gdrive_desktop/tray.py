"""Icono y menú multicuenta en la barra superior de GNOME con iconos vectoriales pastel por cuenta."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

import dbus
import dbus.mainloop.glib
import dbus.service
import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from .config import DATA_DIR, HOME, format_bytes, format_speed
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


STATE_SHORT_TEXT = {
    STATE_MOUNTED: "Sincronizado",
    STATE_SYNCING: "Sincronizando…",
    STATE_STARTING: "Conectando…",
    STATE_PAUSED: "En pausa",
    STATE_AUTH_REQUIRED: "Sesión caducada",
    STATE_AUTH_IN_PROGRESS: "Autorizando…",
    STATE_ERROR: "Error",
    STATE_STOPPED: "Desmontado",
}

_ICON_PNG_CACHE: dict[tuple[str, str], dbus.Array] = {}


def _svg_for_menu_icon(kind: str, color: str) -> str:
    if kind == "status_ok":
        body = f"""
        <circle cx="12" cy="12" r="9.5" fill="{color}" fill-opacity="0.22" stroke="{color}" stroke-width="1.9"/>
        <path d="M8.2 12.3 l2.5 2.5 l5.2 -5.4" fill="none" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        """
    elif kind == "status_sync":
        body = f"""
        <circle cx="12" cy="12" r="9.5" fill="{color}" fill-opacity="0.20" stroke="{color}" stroke-width="1.6" stroke-opacity="0.45"/>
        <path d="M7.5 12 a4.5 4.5 0 0 1 7.6 -3.2 M16.5 12 a4.5 4.5 0 0 1 -7.6 3.2" fill="none" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>
        <polygon points="15.3,6.2 16.8,9.8 13.1,9.3" fill="{color}"/>
        <polygon points="8.7,17.8 7.2,14.2 10.9,14.7" fill="{color}"/>
        """
    elif kind == "status_paused":
        body = f"""
        <circle cx="12" cy="12" r="9.5" fill="{color}" fill-opacity="0.16" stroke="{color}" stroke-width="1.8" stroke-opacity="0.75"/>
        <rect x="9.2" y="8.3" width="2.1" height="7.4" rx="1" fill="{color}"/>
        <rect x="12.7" y="8.3" width="2.1" height="7.4" rx="1" fill="{color}"/>
        """
    elif kind == "status_warn":
        body = """
        <circle cx="12" cy="12" r="9.5" fill="#f7768e" fill-opacity="0.24" stroke="#f7768e" stroke-width="1.9"/>
        <rect x="11" y="7" width="2" height="6.2" rx="1" fill="#f7768e"/>
        <circle cx="12" cy="16" r="1.2" fill="#f7768e"/>
        """
    elif kind == "folder":
        body = f"""
        <path d="M3 7.2 C3 5.9 4.0 5 5.2 5 H9.4 L11.4 7.2 H18.8 C20.0 7.2 21 8.2 21 9.4 V17.5 C21 18.8 20.0 19.8 18.8 19.8 H5.2 C4.0 19.8 3 18.8 3 17.5 Z" fill="{color}" fill-opacity="0.34"/>
        <rect x="3" y="8.6" width="18" height="11.2" rx="2.4" fill="{color}" fill-opacity="0.90"/>
        """
    elif kind == "pause":
        body = f"""
        <rect x="7.2" y="5.5" width="3.3" height="13" rx="1.5" fill="{color}" fill-opacity="0.88"/>
        <rect x="13.5" y="5.5" width="3.3" height="13" rx="1.5" fill="{color}" fill-opacity="0.88"/>
        """
    elif kind == "play":
        body = f"""
        <path d="M7.5 5.6 L18.2 12 L7.5 18.4 Z" fill="{color}" stroke="{color}" stroke-width="1.4" stroke-linejoin="round"/>
        """
    elif kind == "key":
        body = """
        <circle cx="8.5" cy="12" r="4.2" fill="#e0af68" fill-opacity="0.22" stroke="#e0af68" stroke-width="2"/>
        <path d="M12.7 12 H20 M17 12 V15 M19.5 12 V14.5" fill="none" stroke="#e0af68" stroke-width="2" stroke-linecap="round"/>
        """
    elif kind == "panel":
        body = """
        <rect x="3.5" y="3.5" width="7.2" height="7.2" rx="2" fill="#9aa5ce" fill-opacity="0.92"/>
        <rect x="13.3" y="3.5" width="7.2" height="7.2" rx="2" fill="#7aa2f7" fill-opacity="0.85"/>
        <rect x="3.5" y="13.3" width="7.2" height="7.2" rx="2" fill="#7aa2f7" fill-opacity="0.55"/>
        <rect x="13.3" y="13.3" width="7.2" height="7.2" rx="2" fill="#9aa5ce" fill-opacity="0.70"/>
        """
    elif kind == "globe":
        body = """
        <circle cx="12" cy="12" r="8.8" fill="#7dcfff" fill-opacity="0.14" stroke="#7dcfff" stroke-width="1.8"/>
        <ellipse cx="12" cy="12" rx="4.2" ry="8.8" fill="none" stroke="#7dcfff" stroke-width="1.5"/>
        <line x1="3.5" y1="12" x2="20.5" y2="12" stroke="#7dcfff" stroke-width="1.5"/>
        """
    elif kind == "add":
        body = """
        <circle cx="12" cy="12" r="9" fill="#9ece6a" fill-opacity="0.18" stroke="#9ece6a" stroke-width="1.8"/>
        <path d="M12 7.8 V16.2 M7.8 12 H16.2" fill="none" stroke="#9ece6a" stroke-width="2.1" stroke-linecap="round"/>
        """
    else:  # power
        body = """
        <path d="M12 4.5 V11.5" fill="none" stroke="#f7768e" stroke-width="2.1" stroke-linecap="round"/>
        <path d="M7.3 7.2 A 7.2 7.2 0 1 0 16.7 7.2" fill="none" stroke="#f7768e" stroke-width="2.0" stroke-linecap="round"/>
        """
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="32" height="32">{body}</svg>'


def render_menu_icon_bytes(kind: str, color: str = "#7aa2f7") -> dbus.Array | None:
    key = (kind, color)
    cached = _ICON_PNG_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        svg = _svg_for_menu_icon(kind, color)
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(svg.encode("utf-8")))
        pb = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, 32, 32, True, None)
        ok, buf = pb.save_to_bufferv("png", [], [])
        if ok:
            arr = dbus.Array(buf, signature="y")
            _ICON_PNG_CACHE[key] = arr
            return arr
    except Exception:
        pass
    return None


def _short_mount_display(mount_dir: str) -> str:
    home_str = str(HOME)
    if mount_dir.startswith(home_str + os.sep):
        return "~/" + mount_dir[len(home_str) + 1 :]
    return mount_dir


class GDriveDBusMenu(dbus.service.Object):
    """Menú D-Bus nativo con iconos vectoriales coloreados por cuenta."""

    def __init__(self, bus: dbus.Bus, controller: "TrayController"):
        super().__init__(bus, "/MenuBar")
        self.controller = controller
        self.revision = 1
        self._actions: dict[int, tuple[str, str]] = {}
        self._item_props: dict[int, dbus.Dictionary] = {}
        self._item_sig: list[tuple[int, str, str, str, bool]] = []

    @dbus.service.method("org.freedesktop.DBus.Introspectable", out_signature="s")
    def Introspect(self) -> str:
        return """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.freedesktop.DBus.Introspectable">
    <method name="Introspect">
      <arg name="data" direction="out" type="s"/>
    </method>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u" direction="out"/>
      <arg name="parent" type="i" direction="out"/>
    </signal>
  </interface>
</node>"""

    @dbus.service.method("com.canonical.dbusmenu", in_signature="i", out_signature="b")
    def AboutToShow(self, _id: int) -> bool:
        return True

    def _item(
        self,
        item_id: int,
        label: str,
        icon_kind: str = "",
        icon_color: str = "#7aa2f7",
        enabled: bool = True,
    ) -> tuple[Any, ...]:
        raw: dict[str, Any] = {
            "label": dbus.String(label),
            "enabled": dbus.Boolean(enabled),
            "visible": dbus.Boolean(True),
        }
        if icon_kind:
            png_arr = render_menu_icon_bytes(icon_kind, icon_color)
            if png_arr is not None:
                raw["icon-data"] = png_arr
        props = dbus.Dictionary(raw, signature="sv")
        self._item_props[item_id] = props
        self._item_sig.append((item_id, label, icon_kind, icon_color, enabled))
        return (dbus.Int32(item_id), props, dbus.Array([], signature="v"))

    def _sep(self, item_id: int) -> tuple[Any, ...]:
        props = dbus.Dictionary(
            {"type": dbus.String("separator"), "visible": dbus.Boolean(True)},
            signature="sv",
        )
        self._item_props[item_id] = props
        self._item_sig.append((item_id, "---", "", "", True))
        return (dbus.Int32(item_id), props, dbus.Array([], signature="v"))

    def _append_account_section(
        self, items: list[tuple[Any, ...]], base_id: int, slot: "AccountSlot"
    ) -> None:
        acc = slot.account
        eng = slot.engine
        st = eng.state
        aid = acc.id
        accent = acc.accent_hex

        if st in (STATE_AUTH_REQUIRED, STATE_ERROR):
            st_kind = "status_warn"
        elif st in (STATE_SYNCING, STATE_STARTING, STATE_AUTH_IN_PROGRESS):
            st_kind = "status_sync"
        elif st in (STATE_PAUSED, STATE_STOPPED):
            st_kind = "status_paused"
        else:
            st_kind = "status_ok"

        title_ident = acc.email or acc.short_title
        speed = float((eng.stats or {}).get("speed") or 0.0)
        quota = eng.quota or {}
        used_q = quota.get("used")
        total_q = quota.get("total")

        if st == STATE_SYNCING and speed > 1024:
            suffix = f"  ·  {format_speed(speed)}"
        elif used_q is not None and total_q:
            suffix = f"  ·  {format_bytes(used_q)} / {format_bytes(total_q)}"
        else:
            suffix = f"  ·  {STATE_SHORT_TEXT.get(st, st)}"

        self._actions[base_id + 1] = ("select_panel", aid)
        items.append(
            self._item(
                base_id + 1,
                f"{title_ident}{suffix}",
                icon_kind=st_kind,
                icon_color=accent,
                enabled=True,
            )
        )

        if st in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            self._actions[base_id + 2] = ("reconnect", aid)
            items.append(
                self._item(
                    base_id + 2,
                    "Reconectar cuenta…",
                    icon_kind="key",
                    icon_color="#e0af68",
                )
            )

        self._actions[base_id + 3] = ("open_folder", aid)
        items.append(
            self._item(
                base_id + 3,
                f"Abrir {_short_mount_display(acc.mount_dir)}",
                icon_kind="folder",
                icon_color=accent,
            )
        )

        if st in (STATE_MOUNTED, STATE_SYNCING):
            self._actions[base_id + 4] = ("pause", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Pausar sincronización",
                    icon_kind="pause",
                    icon_color="#e0af68",
                )
            )
        elif st == STATE_PAUSED:
            self._actions[base_id + 4] = ("resume", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Reanudar sincronización",
                    icon_kind="play",
                    icon_color="#9ece6a",
                )
            )
        elif st in (STATE_STOPPED, STATE_ERROR):
            self._actions[base_id + 4] = ("mount", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Conectar unidad",
                    icon_kind="play",
                    icon_color="#9ece6a",
                )
            )

    def _rebuild_items(self) -> list[tuple[Any, ...]]:
        self._actions.clear()
        self._item_props.clear()
        self._item_sig.clear()
        root_props = dbus.Dictionary({"children-display": dbus.String("submenu")}, signature="sv")
        self._item_props[0] = root_props

        slots = list(self.controller.app.slots.values())
        items: list[tuple[Any, ...]] = []

        if not slots:
            self._actions[10] = ("open_panel", "")
            items.append(self._item(10, "Configurar primera cuenta…", icon_kind="add"))
            items.append(self._sep(9004))
            self._actions[9005] = ("quit", "")
            items.append(self._item(9005, "Salir", icon_kind="power"))
            return items

        for idx, slot in enumerate(slots, start=1):
            if idx > 1:
                items.append(self._sep(idx * 100))
            self._append_account_section(items, idx * 100 + 10, slot)

        items.append(self._sep(9000))
        self._actions[9001] = ("open_panel", "")
        items.append(self._item(9001, "Panel de Google Drive", icon_kind="panel"))

        self._actions[9002] = ("open_web", "")
        items.append(self._item(9002, "Abrir en el navegador", icon_kind="globe"))

        self._actions[9003] = ("add_account", "")
        items.append(self._item(9003, "Añadir otra cuenta…", icon_kind="add"))

        items.append(self._sep(9004))
        self._actions[9005] = ("quit", "")
        items.append(self._item(9005, "Desmontar todo y salir", icon_kind="power"))
        return items

    @dbus.service.method("com.canonical.dbusmenu", in_signature="iias", out_signature="u(ia{sv}av)")
    def GetLayout(self, _parent_id: int, _recursion_depth: int, _prop_names: list[str]) -> tuple[Any, ...]:
        items = self._rebuild_items()
        layout = (
            dbus.Int32(0),
            self._item_props[0],
            dbus.Array(items, signature="(ia{sv}av)"),
        )
        return (dbus.UInt32(self.revision), layout)

    @dbus.service.method("com.canonical.dbusmenu", in_signature="aias", out_signature="a(ia{sv})")
    def GetGroupProperties(self, ids: list[int], _prop_names: list[str]) -> Any:
        if not self._item_props:
            self._rebuild_items()
        out = []
        for raw_id in ids:
            iid = int(raw_id)
            if iid in self._item_props:
                out.append((dbus.Int32(iid), self._item_props[iid]))
        return dbus.Array(out, signature="(ia{sv})")

    @dbus.service.method("com.canonical.dbusmenu", in_signature="isvu")
    def Event(self, item_id: int, event_id: str, _data: Any, _timestamp: int) -> None:
        if event_id != "clicked":
            return
        act = self._actions.get(int(item_id))
        if act:
            GLib.idle_add(self.controller.dispatch_action, act[0], act[1])

    @dbus.service.signal("com.canonical.dbusmenu", signature="ui")
    def LayoutUpdated(self, revision: int, parent: int) -> None:
        pass


class GDriveStatusNotifierItem(dbus.service.Object):
    """Implementación global de `org.kde.StatusNotifierItem`."""

    def __init__(self, bus: dbus.Bus, controller: "TrayController"):
        super().__init__(bus, "/StatusNotifierItem")
        self.controller = controller

    @dbus.service.method("org.freedesktop.DBus.Introspectable", out_signature="s")
    def Introspect(self) -> str:
        return """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.freedesktop.DBus.Introspectable">
    <method name="Introspect">
      <arg name="data" direction="out" type="s"/>
    </method>
  </interface>
  <interface name="org.freedesktop.DBus.Properties">
    <method name="Get">
      <arg name="interface" direction="in" type="s"/>
      <arg name="propname" direction="in" type="s"/>
      <arg name="value" direction="out" type="v"/>
    </method>
    <method name="GetAll">
      <arg name="interface" direction="in" type="s"/>
      <arg name="props" direction="out" type="a{sv}"/>
    </method>
  </interface>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="XAyatanaLabel" type="s" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <signal name="NewIcon"/>
    <signal name="NewTitle"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>"""

    def _props(self) -> dict[str, Any]:
        slots = list(self.controller.app.slots.values())
        states = [s.engine.state for s in slots]
        any_hydrating = any(bool(s.cache_manager.hydrating) for s in slots)

        if not slots:
            icon = "gdrive-tray-paused"
            status = "Active"
            title = "Google Drive — Pendiente de configurar"
        elif any(st in (STATE_AUTH_REQUIRED, STATE_ERROR) for st in states):
            icon = "gdrive-tray-error"
            status = "NeedsAttention"
            title = "Google Drive — Atención requerida"
        elif any(st in (STATE_SYNCING, STATE_STARTING, STATE_AUTH_IN_PROGRESS) for st in states) or any_hydrating:
            icon = "gdrive-tray-sync"
            status = "Active"
            title = "Google Drive — Sincronizando…"
        elif states and all(st in (STATE_PAUSED, STATE_STOPPED) for st in states):
            icon = "gdrive-tray-paused"
            status = "Active"
            title = "Google Drive — En pausa"
        else:
            icon = "gdrive-tray-ok"
            status = "Active"
            title = f"Google Drive ({len(slots)} cuenta{'s' if len(slots) != 1 else ''})"

        return {
            "Category": dbus.String("ApplicationStatus"),
            "Id": dbus.String("gdrive-desktop"),
            "Title": dbus.String(title),
            "Status": dbus.String(status),
            "IconName": dbus.String(icon),
            "IconPixmap": dbus.Array([], signature="(iiay)"),
            "IconAccessibleDesc": dbus.String(title),
            "IconThemePath": dbus.String(str(DATA_DIR / "icons")),
            "Menu": dbus.ObjectPath("/MenuBar"),
            "ItemIsMenu": dbus.Boolean(True),
            "XAyatanaLabel": dbus.String(""),
        }

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, _iface: str, name: str) -> Any:
        props = self._props()
        if name in props:
            return props[name]
        return dbus.String("")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, _iface: str) -> Any:
        return dbus.Dictionary(self._props(), signature="sv")

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii")
    def Activate(self, _x: int, _y: int) -> None:
        GLib.idle_add(self.controller.app.present_main_window)

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii")
    def ContextMenu(self, _x: int, _y: int) -> None:
        pass

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii")
    def SecondaryActivate(self, _x: int, _y: int) -> None:
        GLib.idle_add(self.controller.app.present_main_window)

    @dbus.service.signal("org.kde.StatusNotifierItem")
    def NewIcon(self) -> None:
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem")
    def NewTitle(self) -> None:
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem", signature="s")
    def NewStatus(self, status: str) -> None:
        pass


class TrayController:
    """Controlador de bandeja del sistema conectado a `GDriveApplication`."""

    def __init__(self, app: "GDriveApplication"):
        self.app = app
        self._last_icon_sig: tuple[str, str, str] | None = None
        self._last_menu_sig: tuple[Any, ...] | None = None

        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SessionBus()
        self._bus_name = dbus.service.BusName(
            f"org.freedesktop.StatusNotifierItem-{GLib.get_real_time() % 1000000}",
            self.bus,
        )
        self.menu = GDriveDBusMenu(self.bus, self)
        self.sni = GDriveStatusNotifierItem(self.bus, self)
        self._register_with_watcher()

        self.bus.add_signal_receiver(
            self._on_watcher_owner_changed,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            arg0="org.kde.StatusNotifierWatcher",
        )

    def _register_with_watcher(self) -> None:
        try:
            watcher = self.bus.get_object("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher")
            iface = dbus.Interface(watcher, "org.kde.StatusNotifierWatcher")
            iface.RegisterStatusNotifierItem(self._bus_name.get_name())
        except Exception as exc:
            print(f"[tray] Aviso al registrar StatusNotifierItem: {exc}", file=sys.stderr)

    def _on_watcher_owner_changed(self, _name: str, _old: str, new_owner: str) -> None:
        if new_owner:
            self._register_with_watcher()

    def refresh(self) -> None:
        try:
            props = self.sni._props()
            icon_sig = (str(props["IconName"]), str(props["Title"]), str(props["Status"]))
            if icon_sig != self._last_icon_sig:
                prev_icon = self._last_icon_sig[0] if self._last_icon_sig else None
                prev_title = self._last_icon_sig[1] if self._last_icon_sig else None
                self._last_icon_sig = icon_sig
                if icon_sig[0] != prev_icon:
                    self.sni.NewIcon()
                if icon_sig[1] != prev_title:
                    self.sni.NewTitle()

            self.menu._rebuild_items()
            menu_sig = tuple(self.menu._item_sig)
            if menu_sig != self._last_menu_sig:
                self._last_menu_sig = menu_sig
                self.menu.revision += 1
                self.menu.LayoutUpdated(self.menu.revision, 0)
        except Exception:
            pass

    def dispatch_action(self, action: str, account_id: str) -> bool:
        app = self.app
        if action == "open_panel":
            app.present_main_window()
        elif action == "select_panel":
            app.select_active_account(account_id)
            app.present_main_window()
        elif action == "add_account":
            app.present_main_window(open_add_dialog=True)
        elif action == "open_folder":
            app.open_mount_folder(account_id)
        elif action == "open_web":
            app.open_uri("https://drive.google.com/drive/my-drive")
        elif action == "reconnect":
            app.select_active_account(account_id)
            app.present_main_window()
            app.trigger_oauth_reconnect(account_id)
        elif action == "pause":
            app.pause_account(account_id)
        elif action == "resume":
            app.resume_account(account_id)
        elif action == "mount":
            slot = app.get_slot(account_id)
            if slot:
                slot.engine.start_mount()
        elif action == "refresh":
            app.refresh_remote(account_id)
        elif action == "quit":
            app.quit_daemon()
        return False
