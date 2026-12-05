#!/usr/bin/env bash
set -euo pipefail

echo "==> Desinstalando Google Drive para Linux…"

systemctl --user stop gdrive-desktop.service 2>/dev/null || true
systemctl --user disable gdrive-desktop.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/gdrive-desktop.service"
systemctl --user daemon-reload

rm -f "$HOME/.local/bin/gdrive-desktop"
rm -f "$HOME/.local/share/applications/io.github.maec.GoogleDriveLinux.desktop"
rm -f "$HOME/.local/share/nautilus-python/extensions/gdrive_nautilus.py"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/io.github.maec.GoogleDriveLinux.svg"
rm -f "$HOME/.local/share/icons/hicolor/scalable/status/gdrive-tray-"*.svg
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/gdrive-tray-"*.svg
rm -f "$HOME/.local/share/icons/hicolor/scalable/emblems/emblem-gdrive-"*.svg

gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

if [ -f "$HOME/.config/gdrive-desktop/backup/rclone-gdrive.service.bak" ]; then
  echo "Nota: Tu antiguo servicio sigue respaldado en ~/.config/gdrive-desktop/backup/rclone-gdrive.service.bak"
fi

echo "==> Desinstalado correctamente."
