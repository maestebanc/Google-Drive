"""Icono multicuenta en la barra superior de GNOME con iconos simbólicos nativos (Papirus / GNOME)."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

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


STATE_SYMBOLIC_ICON = {
    STATE_MOUNTED: "emblem-ok-symbolic",
    STATE_SYNCING: "emblem-synchronizing-symbolic",
    STATE_STARTING: "emblem-synchronizing-symbolic",
    STATE_PAUSED: "media-playback-pause-symbolic",
    STATE_AUTH_REQUIRED: "dialog-warning-symbolic",
    STATE_AUTH_IN_PROGRESS: "dialog-password-symbolic",
    STATE_ERROR: "dialog-error-symbolic",
    STATE_STOPPED: "network-offline-symbolic",
}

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


def _short_mount_display(mount_dir: str) -> str:
    home_str = str(HOME)
    if mount_dir.startswith(home_str + os.sep):
        return "~/" + mount_dir[len(home_str) + 1 :]
    return mount_dir


class GDriveDBusMenu(dbus.service.Object):
    """Menú D-Bus nativo usando `icon-name` simbólicos del tema activo (sin emojis)."""

    def __init__(self, bus: dbus.Bus, controller: "TrayController"):
        super().__init__(bus, "/MenuBar")
        self.controller = controller
        self.revision = 1
        self._actions: dict[int, tuple[str, str]] = {}
        self._item_props: dict[int, dbus.Dictionary] = {}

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
        icon_name: str = "",
        enabled: bool = True,
    ) -> tuple[Any, ...]:
        raw: dict[str, Any] = {
            "label": dbus.String(label),
            "enabled": dbus.Boolean(enabled),
            "visible": dbus.Boolean(True),
        }
        if icon_name:
            raw["icon-name"] = dbus.String(icon_name)
        props = dbus.Dictionary(raw, signature="sv")
        self._item_props[item_id] = props
        return (dbus.Int32(item_id), props, dbus.Array([], signature="v"))

    def _sep(self, item_id: int) -> tuple[Any, ...]:
        props = dbus.Dictionary(
            {"type": dbus.String("separator"), "visible": dbus.Boolean(True)},
            signature="sv",
        )
        self._item_props[item_id] = props
        return (dbus.Int32(item_id), props, dbus.Array([], signature="v"))

    def _append_account_section(
        self, items: list[tuple[Any, ...]], base_id: int, slot: "AccountSlot"
    ) -> None:
        acc = slot.account
        eng = slot.engine
        st = eng.state
        aid = acc.id
        st_icon = STATE_SYMBOLIC_ICON.get(st, "emblem-ok-symbolic")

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
        items.append(self._item(base_id + 1, f"{title_ident}{suffix}", icon_name=st_icon, enabled=True))

        if st in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            self._actions[base_id + 2] = ("reconnect", aid)
            items.append(
                self._item(
                    base_id + 2,
                    "Reconectar cuenta…",
                    icon_name="dialog-password-symbolic",
                )
            )

        self._actions[base_id + 3] = ("open_folder", aid)
        items.append(
            self._item(
                base_id + 3,
                f"Abrir {_short_mount_display(acc.mount_dir)}",
                icon_name="folder-open-symbolic",
            )
        )

        if st in (STATE_MOUNTED, STATE_SYNCING):
            self._actions[base_id + 4] = ("pause", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Pausar sincronización",
                    icon_name="media-playback-pause-symbolic",
                )
            )
        elif st == STATE_PAUSED:
            self._actions[base_id + 4] = ("resume", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Reanudar sincronización",
                    icon_name="media-playback-start-symbolic",
                )
            )
        elif st in (STATE_STOPPED, STATE_ERROR):
            self._actions[base_id + 4] = ("mount", aid)
            items.append(
                self._item(
                    base_id + 4,
                    "Conectar unidad",
                    icon_name="media-playback-start-symbolic",
                )
            )

    def _rebuild_items(self) -> list[tuple[Any, ...]]:
        self._actions.clear()
        self._item_props.clear()
        root_props = dbus.Dictionary({"children-display": dbus.String("submenu")}, signature="sv")
        self._item_props[0] = root_props

        slots = list(self.controller.app.slots.values())
        items: list[tuple[Any, ...]] = []

        for idx, slot in enumerate(slots, start=1):
            if idx > 1:
                items.append(self._sep(idx * 100))
            self._append_account_section(items, idx * 100 + 10, slot)

        items.append(self._sep(9000))
        self._actions[9001] = ("open_panel", "")
        items.append(self._item(9001, "Panel de Google Drive", icon_name="preferences-system-symbolic"))

        self._actions[9002] = ("open_web", "")
        items.append(self._item(9002, "Abrir en el navegador", icon_name="web-browser-symbolic"))

        self._actions[9003] = ("add_account", "")
        items.append(self._item(9003, "Añadir otra cuenta…", icon_name="list-add-symbolic"))

        items.append(self._sep(9004))
        self._actions[9005] = ("quit", "")
        items.append(self._item(9005, "Desmontar todo y salir", icon_name="system-shutdown-symbolic"))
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

        if any(st in (STATE_AUTH_REQUIRED, STATE_ERROR) for st in states):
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

            items = self.menu._rebuild_items()
            menu_sig = tuple(
                (
                    int(it[0]),
                    str(it[1].get("label", "")),
                    str(it[1].get("icon-name", "")),
                    bool(it[1].get("enabled", True)),
                )
                for it in items
            )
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
