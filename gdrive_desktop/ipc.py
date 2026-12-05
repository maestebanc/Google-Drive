"""Servidor y cliente IPC sobre Unix Domain Socket para Nautilus y CLI."""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Any, Callable

from .config import SOCKET_PATH


class IPCServer:
    """Servidor JSON por línea sobre socket Unix local."""

    def __init__(self, handler: Callable[[dict[str, Any]], dict[str, Any]], sock_path: Path = SOCKET_PATH):
        self.handler = handler
        self.sock_path = sock_path
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.sock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o600)
        srv.listen(16)
        srv.settimeout(1.0)
        self._sock = srv
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="ipc-server", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set() and self._sock:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(15.0)
            try:
                chunks: list[bytes] = []
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    if b"\n" in data:
                        break
                raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
                if not raw:
                    return
                req = json.loads(raw)
                resp = self.handler(req)
            except Exception as exc:
                resp = {"ok": False, "error": str(exc)}
            try:
                conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass


def send_ipc_command(payload: dict[str, Any], timeout: float = 8.0, sock_path: Path = SOCKET_PATH) -> dict[str, Any]:
    """Envía una orden JSON al demonio en ejecución y devuelve su respuesta."""
    if not sock_path.exists():
        return {"ok": False, "error": "El demonio de Google Drive no está en ejecución."}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.settimeout(timeout)
            cli.connect(str(sock_path))
            cli.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                buf = cli.recv(65536)
                if not buf:
                    break
                chunks.append(buf)
                if b"\n" in buf:
                    break
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            return json.loads(raw) if raw else {"ok": False, "error": "Respuesta vacía del demonio."}
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Demonio no disponible ({exc})"}
