# Google Drive para Linux (`gdrive-desktop`)

Cliente de escritorio nativo para Linux (GNOME / GTK4 / Libadwaita + Nautilus + AppIndicator) diseñado con una experiencia equivalente a **Google Drive for Desktop (Windows/macOS)** sobre el motor VFS de `rclone`.

## Características principales

- **Unidad virtual bajo demanda (`~/Google Drive`)**: streaming instantáneo de toda tu nube con caché VFS inteligente.
- **Disponible sin conexión (*Pinning*) y Liberar espacio**:
  - Marca archivos o carpetas enteras como **📌 Disponible sin conexión** para hidratarlos y mantenerlos siempre en disco local.
  - Usa **☁️ Liberar espacio (solo en la nube)** para borrar la copia local de forma segura (verificando antes que no existan cambios pendientes de subir) sin eliminar nada de Google Drive.
- **Integración nativa con Nautilus (`nautilus-python` 4.1)**:
  - **Emblemas dinámicos** idénticos a Windows: fijado offline, en caché local, solo en la nube, sincronizando y error/sesión caducada (sin llamadas bloqueantes a FUSE).
  - **Columna `Estado Drive`** para la vista de lista de Nautilus.
  - **Menú contextual (`Clic derecho → Google Drive`)** en archivos, carpetas y fondo del directorio (*Disponible sin conexión*, *Liberar espacio*, *Copiar enlace para compartir*, *Abrir en Google Drive web*, *Buscar cambios remotos*).
- **Icono en la barra superior de GNOME (`StatusNotifierItem` + `DBusMenu`)**:
  - Indicador de estado en vivo, velocidad actual, cuota de almacenamiento y menú rápido.
- **Centro de control GTK4 + Libadwaita**:
  - 4 pestañas (*Actividad*, *Sin conexión*, *Cuenta*, *Ajustes*) con cola de transferencias en tiempo real, visor de cuota, gestión de caché y registro en vivo.
- **Gestión OAuth en 1 clic**:
  - Detecta inmediatamente errores `invalid_grant` (evitando bucles infinitos de reinicio), muestra una notificación interactiva y un banner en la interfaz para reconectar la cuenta en el navegador automáticamente.

## Instalación

```bash
chmod +x install.sh uninstall.sh
./install.sh
nautilus -q   # Recarga Nautilus para activar los emblemas y el menú contextual
```

## Uso por línea de comandos (`gdrive-desktop`)

```bash
gdrive-desktop                        # Abre la ventana principal GTK4/Libadwaita
gdrive-desktop --reconnect            # Inicia la reconexión OAuth en 1 clic
gdrive-desktop --status               # Muestra estado, velocidad, caché y cuota en JSON
gdrive-desktop --pin "~/Google Drive/Documentos"
gdrive-desktop --evict "~/Google Drive/ISO_grande.iso"
gdrive-desktop --copy-link "~/Google Drive/informe.pdf"
gdrive-desktop --pause                # Pausa sincronización manteniendo la unidad accesible
gdrive-desktop --resume               # Reanuda sincronización
```
