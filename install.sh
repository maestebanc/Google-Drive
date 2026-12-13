#!/usr/bin/env bash
# Instalador universal desde cero para Google Drive para Linux (GNOME / GTK4 / Nautilus)
# Soporta Fedora/RHEL (dnf), Ubuntu/Debian/Mint/Pop!_OS (apt), Arch/Manjaro (pacman) y openSUSE (zypper).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_LIB_DIR="$HOME/.local/lib/gdrive-desktop"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
ICON_BASE="$HOME/.local/share/icons/hicolor/scalable"
NAUTILUS_EXT_DIR="$HOME/.local/share/nautilus-python/extensions"
SYSTEMD_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$HOME/.config/gdrive-desktop/backup"

DEV_LINK=0
SKIP_DEPS=0
for arg in "$@"; do
  case "$arg" in
    --dev) DEV_LINK=1 ;;
    --skip-deps) SKIP_DEPS=1 ;;
  esac
done

echo "==> Instalando Google Drive para Linux (v1.1.0)"

# ------------------------------------------------------------------
# 1. Comprobación e instalación automática de dependencias del sistema
# ------------------------------------------------------------------
check_runtime_deps() {
  command -v python3 >/dev/null 2>&1 || return 1
  command -v fusermount3 >/dev/null 2>&1 || command -v fusermount >/dev/null 2>&1 || return 1
  command -v notify-send >/dev/null 2>&1 || return 1

  python3 - <<'PY' >/dev/null 2>&1 || return 1
import dbus
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Adw, GdkPixbuf
PY

  # Comprobar soporte nautilus-python sin disparar SIGPIPE bajo pipefail
  if [ ! -d /usr/share/nautilus-python ] \
     && ! compgen -G "/usr/lib*/nautilus/extensions-*/*nautilus-python*.so*" >/dev/null \
     && ! compgen -G "/usr/lib/*-linux-gnu/nautilus/extensions-*/*nautilus-python*.so*" >/dev/null; then
    return 1
  fi

  # Comprobar extensión AppIndicator de GNOME si gnome-extensions está presente
  if command -v gnome-extensions >/dev/null 2>&1; then
    local ext_list
    ext_list="$(gnome-extensions list 2>/dev/null || true)"
    if ! printf '%s\n' "$ext_list" | grep -E '^(appindicatorsupport@rgcjonas\.gmail\.com|ubuntu-appindicators@ubuntu\.com)$' >/dev/null; then
      return 1
    fi
  fi

  return 0
}

install_system_deps() {
  echo "==> Instalando paquetes del sistema necesarios para GNOME / GTK4 / FUSE3 / Nautilus…"
  if command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y \
      python3 python3-gobject gtk4 libadwaita gdk-pixbuf2 python3-dbus \
      fuse3 nautilus-python libnotify gnome-shell-extension-appindicator curl unzip
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y \
      python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gdkpixbuf-2.0 \
      python3-dbus fuse3 python3-nautilus libnotify-bin \
      gnome-shell-extension-appindicator curl unzip
  elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm \
      python python-gobject gtk4 libadwaita gdk-pixbuf2 python-dbus \
      fuse3 nautilus-python libnotify libappindicator-gtk3 curl unzip
    # En Arch la extensión puede llamarse gnome-shell-extension-appindicator
    sudo pacman -S --needed --noconfirm gnome-shell-extension-appindicator 2>/dev/null || true
  elif command -v zypper >/dev/null 2>&1; then
    sudo zypper install -y \
      python3 python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 \
      python3-dbus-python fuse3 python3-nautilus libnotify-tools \
      gnome-shell-extension-appindicator curl unzip
  else
    echo "AVISO: No se detectó dnf, apt-get, pacman ni zypper. Asegúrate de tener instalados GTK4, Libadwaita, python3-dbus, fuse3 y nautilus-python."
  fi
}

if [ "$SKIP_DEPS" -eq 0 ]; then
  if check_runtime_deps; then
    echo "    [OK] Todas las dependencias de GNOME, GTK4, Libadwaita, FUSE3 y Nautilus están listas."
  else
    install_system_deps
  fi
fi

# ------------------------------------------------------------------
# 2. Verificar rclone (>= 1.65) o descargar binario estático oficial
# ------------------------------------------------------------------
need_static_rclone=1
if command -v rclone >/dev/null 2>&1; then
  rc_ver="$(rclone version 2>/dev/null | head -n1 | sed -E 's/^rclone v([0-9]+\.[0-9]+).*/\1/' || true)"
  if python3 - "$rc_ver" <<'PY' >/dev/null 2>&1
import sys
parts = [int(x) for x in sys.argv[1].split(".")[:2]]
sys.exit(0 if tuple(parts) >= (1, 65) else 1)
PY
  then
    need_static_rclone=0
    echo "    [OK] Motor rclone detectado ($(command -v rclone) v${rc_ver})."
  fi
fi

if [ -x "$HOME/.local/share/gdrive-desktop/bin/rclone" ]; then
  need_static_rclone=0
fi

if [ "$need_static_rclone" -eq 1 ]; then
  echo "==> Descargando binario estático oficial actualizado de rclone…"
  STATIC_RC="$(python3 - <<PY
import sys
sys.path.insert(0, "$REPO_DIR")
from gdrive_desktop.config import install_static_rclone
print(install_static_rclone())
PY
)"
  mkdir -p "$BIN_DIR"
  if ! command -v rclone >/dev/null 2>&1; then
    ln -sfn "$STATIC_RC" "$BIN_DIR/rclone"
  fi
  echo "    [OK] rclone instalado en $STATIC_RC"
