# Google Drive para Linux (`gdrive-desktop`)

Cliente de escritorio nativo multicuenta para **GNOME / Linux** (GTK4 + Libadwaita, AppIndicator / StatusNotifierItem y extensión Nautilus 4.1), diseñado para ofrecer una experiencia equivalente a **Google Drive for Desktop (Windows / macOS)** sobre el motor VFS de `rclone`.

## Características principales

- **Soporte multicuenta simultáneo**:
  - Monta múltiples cuentas de Google Drive en paralelo (`~/Google Drive` y `~/Google Drive (<Etiqueta o correo>)`) con marcadores automáticos e iconos `folder-google-drive` en Nautilus.
  - Asistente gráfico para vincular cuentas adicionales reutilizando automáticamente tu `client_id` propio de Google Cloud.
- **Dashboard GTK4 + Libadwaita adaptado a GNOME Dark y Papirus Dark**:
  - Tarjeta de estado principal (*Hero Card*), métricas KPI en tiempo real (*Tráfico actual*, *Nube Google* y *Caché en disco*), selector rápido de cuenta en la cabecera con indicador LED CSS, cola de transferencias activa, historial reciente y visor técnico de registros.
- **Icono único en la barra superior de GNOME (`StatusNotifierItem` + `DBusMenu`)**:
  - Iconos simbólicos vectoriales nativos del tema activo (sin emojis) y acciones independientes por cuenta (*Abrir carpeta*, *Pausar / Reanudar*, *Reconectar*), con transferencia real de foco en Wayland (`XDG_ACTIVATION_TOKEN`) hacia Chrome y Nautilus.
- **Disponible sin conexión (*Pinning*) y Liberación segura de espacio**:
  - Hidratación asíncrona en segundo plano para archivos o carpetas fijados sin conexión.
  - Liberación segura de caché local verificando previamente que no existan cambios locales pendientes de subir (`Dirty`).
- **Integración nativa con Nautilus (`nautilus-python` 4.1)**:
  - Emblemas estilo Papirus Dark (*Disponible sin conexión*, *En este dispositivo*, *Solo en la nube*, *Sincronizando*, *Sesión caducada*) leídos directamente de `vfsMeta` en SSD sin llamadas bloqueantes a FUSE.
  - Columna **`Estado Drive`** para la vista de lista y menú contextual **`Google Drive`** al hacer clic derecho.
- **Gestión OAuth en 1 clic**:
  - Detección inmediata de tokens caducados (`invalid_grant`) sin bucles de reinicio, notificación interactiva de escritorio y reconexión directa en el navegador.

## Requisitos del sistema (Fedora / GNOME)

- `rclone` (`>= 1.65`)
- `fuse3`
- `python3-gobject`, `gtk4`, `libadwaita`, `python3-dbus`
- `nautilus-python`
- Extensión GNOME Shell `appindicatorsupport@rgcjonas.gmail.com`

## Instalación

```bash
chmod +x install.sh uninstall.sh
./install.sh
nautilus -q   # Recarga Nautilus para activar emblemas, columna y menú contextual
```

## Uso por línea de comandos (`gdrive-desktop`)

```bash
gdrive-desktop                        # Abre el panel de control GTK4/Libadwaita
gdrive-desktop --add-account          # Abre el asistente para vincular otra cuenta
gdrive-desktop --reconnect            # Inicia la reconexión OAuth en el navegador
gdrive-desktop --status               # Muestra estado, velocidad, caché y cuota de todas las cuentas en JSON
gdrive-desktop --pin "~/Google Drive/Documentos"
gdrive-desktop --evict "~/Google Drive/ISO_grande.iso"
gdrive-desktop --copy-link "~/Google Drive/informe.pdf"
gdrive-desktop --pause                # Pausa la sincronización manteniendo las unidades accesibles
gdrive-desktop --resume               # Reanuda la sincronización
gdrive-desktop --quit                 # Desmonta todas las cuentas y cierra el demonio
```
