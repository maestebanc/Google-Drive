#!/usr/bin/env bash
# Construye paquetes instalables nativos (.rpm para Fedora/RHEL y .deb para Ubuntu/Debian)
# Uso: ./packaging/build_packages.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_DIR/dist"
VERSION="$(python3 -c "import sys; sys.path.insert(0, '$REPO_DIR'); import gdrive_desktop; print(gdrive_desktop.__version__)")"
RELEASE="1"

mkdir -p "$DIST_DIR"
WORK_DIR="$(mktemp -d -t gdrive-pkg-XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "==> Empaquetando gdrive-desktop v${VERSION} en $DIST_DIR"

# ------------------------------------------------------------------
# Función auxiliar para poblar un árbol FHS (/usr/...) limpio
# ------------------------------------------------------------------
populate_root_tree() {
  local root="$1"
  mkdir -p \
    "$root/usr/bin" \
    "$root/usr/share/gdrive-desktop/gdrive_desktop" \
    "$root/usr/share/gdrive-desktop/data" \
    "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/scalable/apps" \
    "$root/usr/share/icons/hicolor/scalable/status" \
    "$root/usr/share/icons/hicolor/scalable/emblems" \
    "$root/usr/share/nautilus-python/extensions" \
    "$root/usr/lib/systemd/user"

  install -m 0755 "$REPO_DIR/bin/gdrive-desktop" "$root/usr/bin/gdrive-desktop"
  install -m 0644 "$REPO_DIR/gdrive_desktop/"*.py "$root/usr/share/gdrive-desktop/gdrive_desktop/"
  cp -a "$REPO_DIR/data/"* "$root/usr/share/gdrive-desktop/data/"
  find "$root/usr/share/gdrive-desktop" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

  sed "s|@HOME@/\.local/bin/gdrive-desktop|/usr/bin/gdrive-desktop|g" \
    "$REPO_DIR/data/gdrive-desktop.desktop" \
    > "$root/usr/share/applications/io.github.maec.GoogleDriveLinux.desktop"
  chmod 0644 "$root/usr/share/applications/io.github.maec.GoogleDriveLinux.desktop"

  sed "s|%h/\.local/bin/gdrive-desktop|/usr/bin/gdrive-desktop|g" \
    "$REPO_DIR/data/gdrive-desktop.service" \
    > "$root/usr/lib/systemd/user/gdrive-desktop.service"
  chmod 0644 "$root/usr/lib/systemd/user/gdrive-desktop.service"

  install -m 0644 "$REPO_DIR/nautilus/gdrive_nautilus.py" \
    "$root/usr/share/nautilus-python/extensions/gdrive_nautilus.py"

  install -m 0644 "$REPO_DIR/data/icons/io.github.maec.GoogleDriveLinux.svg" \
    "$root/usr/share/icons/hicolor/scalable/apps/"
  for st_icon in gdrive-tray-ok.svg gdrive-tray-sync.svg gdrive-tray-paused.svg gdrive-tray-error.svg; do
    install -m 0644 "$REPO_DIR/data/icons/$st_icon" "$root/usr/share/icons/hicolor/scalable/status/"
    install -m 0644 "$REPO_DIR/data/icons/$st_icon" "$root/usr/share/icons/hicolor/scalable/apps/"
  done
  for emb in "$REPO_DIR/data/icons/emblems/"*.svg; do
    install -m 0644 "$emb" "$root/usr/share/icons/hicolor/scalable/emblems/"
  done

  find "$root" -type d -exec chmod 0755 {} +
}