fi

# ------------------------------------------------------------------
# 3. Activar extensión AppIndicator de GNOME Shell automáticamente
# ------------------------------------------------------------------
if command -v gnome-extensions >/dev/null 2>&1; then
  INSTALLED_EXTS="$(gnome-extensions list 2>/dev/null || true)"
  for ext_id in "appindicatorsupport@rgcjonas.gmail.com" "ubuntu-appindicators@ubuntu.com"; do
    if printf '%s\n' "$INSTALLED_EXTS" | grep -Fx "$ext_id" >/dev/null; then
      gnome-extensions enable "$ext_id" 2>/dev/null || true
      echo "    [OK] Extensión de bandeja GNOME activada ($ext_id)."
      break
    fi
  done
fi

# ------------------------------------------------------------------
# 4. Instalar archivos de la aplicación, iconos y extensión Nautilus
# ------------------------------------------------------------------
mkdir -p "$BIN_DIR" "$APPS_DIR" \
  "$ICON_BASE/apps" "$ICON_BASE/status" "$ICON_BASE/emblems" \
  "$NAUTILUS_EXT_DIR" "$SYSTEMD_DIR" "$BACKUP_DIR"

if [ "$DEV_LINK" -eq 1 ]; then
  echo "==> Modo desarrollo (--dev): enlazando directamente a $REPO_DIR"
  chmod +x "$REPO_DIR/bin/gdrive-desktop"
  ln -sfn "$REPO_DIR/bin/gdrive-desktop" "$BIN_DIR/gdrive-desktop"
  ln -sfn "$REPO_DIR/nautilus/gdrive_nautilus.py" "$NAUTILUS_EXT_DIR/gdrive_nautilus.py"
else
  rm -rf "$APP_LIB_DIR"
  mkdir -p "$APP_LIB_DIR/bin" "$APP_LIB_DIR/nautilus"
  cp -a "$REPO_DIR/gdrive_desktop" "$APP_LIB_DIR/"
  cp -a "$REPO_DIR/data" "$APP_LIB_DIR/"
  cp -f "$REPO_DIR/bin/gdrive-desktop" "$APP_LIB_DIR/bin/gdrive-desktop"
  cp -f "$REPO_DIR/nautilus/gdrive_nautilus.py" "$APP_LIB_DIR/nautilus/gdrive_nautilus.py"
  chmod +x "$APP_LIB_DIR/bin/gdrive-desktop"
  find "$APP_LIB_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

  ln -sfn "$APP_LIB_DIR/bin/gdrive-desktop" "$BIN_DIR/gdrive-desktop"
  cp -f "$APP_LIB_DIR/nautilus/gdrive_nautilus.py" "$NAUTILUS_EXT_DIR/gdrive_nautilus.py"
fi

# Iconos de aplicación, bandeja y emblemas de Nautilus
cp -f "$REPO_DIR/data/icons/io.github.maec.GoogleDriveLinux.svg" "$ICON_BASE/apps/"
for st_icon in gdrive-tray-ok.svg gdrive-tray-sync.svg gdrive-tray-paused.svg gdrive-tray-error.svg; do
  cp -f "$REPO_DIR/data/icons/$st_icon" "$ICON_BASE/status/"
  cp -f "$REPO_DIR/data/icons/$st_icon" "$ICON_BASE/apps/"
done
for emb in "$REPO_DIR/data/icons/emblems/"*.svg; do
  cp -f "$emb" "$ICON_BASE/emblems/"
done

if [ ! -f "$HOME/.local/share/icons/hicolor/index.theme" ] && [ -f /usr/share/icons/hicolor/index.theme ]; then
  cp /usr/share/icons/hicolor/index.theme "$HOME/.local/share/icons/hicolor/index.theme"
fi
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

# Lanzador de escritorio GNOME
sed "s|@HOME@|$HOME|g" "$REPO_DIR/data/gdrive-desktop.desktop" > "$APPS_DIR/io.github.maec.GoogleDriveLinux.desktop"
update-desktop-database "$APPS_DIR" 2>/dev/null || true

# ------------------------------------------------------------------
# 5. Configurar servicio systemd de usuario e iniciar
# ------------------------------------------------------------------
if [ -f "$SYSTEMD_DIR/rclone-gdrive.service" ]; then
  echo "==> Guardando copia de seguridad de rclone-gdrive.service en $BACKUP_DIR"
  cp -f "$SYSTEMD_DIR/rclone-gdrive.service" "$BACKUP_DIR/rclone-gdrive.service.bak"
  systemctl --user stop rclone-gdrive.service 2>/dev/null || true
  systemctl --user disable rclone-gdrive.service 2>/dev/null || true
  systemctl --user reset-failed rclone-gdrive.service 2>/dev/null || true
fi

rm -f "$SYSTEMD_DIR/default.target.wants/gdrive-desktop.service"
cp -f "$REPO_DIR/data/gdrive-desktop.service" "$SYSTEMD_DIR/gdrive-desktop.service"
systemctl --user daemon-reload
systemctl --user enable gdrive-desktop.service
systemctl --user restart gdrive-desktop.service

echo ""
echo "==> ¡Instalación completada con éxito!"
echo "    • Abrir Google Drive:  busca «Google Drive» en tus aplicaciones de GNOME o ejecuta: gdrive-desktop"
echo "    • Estado del servicio: systemctl --user status gdrive-desktop.service"
echo "    • Recargar Nautilus:   ejecuta 'nautilus -q' si tenías ventanas de Archivos abiertas."
