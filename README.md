# Google Drive para Linux (`gdrive-desktop`)

Cliente de escritorio nativo multicuenta para **GNOME / Linux** (**GTK4 + Libadwaita**, bandeja superior **StatusNotifierItem / AppIndicator** y extensión **Nautilus**), diseñado para ofrecer una experiencia equivalente a **Google Drive for Desktop (Windows / macOS)** sobre el motor VFS de `rclone`.

---

## Características principales

- **Experiencia desde cero en 1 clic**:
  - Pantalla de bienvenida integrada para equipos limpios: inicia sesión en el navegador y monta automáticamente tu primera unidad en `~/Google Drive`.
  - Auto-configuración en el primer arranque: activa automáticamente la extensión de bandeja de GNOME, el servicio de inicio de sesión (`systemd --user`) y descarga el binario oficial de `rclone` si el sistema no lo incluye o tiene una versión antigua.
- **Multicuenta real con identidad de color por cuenta**:
  - Monta múltiples cuentas de Google Drive en paralelo (`~/Google Drive` y `~/Google Drive (<Etiqueta o correo>)`) con marcadores automáticos e iconos de carpeta coloreados (`Papirus`) en Nautilus.
  - Paleta de 6 colores pastel seleccionables por cuenta (*Zafiro*, *Turquesa*, *Lavanda*, *Ámbar*, *Coral*, *Salvia*) reflejados en el panel, las insignias de cuenta, el menú superior y Nautilus.
- **Panel de control GTK4 + Libadwaita adaptado a modo oscuro**:
  - *Hero Card* de estado, métricas KPI en tiempo real (*Tráfico actual*, *Nube Google* y *Caché en disco*), cola de transferencias activas, historial reciente y registro técnico en vivo.
- **Icono único en la barra superior de GNOME**:
  - Menú rápido con acceso independiente a cada cuenta (*Abrir carpeta*, *Pausar / Reanudar*, *Reconectar*) y transferencia real de foco en Wayland (`XDG_ACTIVATION_TOKEN`) hacia el navegador y Nautilus.
- **Modo sin conexión (*Pinning*) e integración nativa con Nautilus**:
  - Emblemas en tiempo real (*Disponible sin conexión*, *En este dispositivo*, *Solo en la nube*, *Sincronizando*, *Sesión caducada*), columna **`Estado Drive`** y menú contextual **`Google Drive`** con clic derecho.
  - Liberación segura de espacio local comprobando previamente que no existan cambios pendientes de subida (`Dirty`).

---

## Instalación fácil desde cero

No necesitas instalar ni configurar `rclone`, extensiones ni servicios manualmente: tanto los paquetes nativos como el instalador universal dejan todo listo automáticamente.

### Opción 1: Paquete instalable con doble clic (`.rpm` / `.deb`) — *Recomendado*

Descarga el paquete correspondiente a tu distribución desde la sección **[Releases](https://github.com/maestebanc/Google-Drive/releases)** del repositorio:

#### En **Fedora** (`gdrive-desktop-1.1.0-1.noarch.rpm`)
Haz **doble clic** sobre el archivo `.rpm` para instalarlo con *GNOME Software*, o ejecuta en una terminal:
```bash
sudo dnf install ./gdrive-desktop-1.1.0-1.noarch.rpm
```

#### En **Ubuntu / Debian / Linux Mint / Pop!_OS** (`gdrive-desktop_1.1.0_all.deb`)
Haz **doble clic** sobre el archivo `.deb`, o ejecuta en una terminal:
```bash
sudo apt install ./gdrive-desktop_1.1.0_all.deb
```

> **Nota tras instalar**: Abre **Google Drive** desde el menú de aplicaciones de GNOME. Si tenías ventanas del gestor de archivos abiertas, ejecuta `nautilus -q` (o cierra sesión una vez) para cargar los emblemas y el menú contextual de Nautilus.

---

### Opción 2: Instalador automático universal (`install.sh`)

Funciona en cualquier distribución Linux con GNOME (**Fedora**, **Ubuntu**, **Debian**, **Arch / Manjaro** y **openSUSE**). Detecta e instala automáticamente los paquetes del sistema que falten, descarga `rclone` oficial si es necesario, activa el icono de la barra superior y arranca el servicio:

```bash
git clone https://github.com/maestebanc/Google-Drive.git
cd Google-Drive
chmod +x install.sh
./install.sh
```

Una vez completado, incluso puedes borrar la carpeta descargada (`Google-Drive`): la aplicación queda instalada de forma autónoma en tu sesión (`~/.local/lib/gdrive-desktop`).

---

## Primer uso (Configuración en 30 segundos)

1. Abre **Google Drive** desde la cuadrícula de aplicaciones de GNOME (o ejecutando `gdrive-desktop`).
2. En la pantalla de bienvenida, pulsa **«Iniciar sesión con Google»**.
3. Autoriza el acceso en la pestaña del navegador que se abrirá automáticamente.
4. ¡Listo! Tu unidad aparecerá montada al instante en **`~/Google Drive`** y en la barra lateral de **Archivos (Nautilus)**.
5. Para añadir cuentas adicionales (trabajo, universidad, etc.), pulsa el botón **`+`** en la esquina superior izquierda del panel: cada cuenta tendrá su propia carpeta `~/Google Drive (Nombre)` y su propio color distintivo.

### (Opcional / Recomendado) Usar tu propio Client ID de Google Cloud

Para disfrutar de cuota de API dedicada exclusivamente a ti y evitar renovaciones frecuentes:

1. Entra en [Google Cloud Console — Credenciales](https://console.cloud.google.com/apis/credentials), crea un proyecto y habilita **Google Drive API** en *Biblioteca*.
2. En *Pantalla de consentimiento de OAuth*, elige tipo **Externo** y pulsa **Publicar aplicación** (pásala a estado *En producción* para que los tokens no caduquen a los 7 días; no necesitas enviar nada a verificación de Google para uso propio).
3. En *Credenciales → Crear credenciales → ID de cliente de OAuth*, elige tipo **Aplicación de escritorio** y copia tu `Client ID` y `Client Secret`.
4. En la pantalla de bienvenida de **Google Drive** (o al añadir cuenta), despliega **«Credenciales OAuth propias de Google Cloud»**, pégalos una sola vez e inicia sesión. La aplicación los guardará con permisos `0600` (`~/.config/gdrive-desktop/oauth_client.json`) y los reutilizará automáticamente en todas tus cuentas futuras.

---

## Generar paquetes `.deb` y `.rpm` desde el código fuente

Si deseas compilar tú mismo los paquetes instalables en `dist/`:

```bash
chmod +x packaging/build_packages.sh
./packaging/build_packages.sh
```

Esto generará:
- `dist/gdrive-desktop_1.1.0_all.deb`
- `dist/gdrive-desktop-1.1.0-1.noarch.rpm`

---

## Uso por línea de comandos (`gdrive-desktop`)

```bash
gdrive-desktop                        # Abre el panel de control GTK4/Libadwaita
gdrive-desktop --open-folder          # Abre la carpeta de la cuenta activa en Nautilus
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

---

## Desinstalación

- Si instalaste mediante paquete `.rpm`: `sudo dnf remove gdrive-desktop`
- Si instalaste mediante paquete `.deb`: `sudo apt remove gdrive-desktop`
- Si instalaste mediante `install.sh`:
  ```bash
  ./uninstall.sh           # Desinstala la aplicación conservando tus preferencias
  ./uninstall.sh --purge   # Desinstala y borra también ~/.config/gdrive-desktop
  ```
