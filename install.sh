#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
ICON_BASE="$HOME/.local/share/icons/hicolor/scalable"
NAUTILUS_EXT_DIR="$HOME/.local/share/nautilus-python/extensions"
SYSTEMD_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$HOME/.config/gdrive-desktop/backup"

echo "==> Instalando Google Drive para Linux desde: $REPO_DIR"

mkdir -p "$BIN_DIR" "$APPS_DIR" \
  "$ICON_BASE/apps" "$ICON_BASE/status" "$ICON_BASE/emblems" \
  "$NAUTILUS_EXT_DIR" "$SYSTEMD_DIR" "$BACKUP_DIR"

chmod +x "$REPO_DIR/bin/gdrive-desktop"
ln -sfn "$REPO_DIR/bin/gdrive-desktop" "$BIN_DIR/gdrive-desktop"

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

# Extensión de Nautilus
ln -sfn "$REPO_DIR/nautilus/gdrive_nautilus.py" "$NAUTILUS_EXT_DIR/gdrive_nautilus.py"

# Añadir acceso directo a la barra lateral de Nautilus si no existe
BOOKMARKS_FILE="$HOME/.config/gtk-3.0/bookmarks"
mkdir -p "$(dirname "$BOOKMARKS_FILE")"
GDRIVE_URI="file://$HOME/Google%20Drive"
if ! grep -qF "$GDRIVE_URI" "$BOOKMARKS_FILE" 2>/dev/null; then
  echo "$GDRIVE_URI Google Drive" >> "$BOOKMARKS_FILE"
fi

# Reemplazar limpiamente el antiguo rclone-gdrive.service (guardando copia de seguridad)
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
systemctl --user enable --now gdrive-desktop.service

echo "==> ¡Instalación completada!"
echo "    • Comando CLI / Panel: gdrive-desktop"
echo "    • Servicio systemd:    systemctl --user status gdrive-desktop.service"
echo "    • Nota Nautilus:       cierra las ventanas de Nautilus ('nautilus -q') para recargar la extensión."
