"""Gestor de caché VFS, archivos fijados sin conexión (Pinning) y liberación segura de espacio."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import PINS_FILE, RUNTIME_STATE_FILE, Settings, atomic_write_json
from .rclone_engine import RcloneEngine, STATE_MOUNTED, STATE_SYNCING


def _normalize_rel_path(path_or_rel: str, mount_dir: str) -> str:
    p = os.path.normpath(path_or_rel)
    m = os.path.normpath(mount_dir)
    if p == m:
        return ""
    if p.startswith(m + os.sep):
        return p[len(m) + 1 :].strip("/")
    return path_or_rel.strip("/")


class CacheManager:
    """Gestiona los elementos fijados offline, hidratación en segundo plano y estado para Nautilus."""

    def __init__(
        self,
        settings: Settings,
        engine: RcloneEngine,
        on_change: Callable[[], None] | None = None,
    ):
        self.settings = settings
        self.engine = engine
        self.on_change = on_change

        self._lock = threading.RLock()
        self.pinned: dict[str, dict[str, Any]] = self._load_pins()
        self.hydrating: dict[str, dict[str, Any]] = {}
        self.pending_evictions: set[str] = set()
        self._paused: bool = False
        self._local_stats_cache: tuple[float, int, int] = (0.0, 0, 0)

        self._job_queue: queue.Queue[str] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._hydrate_loop, name="pin-hydrator", daemon=True)
        self._worker.start()

    def _load_pins(self) -> dict[str, dict[str, Any]]:
        if PINS_FILE.is_file():
            try:
                data = json.loads(PINS_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def _save_pins(self) -> None:
        with self._lock:
            snapshot = dict(self.pinned)
        atomic_write_json(PINS_FILE, snapshot)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def shutdown(self) -> None:
        self._stop_event.set()

    # ------------------------------------------------------------------
    # Descubrimiento de rutas reales de caché VFS
    # ------------------------------------------------------------------

    def get_vfs_dirs(self) -> tuple[Path | None, Path | None]:
        """Devuelve `(vfs_dir, vfs_meta_dir)` activos según `vfs/stats` o exploración local."""
        disk_cache = (self.engine.vfs_stats or {}).get("diskCache") or {}
        p_vfs = disk_cache.get("path")
        p_meta = disk_cache.get("pathMeta")
        if p_vfs and p_meta:
            return Path(p_vfs), Path(p_meta)

        base = Path(self.settings.cache_dir)
        vfs_root = base / "vfs"
        meta_root = base / "vfsMeta"
        prefix = self.settings.remote_name
        if meta_root.is_dir():
            candidates = sorted(
                [d for d in meta_root.iterdir() if d.is_dir() and (d.name == prefix or d.name.startswith(f"{prefix}{{"))],
                key=lambda d: d.stat().st_mtime,
                reverse=True,
            )
            if candidates:
                chosen = candidates[0].name
                return vfs_root / chosen, meta_root / chosen
        return None, None

    def get_effective_cache_usage(self) -> tuple[int, int]:
        """Devuelve `(bytes_used, files_count)` usando `vfs/stats` o escaneo local ligero si está desmontado."""
        disk_cache = (self.engine.vfs_stats or {}).get("diskCache") or {}
        if "bytesUsed" in disk_cache:
            return int(disk_cache.get("bytesUsed", 0)), int(disk_cache.get("files", 0))

        now = time.monotonic()
        ts, cached_b, cached_f = self._local_stats_cache
        if now - ts < 30.0 and ts > 0:
            return cached_b, cached_f

        vfs_dir, _ = self.get_vfs_dirs()
        total_b = 0
        total_f = 0
        if vfs_dir and vfs_dir.is_dir():
            for root, _dirs, files in os.walk(vfs_dir):
                for fn in files:
                    try:
                        total_b += os.path.getsize(os.path.join(root, fn))
                        total_f += 1
                    except OSError:
                        pass
        self._local_stats_cache = (now, total_b, total_f)
        return total_b, total_f

    def inspect_cached_file(self, rel_path: str) -> dict[str, Any]:
        """Inspecciona el archivo JSON en `vfsMeta` sin tocar el montaje FUSE."""
        _, meta_dir = self.get_vfs_dirs()
        clean = rel_path.strip("/")
        if not meta_dir or not clean:
            return {"cached": False, "fully_cached": False, "dirty": False, "cached_bytes": 0, "total_size": 0}

        meta_file = meta_dir / clean
        if not meta_file.is_file():
            return {"cached": False, "fully_cached": False, "dirty": False, "cached_bytes": 0, "total_size": 0}

        try:
            raw = json.loads(meta_file.read_text(encoding="utf-8"))
            total_size = int(raw.get("Size", 0))
            ranges = raw.get("Rs") or []
            cached_bytes = sum(int(r.get("Size", 0)) for r in ranges)
            dirty = bool(raw.get("Dirty", False))
            fully = (total_size == 0) or (cached_bytes >= total_size)
            return {
                "cached": cached_bytes > 0 or total_size == 0,
                "fully_cached": fully,
                "dirty": dirty,
                "cached_bytes": cached_bytes,
                "total_size": total_size,
            }
        except Exception:
            return {"cached": False, "fully_cached": False, "dirty": False, "cached_bytes": 0, "total_size": 0}

    # ------------------------------------------------------------------
    # Fijar ("Disponible sin conexión") y Liberar espacio
    # ------------------------------------------------------------------

    def pin_paths(self, paths: list[str]) -> list[str]:
        added: list[str] = []
        for p in paths:
            rel = _normalize_rel_path(p, self.settings.mount_dir)
            if not rel:
                continue
            full = Path(self.settings.mount_dir) / rel
            is_dir = full.is_dir() if self.engine.state in (STATE_MOUNTED, STATE_SYNCING) else False
            with self._lock:
                self.pinned[rel] = {
                    "rel_path": rel,
                    "is_dir": is_dir,
                    "pinned_at": time.time(),
                    "hydrated": False,
                }
            added.append(rel)
            self._job_queue.put(rel)

        self._save_pins()
        self.write_runtime_state()
        self._invalidate_nautilus_paths(paths)
        if self.on_change:
            self.on_change()
        return added

    def unpin_only(self, paths: list[str]) -> None:
        with self._lock:
            for p in paths:
                rel = _normalize_rel_path(p, self.settings.mount_dir)
                self.pinned.pop(rel, None)
                self.hydrating.pop(rel, None)
        self._save_pins()
        self.write_runtime_state()
        self._invalidate_nautilus_paths(paths)
        if self.on_change:
            self.on_change()

    def evict_paths(self, paths: list[str]) -> tuple[bool, str]:
        """Desfija y libera espacio local de forma segura (verificando que no haya cambios sin subir)."""
        rels = [_normalize_rel_path(p, self.settings.mount_dir) for p in paths]
        rels = [r for r in rels if r]
        if not rels:
            return False, "No se especificaron rutas válidas dentro de Google Drive."

        vfs_dir, meta_dir = self.get_vfs_dirs()
        if not vfs_dir or not meta_dir:
            self.unpin_only(paths)
            return True, "Elementos desfijados (no ocupaban caché local)."

        # Recopilar todos los archivos en caché afectados y comprobar si alguno está Dirty
        targets_vfs: list[Path] = []
        targets_meta: list[Path] = []

        for rel in rels:
            m_target = meta_dir / rel
            v_target = vfs_dir / rel
            if m_target.is_file():
                info = self.inspect_cached_file(rel)
                if info["dirty"]:
                    return False, f"«{rel}» tiene cambios locales pendientes de subir a Google Drive."
                targets_meta.append(m_target)
                targets_vfs.append(v_target)
            elif m_target.is_dir():
                for sub_meta in m_target.rglob("*"):
                    if sub_meta.is_file():
                        sub_rel = str(sub_meta.relative_to(meta_dir))
                        info = self.inspect_cached_file(sub_rel)
                        if info["dirty"]:
                            return False, f"«{sub_rel}» tiene cambios pendientes de subir."
                        targets_meta.append(sub_meta)
                        targets_vfs.append(vfs_dir / sub_rel)

        # Desfijar siempre
        with self._lock:
            for rel in rels:
                self.pinned.pop(rel, None)
                self.hydrating.pop(rel, None)
                # También desfijar hijos si era una carpeta
                children = [k for k in self.pinned if k.startswith(rel + "/")]
                for ch in children:
                    self.pinned.pop(ch, None)
        self._save_pins()

        if not targets_meta and not targets_vfs:
            self.write_runtime_state()
            self._invalidate_nautilus_paths(paths)
            return True, "Marcado como solo en la nube."

        # Verificar que no haya subidas activas antes de desmontar limpiamente
        disk_cache = (self.engine.vfs_stats or {}).get("diskCache") or {}
        uploads_busy = int(disk_cache.get("uploadsInProgress", 0)) + int(disk_cache.get("uploadsQueued", 0))
        was_mounted = self.engine.state in (STATE_MOUNTED, STATE_SYNCING)

        if was_mounted and uploads_busy > 0:
            with self._lock:
                self.pending_evictions.update(rels)
            self.write_runtime_state()
            return True, "Desfijado; el espacio se liberará al terminar las subidas en curso."

        if was_mounted:
            unmounted = self.engine.stop_mount(lazy_unmount=False)
            if not unmounted:
                with self._lock:
                    self.pending_evictions.update(rels)
                self.write_runtime_state()
                return (
                    True,
                    "Desfijado; hay un archivo abierto en uso, el espacio se liberará al cerrarlo.",
                )

        freed_bytes = 0
        for vf in targets_vfs:
            try:
                if vf.is_file():
                    freed_bytes += vf.stat().st_size
                    vf.unlink()
            except OSError:
                pass
        for mf in targets_meta:
            try:
                if mf.is_file():
                    mf.unlink()
            except OSError:
                pass

        if was_mounted:
            self.engine.start_mount()

        self.write_runtime_state()
        self._invalidate_nautilus_paths(paths)
        if self.on_change:
            self.on_change()
        return True, f"Espacio liberado en disco ({freed_bytes // (1024 * 1024)} MB)."

    def clear_unpinned_cache(self) -> tuple[bool, str]:
        """Elimina de la caché local todos los archivos que no estén fijados ni pendientes de subir."""
        vfs_dir, meta_dir = self.get_vfs_dirs()
        if not vfs_dir or not meta_dir or not meta_dir.is_dir():
            return True, "La caché local ya está vacía."

        with self._lock:
            pinned_keys = list(self.pinned.keys())

        def _is_pinned(rel: str) -> bool:
            for pk in pinned_keys:
                if rel == pk or rel.startswith(pk + "/"):
                    return True
            return False

        to_evict_meta: list[Path] = []
        to_evict_vfs: list[Path] = []
        for mf in meta_dir.rglob("*"):
            if not mf.is_file():
                continue
            rel = str(mf.relative_to(meta_dir))
            if _is_pinned(rel):
                continue
            info = self.inspect_cached_file(rel)
            if info["dirty"]:
                continue
            to_evict_meta.append(mf)
            to_evict_vfs.append(vfs_dir / rel)

        if not to_evict_meta:
            return True, "No hay archivos temporales que limpiar (solo elementos fijados o vacíos)."

        was_mounted = self.engine.state in (STATE_MOUNTED, STATE_SYNCING)
        if was_mounted:
            if not self.engine.stop_mount(lazy_unmount=False):
                return False, "Cierra los archivos abiertos en ~/Google Drive antes de vaciar la caché."

        freed = 0
        for vf in to_evict_vfs:
            try:
                if vf.is_file():
                    freed += vf.stat().st_size
                    vf.unlink()
            except OSError:
                pass
        for mf in to_evict_meta:
            try:
                if mf.is_file():
                    mf.unlink()
            except OSError:
                pass

        if was_mounted:
            self.engine.start_mount()

        self.write_runtime_state()
        if self.on_change:
            self.on_change()
        return True, f"Caché temporal liberada ({freed / (1024 * 1024):.1f} MB)."

    # ------------------------------------------------------------------
    # Hilo de hidratación en segundo plano para elementos fijados
    # ------------------------------------------------------------------

    def enqueue_all_pinned(self) -> None:
        with self._lock:
            keys = list(self.pinned.keys())
        for k in keys:
            self._job_queue.put(k)

    def _hydrate_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                rel = self._job_queue.get(timeout=2.0)
            except queue.Empty:
                continue

            # Esperar a que el montaje esté activo y no pausado
            while not self._stop_event.is_set():
                if not self._paused and self.engine.state in (STATE_MOUNTED, STATE_SYNCING):
                    break
                time.sleep(2.0)

            with self._lock:
                if rel not in self.pinned:
                    continue

            self._hydrate_item(rel)

    def _hydrate_item(self, rel: str) -> None:
        target = Path(self.settings.mount_dir) / rel
        if not target.exists():
            return

        files_to_read: list[Path] = []
        if target.is_file():
            files_to_read.append(target)
        elif target.is_dir():
            with self._lock:
                if rel in self.pinned:
                    self.pinned[rel]["is_dir"] = True
            for root, _dirs, files in os.walk(target):
                for fn in files:
                    files_to_read.append(Path(root) / fn)

        total_bytes = 0
        for f in files_to_read:
            try:
                total_bytes += f.stat().st_size
            except OSError:
                pass

        done_bytes = 0
        with self._lock:
            self.hydrating[rel] = {"done": 0, "total": total_bytes, "current": rel}
        self.write_runtime_state()
        if self.on_change:
            self.on_change()

        ok = True
        for f in files_to_read:
            if self._stop_event.is_set():
                return
            with self._lock:
                if rel not in self.pinned:
                    break
            f_rel = _normalize_rel_path(str(f), self.settings.mount_dir)
            info = self.inspect_cached_file(f_rel)
            if info["fully_cached"] and info["total_size"] > 0:
                done_bytes += info["total_size"]
                continue

            try:
                with open(f, "rb") as fh:
                    while not self._stop_event.is_set():
                        while self._paused:
                            time.sleep(1.0)
                        with self._lock:
                            if rel not in self.pinned:
                                break
                        chunk = fh.read(1024 * 1024)
                        if not chunk:
                            break
                        done_bytes += len(chunk)
                        with self._lock:
                            self.hydrating[rel] = {
                                "done": done_bytes,
                                "total": max(total_bytes, done_bytes),
                                "current": f.name,
                            }
            except OSError:
                ok = False

        with self._lock:
            self.hydrating.pop(rel, None)
            if rel in self.pinned and ok:
                self.pinned[rel]["hydrated"] = True

        self._save_pins()
        self.write_runtime_state()
        self._invalidate_nautilus_paths([str(target)])
        if self.on_change:
            self.on_change()

    # ------------------------------------------------------------------
    # Sincronización instantánea de estado con extensión Nautilus
    # ------------------------------------------------------------------

    def write_runtime_state(self) -> None:
        vfs_dir, meta_dir = self.get_vfs_dirs()
        transferring = [
            t.get("name", "")
            for t in (self.engine.stats.get("transferring") or [])
            if t.get("name")
        ]
        queued = [
            q.get("name", "")
            for q in (self.engine.vfs_queue or [])
            if q.get("name")
        ]
        with self._lock:
            pinned_map = {k: bool(v.get("hydrated")) for k, v in self.pinned.items()}
            hydrating_keys = list(self.hydrating.keys())

        payload = {
            "updated_at": time.time(),
            "mount_dir": self.settings.mount_dir,
            "state": self.engine.state,
            "vfs_dir": str(vfs_dir) if vfs_dir else "",
            "vfs_meta_dir": str(meta_dir) if meta_dir else "",
            "pinned": pinned_map,
            "hydrating": hydrating_keys,
            "transferring": transferring,
            "queued": queued,
        }
        try:
            atomic_write_json(RUNTIME_STATE_FILE, payload)
        except Exception:
            pass

    def _invalidate_nautilus_paths(self, paths: list[str]) -> None:
        """Toca suavemente el mtime de metadatos o dispara evento Gio para refrescar emblemas."""
        _, meta_dir = self.get_vfs_dirs()
        if not meta_dir:
            return
        for p in paths:
            rel = _normalize_rel_path(p, self.settings.mount_dir)
            if not rel:
                continue
            mf = meta_dir / rel
            if mf.exists():
                try:
                    os.utime(mf, None)
                except OSError:
                    pass
