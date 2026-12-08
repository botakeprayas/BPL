"""Live updates: one 'room' per match. The scorer's request calls notify(); every spectator's WebSocket
in that room receives a small message and re-fetches what it is showing.

Works inside ONE server process (run uvicorn without --workers). notify() is safe to call from any thread."""
from __future__ import annotations

import asyncio
import threading


class Conn:
    """One connected spectator. The queue lives on the event loop that owns the WebSocket."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue = asyncio.Queue()


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[int, set[Conn]] = {}
        self._seq: dict[int, int] = {}
        self._lock = threading.Lock()

    def connect(self, match_id: int) -> Conn:
        """Call from the WebSocket handler (inside the event loop)."""
        conn = Conn()
        with self._lock:
            self._rooms.setdefault(match_id, set()).add(conn)
        return conn

    def disconnect(self, match_id: int, conn: Conn) -> None:
        with self._lock:
            room = self._rooms.get(match_id)
            if room is not None:
                room.discard(conn)
                if not room:
                    del self._rooms[match_id]

    def seq(self, match_id: int) -> int:
        return self._seq.get(match_id, 0)

    def count(self, match_id: int | None = None) -> int:
        with self._lock:
            if match_id is not None:
                return len(self._rooms.get(match_id, ()))
            return sum(len(r) for r in self._rooms.values())

    def notify(self, match_id: int, kind: str = "update") -> int:
        """Tell everyone watching this match that something changed. Returns how many were told."""
        with self._lock:
            self._seq[match_id] = seq = self._seq.get(match_id, 0) + 1
            targets = list(self._rooms.get(match_id, ()))
        payload = {"type": "update", "match_id": match_id, "kind": kind, "seq": seq}
        told = 0
        for conn in targets:
            try:
                conn.loop.call_soon_threadsafe(conn.queue.put_nowait, payload)
                told += 1
            except RuntimeError:  # that event loop has already closed
                pass
        return told


manager = ConnectionManager()