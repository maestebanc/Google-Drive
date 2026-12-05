"""Icono en la barra superior de GNOME (StatusNotifierItem + DBusMenu)."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

from .config import DATA_DIR, format_bytes, format_speed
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
    from .app import GDriveApplication


STATE_LABELS = {
    STATE_MOUNTED: "● Google Drive — Sincronizado",
    STATE_SYNCING: "↻ Google Drive — Sincronizando…",
    STATE_STARTING: "⏳ Google Drive — Conectando…",
    STATE_PAUSED: "⏸ Google Drive — En pausa",
    STATE_AUTH_REQUIRED: "⚠️ Google Drive — Sesión caducada",
    STATE_AUTH_IN_PROGRESS: "🔑 Google Drive — Autorizando en navegador…",
    STATE_ERROR: "⚠️ Google Drive — Error de conexión",
    STATE_STOPPED: "○ Google Drive — Desmontado",
}


class GDriveDBusMenu(dbus.service.Object):
    """Implementación de `com.canonical.dbusmenu` para AppIndicator en GNOME."""

    def __init__(self, bus: dbus.Bus, controller: "TrayController"):
        super().__init__(bus, "/MenuBar")
        self.controller = controller
        self.revision = 1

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

    def _item(self, item_id: int, label: str, enabled: bool = True) -> tuple[Any, ...]:
        return (
            dbus.Int32(item_id),
            dbus.Dictionary(
                {
                    "label": dbus.String(label),
                    "enabled": dbus.Boolean(enabled),
                    "visible": dbus.Boolean(True),
                },
                signature="sv",
            ),
            dbus.Array([], signature="v"),
        )

    def _sep(self, item_id: int) -> tuple[Any, ...]:
        return (
            dbus.Int32(item_id),
            dbus.Dictionary({"type": dbus.String("separator"), "visible": dbus.Boolean(True)}, signature="sv"),
            dbus.Array([], signature="v"),
        )

    @dbus.service.method("com.canonical.dbusmenu", in_signature="iias", out_signature="u(ia{sv}av)")
    def GetLayout(self, _parent_id: int, _recursion_depth: int, _prop_names: list[str]) -> tuple[Any, ...]:
        app = self.controller.app
        eng = app.engine
        state = eng.state

        header_lbl = STATE_LABELS.get(state, "Google Drive")
        quota = eng.quota or {}
        used_q = quota.get("used")
        total_q = quota.get("total")
        if used_q is not None and total_q:
            pct = int(round((float(used_q) / float(total_q)) * 100))
            quota_lbl = f"Espacio Drive: {format_bytes(used_q)} de {format_bytes(total_q)} ({pct}%)"
        elif used_q is not None:
            quota_lbl = f"Espacio usado en Drive: {format_bytes(used_q)}"
        else:
            quota_lbl = "Espacio Drive: sin datos aún"

        speed = (eng.stats or {}).get("speed") or 0.0
        disk_cache, _files_cnt = app.cache_manager.get_effective_cache_usage()
        pinned_cnt = len(app.cache_manager.pinned)
        perf_lbl = f"Red: {format_speed(speed)}  ·  Caché: {format_bytes(disk_cache)}  ·  Fijados: {pinned_cnt}"

        items: list[tuple[Any, ...]] = [
            self._item(1, header_lbl, enabled=False),
            self._item(2, quota_lbl, enabled=False),
            self._item(3, perf_lbl, enabled=False),
            self._sep(4),
        ]

        if state in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            lbl_auth = (
                "⏳ Autorizando en el navegador… (abrir enlace)"
                if state == STATE_AUTH_IN_PROGRESS
                else "🔑 Reconectar cuenta de Google ahora…"
            )
            items.append(self._item(10, lbl_auth, enabled=True))
            items.append(self._sep(100))

        items.extend(
            [
                self._item(11, "🪟 Abrir panel de Google Drive"),
                self._item(12, "📂 Abrir carpeta ~/Google Drive"),
                self._item(13, "🌐 Abrir Google Drive en la web"),
                self._sep(14),
            ]
        )

        if state in (STATE_MOUNTED, STATE_SYNCING):
            items.append(self._item(15, "⏸ Pausar sincronización"))
            items.append(self._item(16, "🔄 Buscar cambios ahora"))
        elif state == STATE_PAUSED:
            items.append(self._item(15, "▶️ Reanudar sincronización"))
        elif state in (STATE_STOPPED, STATE_ERROR):
            items.append(self._item(15, "▶️ Conectar y montar unidad"))

        if state not in (STATE_AUTH_REQUIRED, STATE_AUTH_IN_PROGRESS):
            items.append(self._item(10, "🔑 Renovar sesión OAuth…"))

        items.extend(
            [
                self._sep(17),
                self._item(18, "⏻ Desmontar y salir"),
            ]
        )

        layout = (
            dbus.Int32(0),
            dbus.Dictionary({"children-display": dbus.String("submenu")}, signature="sv"),
            dbus.Array(items, signature="(ia{sv}av)"),
        )
        return (dbus.UInt32(self.revision), layout)

    @dbus.service.method("com.canonical.dbusmenu", in_signature="aias", out_signature="a(ia{sv})")
    def GetGroupProperties(self, _ids: list[int], _prop_names: list[str]) -> Any:
        return dbus.Array([], signature="(ia{sv})")

    @dbus.service.method("com.canonical.dbusmenu", in_signature="isvu")
    def Event(self, item_id: int, event_id: str, _data: Any, _timestamp: int) -> None:
        if event_id != "clicked":
            return
        GLib.idle_add(self.controller.handle_menu_click, int(item_id))

    @dbus.service.signal("com.canonical.dbusmenu", signature="ui")
    def LayoutUpdated(self, revision: int, parent: int) -> None:
        pass


class GDriveStatusNotifierItem(dbus.service.Object):
    """Implementación de `org.kde.StatusNotifierItem`."""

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
        eng = self.controller.app.engine
        st = eng.state
        speed = (eng.stats or {}).get("speed") or 0.0
        hydrating_cnt = len(self.controller.app.cache_manager.hydrating)

        if st in (STATE_AUTH_REQUIRED, STATE_ERROR):
            icon = "gdrive-tray-error"
            label = "⚠️ Drive"
            status = "NeedsAttention"
        elif st in (STATE_SYNCING, STATE_STARTING, STATE_AUTH_IN_PROGRESS) or hydrating_cnt > 0:
            icon = "gdrive-tray-sync"
            label = f"↻ {format_speed(speed)}" if speed > 1024 else "↻"
            status = "Active"
        elif st == STATE_PAUSED:
            icon = "gdrive-tray-paused"
            label = "⏸"
            status = "Active"
        elif st == STATE_STOPPED:
            icon = "gdrive-tray-paused"
            label = ""
            status = "Passive"
        else:
            icon = "gdrive-tray-ok"
            label = ""
            status = "Active"

        return {
            "Category": dbus.String("ApplicationStatus"),
            "Id": dbus.String("gdrive-desktop"),
            "Title": dbus.String(STATE_LABELS.get(st, "Google Drive")),
            "Status": dbus.String(status),
            "IconName": dbus.String(icon),
            "IconThemePath": dbus.String(str(DATA_DIR / "icons")),
            "Menu": dbus.ObjectPath("/MenuBar"),
            "ItemIsMenu": dbus.Boolean(False),
            "XAyatanaLabel": dbus.String(label),
        }

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, _iface: str, name: str) -> Any:
        props = self._props()
        if name in props:
            return props[name]
        raise dbus.exceptions.DBusException(f"Unknown property {name}")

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
        GLib.idle_add(self.controller.app.open_mount_folder)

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
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SessionBus()
        self._bus_name = dbus.service.BusName(
            f"org.freedesktop.StatusNotifierItem-{GLib.get_real_time() % 1000000}",
            self.bus,
        )
        self.menu = GDriveDBusMenu(self.bus, self)
        self.sni = GDriveStatusNotifierItem(self.bus, self)
        self._register_with_watcher()

        # Re-registrar automáticamente si GNOME Shell reinicia StatusNotifierWatcher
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
            self.menu.revision += 1
            self.menu.LayoutUpdated(self.menu.revision, 0)
            self.sni.NewIcon()
            self.sni.NewTitle()
        except Exception:
            pass

    def handle_menu_click(self, item_id: int) -> bool:
        eng = self.app.engine
        if item_id == 10:
            self.app.present_main_window()
            self.app.trigger_oauth_reconnect()
        elif item_id == 11:
            self.app.present_main_window()
        elif item_id == 12:
            self.app.open_mount_folder()
        elif item_id == 13:
            self.app.open_uri("https://drive.google.com/drive/my-drive")
        elif item_id == 15:
            if eng.state in (STATE_MOUNTED, STATE_SYNCING):
                self.app.pause_all()
            elif eng.state == STATE_PAUSED:
                self.app.resume_all()
            else:
                eng.start_mount()
        elif item_id == 16:
            self.app.refresh_remote()
        elif item_id == 18:
            self.app.quit_daemon()
        return False
