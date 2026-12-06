import os
import time
import uuid
from collections import deque
from typing import Any, Deque, Dict, List, Optional


def get_slow_threshold_ms() -> float:
    try:
        return max(500.0, float(os.getenv("TV_SLOW_DIAG_THRESHOLD_MS", "3500")))
    except ValueError:
        return 3500.0


class PlaybackDiagnosticsRecorder:
    """
    Bounded in-memory ring-buffer diagnostics for VLC startup and seeking.
    Never stores tokens, cookies, or session credentials.
    """

    def __init__(
        self,
        max_sessions: int = 16,
        max_events_per_session: int = 120,
        max_incidents: int = 20,
    ):
        self.max_sessions = max_sessions
        self.max_events_per_session = max_events_per_session
        self.max_incidents = max_incidents
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._session_order: Deque[str] = deque()
        self._incidents: Deque[Dict[str, Any]] = deque(maxlen=max_incidents)
        self._latest_session_key: Optional[str] = None

    @staticmethod
    def make_key(chat_id: Any, message_id: int, session_id: str = "default") -> str:
        norm_cid = str(chat_id).lstrip("-").replace("100", "", 1)
        return f"{norm_cid}:{int(message_id)}:{session_id or 'default'}"

    def _ensure_session(self, key: str, action: str = "unknown", media: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        sess = self._sessions.get(key)
        if sess is None:
            while len(self._sessions) >= self.max_sessions and self._session_order:
                old_k = self._session_order.popleft()
                if old_k != key:
                    self._sessions.pop(old_k, None)
            sess = {
                "key": key,
                "action": action,
                "media": media or {},
                "started_mono": time.monotonic(),
                "events": deque(maxlen=self.max_events_per_session),
            }
            self._sessions[key] = sess
            self._session_order.append(key)
        elif media:
            sess["media"].update(media)
        self._latest_session_key = key
        return sess

    def record(
        self,
        chat_id: Any,
        message_id: int,
        event_type: str,
        session_id: str = "default",
        action: Optional[str] = None,
        **fields: Any,
    ) -> None:
        key = self.make_key(chat_id, message_id, session_id)
        sess = self._ensure_session(key, action=action or "playback")
        if action:
            sess["action"] = action
        now_mono = time.monotonic()
        ev: Dict[str, Any] = {
            "t_rel_ms": round((now_mono - sess["started_mono"]) * 1000.0, 1),
            "ts_wall": round(time.time(), 3),
            "event": event_type,
        }
        for k, v in fields.items():
            if k in ("token", "playback_token", "grant", "cookie", "authorization", "session_string"):
                continue
            ev[k] = v
        sess["events"].append(ev)

    def capture_incident(
        self,
        trigger: str,
        chat_id: Optional[Any] = None,
        message_id: Optional[int] = None,
        session_id: str = "default",
        duration_ms: Optional[float] = None,
        note: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        key = None
        if chat_id is not None and message_id is not None:
            cand = self.make_key(chat_id, message_id, session_id)
            if cand in self._sessions:
                key = cand
            else:
                prefix = f"{str(chat_id).lstrip('-').replace('100', '', 1)}:{int(message_id)}:"
                for k in reversed(list(self._session_order)):
                    if k.startswith(prefix) and k in self._sessions:
                        key = k
                        break
        if key is None:
            key = self._latest_session_key
        sess = self._sessions.get(key) if key else None
        if not sess:
            return None

        incident = {
            "incident_id": f"inc_{uuid.uuid4().hex[:8]}",
            "trigger": trigger,
            "captured_at": round(time.time(), 3),
            "session_key": key,
            "action": sess.get("action"),
            "duration_ms": round(duration_ms, 1) if duration_ms is not None else None,
            "note": note,
            "events": list(sess["events"]),
        }
        self._incidents.append(incident)
        return incident

    def get_incidents(self, limit: int = 10) -> List[Dict[str, Any]]:
        items = list(self._incidents)
        return items[-max(1, min(limit, self.max_incidents)) :]

    def clear(self) -> None:
        self._sessions.clear()
        self._session_order.clear()
        self._incidents.clear()
        self._latest_session_key = None


playback_diagnostics = PlaybackDiagnosticsRecorder()
