#!/usr/bin/env bash
set -euo pipefail

echo "==> Desinstalando Google Drive para Linux…"

systemctl --user stop gdrive-desktop.service 2>/dev/null || true
systemctl --user disable gdrive-desktop.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/gdrive-desktop.service"
rm -f "$HOME/.config/systemd/user/graphical-session.target.wants/gdrive-desktop.service"
rm -f "$HOME/.config/systemd/user/default.target.wants/gdrive-desktop.service"
systemctl --user daemon-reload 2>/dev/null || true

rm -rf "$HOME/.local/lib/gdrive-desktop"
rm -f "$HOME/.local/bin/gdrive-desktop"
rm -f "$HOME/.local/share/applications/io.github.maec.GoogleDriveLinux.desktop"
rm -f "$HOME/.local/share/nautilus-python/extensions/gdrive_nautilus.py"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/io.github.maec.GoogleDriveLinux.svg"
rm -f "$HOME/.local/share/icons/hicolor/scalable/status/gdrive-tray-"*.svg
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/gdrive-tray-"*.svg
rm -f "$HOME/.local/share/icons/hicolor/scalable/emblems/emblem-gdrive-"*.svg

gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

if [ "${1:-}" = "--purge" ]; then
  echo "==> Eliminando configuración local de gdrive-desktop (--purge)…"
  rm -rf "$HOME/.config/gdrive-desktop" "$HOME/.local/share/gdrive-desktop"
fi

echo "==> Desinstalado correctamente (tus archivos en Google Drive y rclone.conf no han sido modificados)."