# ------------------------------------------------------------------
# 1. Paquete .deb (Ubuntu / Debian / Linux Mint / Pop!_OS)
# ------------------------------------------------------------------
build_deb() {
  local deb_stage="$WORK_DIR/deb_root"
  populate_root_tree "$deb_stage"

  local installed_kb
  installed_kb="$(du -sk "$deb_stage" | awk '{print $1}')"
  local out_deb="$DIST_DIR/gdrive-desktop_${VERSION}_all.deb"

  local ctrl_dir="$WORK_DIR/deb_ctrl"
  mkdir -p "$ctrl_dir"
  chmod 0755 "$ctrl_dir"

  cat > "$ctrl_dir/control" <<EOF
Package: gdrive-desktop
Version: ${VERSION}
Section: net
Priority: optional
Architecture: all
Installed-Size: ${installed_kb}
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-gdkpixbuf-2.0, python3-dbus, fuse3 | fuse, python3-nautilus, libnotify-bin
Recommends: gnome-shell-extension-appindicator | gnome-shell-extension-ubuntu-appindicators, rclone
Maintainer: maestebanc <noreply@github.com>
Homepage: https://github.com/maestebanc/Google-Drive
Description: Cliente nativo multicuenta de Google Drive para Linux (GNOME / GTK4 / Nautilus)
 Unidades virtuales en streaming, fijado sin conexion (Pinning), panel de
 control GTK4 + Libadwaita con colores por cuenta, icono en barra superior de
 GNOME y extension nativa para Nautilus.
EOF
  chmod 0644 "$ctrl_dir/control"

  cat > "$ctrl_dir/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
if command -v systemctl >/dev/null 2>&1; then
  systemctl --global enable gdrive-desktop.service >/dev/null 2>&1 || true
fi
exit 0
EOF
  chmod 0755 "$ctrl_dir/postinst"

  cat > "$ctrl_dir/prerm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] && command -v systemctl >/dev/null 2>&1; then
  systemctl --global disable gdrive-desktop.service >/dev/null 2>&1 || true
fi
exit 0
EOF
  chmod 0755 "$ctrl_dir/prerm"

  if command -v dpkg-deb >/dev/null 2>&1; then
    mkdir -p "$deb_stage/DEBIAN"
    cp -a "$ctrl_dir/"* "$deb_stage/DEBIAN/"
    dpkg-deb --build --root-owner-group "$deb_stage" "$out_deb" >/dev/null
  else
    local ar_dir="$WORK_DIR/deb_ar"
    mkdir -p "$ar_dir"
    printf "2.0\n" > "$ar_dir/debian-binary"
    tar --format=gnu --owner=0 --group=0 --numeric-owner \
      -czf "$ar_dir/control.tar.gz" -C "$ctrl_dir" ./control ./postinst ./prerm
    tar --format=gnu --owner=0 --group=0 --numeric-owner \
      -cJf "$ar_dir/data.tar.xz" -C "$deb_stage" ./usr
    rm -f "$out_deb"
    (cd "$ar_dir" && ar rcsD "$out_deb" debian-binary control.tar.gz data.tar.xz)
  fi

  echo "    [OK] Paquete Debian/Ubuntu generado: $out_deb"
}

# ------------------------------------------------------------------
# 2. Paquete .rpm (Fedora / RHEL / CentOS Stream / openSUSE)
# ------------------------------------------------------------------
build_rpm() {
  if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "    [OMITIDO] rpmbuild no disponible en este sistema; omitiendo .rpm."
    return 0
  fi

  local rpm_top="$WORK_DIR/rpmbuild"
  mkdir -p "$rpm_top"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
  local pre_stage="$WORK_DIR/rpm_stage"
  populate_root_tree "$pre_stage"

  cat > "$rpm_top/SPECS/gdrive-desktop.spec" <<EOF
Name:           gdrive-desktop
Version:        ${VERSION}
Release:        ${RELEASE}
Summary:        Cliente nativo multicuenta de Google Drive para Linux (GNOME / GTK4 / Nautilus)
License:        Proprietary
URL:            https://github.com/maestebanc/Google-Drive
BuildArch:      noarch

Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       gdk-pixbuf2
Requires:       python3-dbus
Requires:       fuse3
Requires:       nautilus-python
Requires:       libnotify
Recommends:     gnome-shell-extension-appindicator
Recommends:     rclone >= 1.65

%description
Cliente de escritorio nativo multicuenta para Google Drive en GNOME / Linux.
Ofrece montaje virtual en streaming, modo sin conexion (Pinning), panel de
control GTK4 + Libadwaita con colores por cuenta, icono en la barra superior
de GNOME y extension nativa para Nautilus.

%install
rm -rf %{buildroot}
mkdir -p %{buildroot}
cp -a "${pre_stage}/"* %{buildroot}/

%post
gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || :
update-desktop-database /usr/share/applications >/dev/null 2>&1 || :
systemctl --global enable gdrive-desktop.service >/dev/null 2>&1 || :

%preun
if [ \$1 -eq 0 ]; then
  systemctl --global disable gdrive-desktop.service >/dev/null 2>&1 || :
fi

%files
/usr/bin/gdrive-desktop
/usr/share/gdrive-desktop
/usr/share/applications/io.github.maec.GoogleDriveLinux.desktop
/usr/share/icons/hicolor/scalable/apps/io.github.maec.GoogleDriveLinux.svg
/usr/share/icons/hicolor/scalable/apps/gdrive-tray-*.svg
/usr/share/icons/hicolor/scalable/status/gdrive-tray-*.svg
/usr/share/icons/hicolor/scalable/emblems/emblem-gdrive-*.svg
/usr/share/nautilus-python/extensions/gdrive_nautilus.py*
/usr/lib/systemd/user/gdrive-desktop.service
EOF

  if ! rpmbuild --define "_topdir $rpm_top" -bb "$rpm_top/SPECS/gdrive-desktop.spec" >"$WORK_DIR/rpmbuild.log" 2>&1; then
    cat "$WORK_DIR/rpmbuild.log" >&2
    exit 1
  fi
  local built_rpm
  built_rpm="$(find "$rpm_top/RPMS" -name "*.rpm" | head -n1)"
  local out_rpm="$DIST_DIR/gdrive-desktop-${VERSION}-${RELEASE}.noarch.rpm"
  cp -f "$built_rpm" "$out_rpm"
  echo "    [OK] Paquete Fedora/RPM generado:    $out_rpm"
}

build_deb
build_rpm
