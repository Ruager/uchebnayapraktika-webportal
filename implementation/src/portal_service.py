"""Учебный backend веб-портала с модерацией и аудитом событий.

Сервис предназначен для локального демонстрационного стенда. Заголовки X-Actor-*
идентифицируют роль без полноценной аутентификации и не подходят для публикации в сети.
Тексты публикаций сохраняются в PostgreSQL, но не попадают в журналы приложения.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import dict_row


PORT = int(os.environ.get("PORTAL_AUDIT_PORT", "8080"))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://portal:portal-demo-password@localhost:5432/portal"
)
MAX_BODY_BYTES = 16 * 1024
ACTOR_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
CONTENT_ID_RE = ACTOR_RE
DECISIONS = {
    "allowed": ("approved", "Разрешено"),
    "prohibited": ("rejected", "Запрещено"),
    "detailed_review": ("needs_review", "Требует детальной проверки"),
}
REASON_CODES = {"spam", "prohibited_content", "personal_data", "copyright", "other"}

logger = logging.getLogger("portal")
logger.setLevel(logging.INFO)
stream = logging.StreamHandler(sys.stdout)
stream.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(stream)

COUNTERS = {"accepted": 0, "rejected": 0}
COUNTER_LOCK = threading.Lock()


def db_connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=3)


def audit(conn, content_id, external_ref, event_type, role, actor_ref, request_id, reason=None):
    conn.execute(
        """INSERT INTO audit_events
           (content_id, external_content_ref, event_type, actor_role, actor_ref, request_id, reason_code)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (content_id, external_ref, event_type, role, actor_ref, request_id, reason),
    )


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


class PortalHandler(BaseHTTPRequestHandler):
    server_version = "StudyPortal/1.0"
    sys_version = ""

    def log_message(self, _format: str, *_args: object) -> None:
        # Не журналируем IP, путь с параметрами, заголовки или текст запроса.
        return

    @property
    def request_id(self) -> str:
        value = self.headers.get("X-Request-ID", "")
        return value if re.fullmatch(r"[A-Fa-f0-9-]{1,64}", value) else uuid.uuid4().hex

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        if status >= 400:
            with COUNTER_LOCK:
                COUNTERS["rejected"] += 1

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise ApiError(415, "application_json_required")
        length = self.headers.get("Content-Length", "")
        if not length.isdigit():
            raise ApiError(411, "content_length_required")
        if int(length) > MAX_BODY_BYTES:
            raise ApiError(413, "request_too_large")
        try:
            value = json.loads(self.rfile.read(int(length)).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "invalid_json") from None
        if not isinstance(value, dict):
            raise ApiError(400, "body_must_be_object")
        return value

    def _actor(self, required_role: str | None = None) -> tuple[str, str]:
        role = self.headers.get("X-Actor-Role", "")
        ref = self.headers.get("X-Actor-Ref", "")
        if role not in {"author", "moderator"} or not ACTOR_RE.fullmatch(ref):
            raise ApiError(401, "actor_headers_required")
        if required_role and role != required_role:
            raise ApiError(403, "actor_role_forbidden")
        return role, ref

    def _run(self, fn) -> None:
        try:
            fn()
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.code, "request_id": self.request_id})
        except psycopg.Error:
            logger.exception(json.dumps({"level": "error", "message": "database_error", "request_id": self.request_id}))
            self._send_json(503, {"error": "storage_unavailable", "request_id": self.request_id})
        except (ValueError, TypeError):
            self._send_json(400, {"error": "invalid_request", "request_id": self.request_id})

    def do_GET(self) -> None:  # noqa: N802
        route = urlsplit(self.path)
        if route.path == "/health":
            try:
                with db_connect() as conn:
                    conn.execute("SELECT 1")
                self._send_json(200, {"status": "ok"})
            except psycopg.Error:
                self._send_json(503, {"status": "unavailable"})
            return
        if route.path == "/metrics":
            with COUNTER_LOCK:
                counters = dict(COUNTERS)
            body = (
                "# HELP portal_requests_total Accepted or rejected requests on this API replica.\n"
                "# TYPE portal_requests_total counter\n"
                f'portal_requests_total{{result="accepted"}} {counters["accepted"]}\n'
                f'portal_requests_total{{result="rejected"}} {counters["rejected"]}\n'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if route.path == "/contents":
            self._run(lambda: self._list_published())
            return
        if route.path == "/moderation/queue":
            self._run(lambda: self._moderation_queue())
            return
        if route.path.startswith("/contents/"):
            self._run(lambda: self._get_content(route.path.rsplit("/", 1)[-1]))
            return
        if route.path == "/":
            self._send_json(200, {
                "service": "Учебный backend веб-портала",
                "endpoints": ["POST /contents", "GET /contents", "GET /moderation/queue", "POST /contents/{id}/moderation", "POST /contents/{id}/publish", "POST /contents/{id}/appeals", "POST /appeals/{id}/resolve", "GET /health", "GET /metrics"],
            })
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        route = urlsplit(self.path).path.rstrip("/")
        if route == "/contents":
            self._run(self._submit_content)
        elif route == "/events":
            self._run(self._legacy_event)
        elif route.startswith("/contents/") and route.endswith("/moderation"):
            content_id = route.split("/")[2]
            self._run(lambda: self._moderate(content_id))
        elif route.startswith("/contents/") and route.endswith("/publish"):
            content_id = route.split("/")[2]
            self._run(lambda: self._publish(content_id))
        elif route.startswith("/contents/") and route.endswith("/appeals"):
            content_id = route.split("/")[2]
            self._run(lambda: self._appeal(content_id))
        elif route.startswith("/appeals/") and route.endswith("/resolve"):
            appeal_id = route.split("/")[2]
            self._run(lambda: self._resolve_appeal(appeal_id))
        else:
            self._send_json(404, {"error": "not_found"})

    def _submit_content(self) -> None:
        role, actor = self._actor("author")
        data = self._read_json()
        title, body = data.get("title"), data.get("body")
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise ApiError(400, "invalid_title")
        if not isinstance(body, str) or not body.strip() or len(body.encode("utf-8")) > 12_000:
            raise ApiError(400, "invalid_body")
        with db_connect() as conn:
            row = conn.execute(
                "INSERT INTO content_items (author_ref, title, body, status) VALUES (%s,%s,%s,'pending') RETURNING content_id, created_at",
                (actor, title.strip(), body.strip()),
            ).fetchone()
            audit(conn, row["content_id"], None, "content_submitted", role, actor, self.request_id)
        self._accepted("content_submitted", row["content_id"])
        self._send_json(201, {"content_id": row["content_id"], "status": "pending", "created_at": row["created_at"].isoformat()})

    def _moderate(self, raw_id: str) -> None:
        role, actor = self._actor("moderator")
        data = self._read_json()
        decision = data.get("decision")
        if decision not in DECISIONS:
            raise ApiError(400, "decision_must_be_allowed_prohibited_or_detailed_review")
        reason = data.get("reason_code")
        note = data.get("public_note")
        if reason is not None and reason not in REASON_CODES:
            raise ApiError(400, "unknown_reason_code")
        if decision == "prohibited" and reason is None:
            raise ApiError(400, "reason_code_required")
        if note is not None and (not isinstance(note, str) or len(note) > 500):
            raise ApiError(400, "invalid_public_note")
        content_id = self._content_id(raw_id)
        status, label = DECISIONS[decision]
        with db_connect() as conn:
            row = conn.execute("SELECT status FROM content_items WHERE content_id=%s FOR UPDATE", (content_id,)).fetchone()
            if not row:
                raise ApiError(404, "content_not_found")
            if row["status"] not in {"pending", "needs_review"}:
                raise ApiError(409, "content_not_in_moderation_queue")
            conn.execute("UPDATE content_items SET status=%s, updated_at=now() WHERE content_id=%s", (status, content_id))
            conn.execute(
                "INSERT INTO moderation_decisions (content_id, moderator_ref, decision, reason_code, public_note) VALUES (%s,%s,%s,%s,%s)",
                (content_id, actor, decision, reason, note),
            )
            event = {"allowed": "content_allowed", "prohibited": "content_prohibited", "detailed_review": "content_flagged_for_review"}[decision]
            audit(conn, content_id, None, event, role, actor, self.request_id, reason)
        self._accepted(event, content_id)
        self._send_json(200, {"content_id": content_id, "decision": decision, "label": label, "status": status})

    def _publish(self, raw_id: str) -> None:
        role, actor = self._actor("moderator")
        content_id = self._content_id(raw_id)
        with db_connect() as conn:
            row = conn.execute("UPDATE content_items SET status='published', updated_at=now() WHERE content_id=%s AND status='approved' RETURNING content_id", (content_id,)).fetchone()
            if not row:
                exists = conn.execute("SELECT 1 FROM content_items WHERE content_id=%s", (content_id,)).fetchone()
                raise ApiError(409 if exists else 404, "content_not_approved" if exists else "content_not_found")
            audit(conn, content_id, None, "content_published", role, actor, self.request_id)
        self._accepted("content_published", content_id)
        self._send_json(200, {"content_id": content_id, "status": "published"})

    def _appeal(self, raw_id: str) -> None:
        role, actor = self._actor("author")
        content_id = self._content_id(raw_id)
        with db_connect() as conn:
            row = conn.execute("SELECT author_ref,status FROM content_items WHERE content_id=%s FOR UPDATE", (content_id,)).fetchone()
            if not row:
                raise ApiError(404, "content_not_found")
            if row["author_ref"] != actor:
                raise ApiError(403, "content_owner_required")
            if row["status"] != "rejected":
                raise ApiError(409, "only_rejected_content_can_be_appealed")
            appeal = conn.execute("INSERT INTO content_appeals (content_id, author_ref) VALUES (%s,%s) RETURNING appeal_id, opened_at", (content_id, actor)).fetchone()
            audit(conn, content_id, None, "appeal_submitted", role, actor, self.request_id)
        self._accepted("appeal_submitted", content_id)
        self._send_json(201, {"appeal_id": appeal["appeal_id"], "status": "open", "opened_at": appeal["opened_at"].isoformat()})

    def _resolve_appeal(self, raw_id: str) -> None:
        role, actor = self._actor("moderator")
        appeal_id = self._positive_id(raw_id)
        data = self._read_json()
        outcome = data.get("outcome")
        if outcome not in {"upheld", "overturned"}:
            raise ApiError(400, "outcome_must_be_upheld_or_overturned")
        with db_connect() as conn:
            appeal = conn.execute("SELECT content_id FROM content_appeals WHERE appeal_id=%s AND status='open' FOR UPDATE", (appeal_id,)).fetchone()
            if not appeal:
                raise ApiError(404, "open_appeal_not_found")
            conn.execute("UPDATE content_appeals SET status=%s, closed_at=now(), resolved_by=%s WHERE appeal_id=%s", (outcome, actor, appeal_id))
            if outcome == "overturned":
                conn.execute("UPDATE content_items SET status='pending', updated_at=now() WHERE content_id=%s", (appeal["content_id"],))
            audit(conn, appeal["content_id"], None, "appeal_resolved", role, actor, self.request_id)
        self._accepted("appeal_resolved", appeal["content_id"])
        self._send_json(200, {"appeal_id": appeal_id, "status": outcome, "content_status": "pending" if outcome == "overturned" else "rejected"})

    def _get_content(self, raw_id: str) -> None:
        content_id = self._content_id(raw_id)
        with db_connect() as conn:
            row = conn.execute("SELECT content_id,author_ref,title,body,status,created_at,updated_at FROM content_items WHERE content_id=%s", (content_id,)).fetchone()
        if not row:
            raise ApiError(404, "content_not_found")
        if row["status"] != "published":
            role, actor = self._actor()
            if role != "moderator" and not (role == "author" and actor == row["author_ref"]):
                raise ApiError(404, "content_not_found")
        value = self._content_dict(row, include_body=True)
        with db_connect() as conn:
            decision = conn.execute(
                """SELECT d.decision, r.public_label AS reason, d.public_note, d.created_at
                   FROM moderation_decisions AS d
                   LEFT JOIN moderation_reasons AS r USING (reason_code)
                   WHERE d.content_id=%s ORDER BY d.created_at DESC LIMIT 1""",
                (content_id,),
            ).fetchone()
        if decision:
            labels = {key: label for key, (_status, label) in DECISIONS.items()}
            value["moderation"] = {
                "decision": decision["decision"],
                "label": labels[decision["decision"]],
                "reason": decision["reason"],
                "public_note": decision["public_note"],
                "decided_at": decision["created_at"].isoformat(),
            }
        else:
            value["moderation"] = None
        self._send_json(200, value)

    def _list_published(self) -> None:
        limit = 50
        query = parse_qs(urlsplit(self.path).query)
        if "limit" in query:
            try:
                limit = min(100, max(1, int(query["limit"][0])))
            except ValueError:
                raise ApiError(400, "invalid_limit") from None
        with db_connect() as conn:
            rows = conn.execute("SELECT content_id,title,body,status,created_at,updated_at FROM content_items WHERE status='published' ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()
        self._send_json(200, {"items": [self._content_dict(row, include_body=True) for row in rows]})

    def _moderation_queue(self) -> None:
        self._actor("moderator")
        query = parse_qs(urlsplit(self.path).query)
        status = query.get("status", ["pending"])[0]
        if status not in {"pending", "needs_review"}:
            raise ApiError(400, "queue_status_must_be_pending_or_needs_review")
        with db_connect() as conn:
            rows = conn.execute("SELECT content_id,title,body,status,created_at,updated_at FROM content_items WHERE status=%s ORDER BY created_at LIMIT 100", (status,)).fetchall()
        self._send_json(200, {"items": [self._content_dict(row, include_body=True) for row in rows]})

    def _legacy_event(self) -> None:
        data = self._read_json()
        ref = data.get("content_id")
        event_type = data.get("event_type")
        role, actor = data.get("actor_role"), data.get("actor_ref")
        if not isinstance(ref, str) or not CONTENT_ID_RE.fullmatch(ref):
            raise ApiError(400, "invalid_content_id")
        allowed = {"content_submitted", "content_approved", "content_rejected", "content_published", "content_removed", "appeal_submitted", "appeal_resolved"}
        if event_type not in allowed or role not in {"author", "moderator", "system"} or not isinstance(actor, str) or not ACTOR_RE.fullmatch(actor):
            raise ApiError(400, "invalid_event")
        reason = data.get("reason_code")
        if reason is not None and reason not in REASON_CODES:
            raise ApiError(400, "unknown_reason_code")
        if event_type in {"content_rejected", "content_removed"} and reason is None:
            raise ApiError(400, "reason_code_required")
        with db_connect() as conn:
            audit(conn, None, ref, event_type, role, actor, self.request_id, reason)
        event_id = str(uuid.uuid4())
        self._accepted(event_type, ref)
        logger.info(json.dumps({"level": "info", "message": "moderation_event", "event_id": event_id, "content_id": ref, "event_type": event_type, "actor_role": role, "actor_ref": actor, "request_id": self.request_id}, separators=(",", ":")))
        self._send_json(202, {"event_id": event_id, "status": "accepted"})

    @staticmethod
    def _positive_id(raw: str) -> int:
        if not raw.isdigit() or int(raw) < 1:
            raise ApiError(400, "invalid_id")
        return int(raw)

    def _content_id(self, raw: str) -> int:
        return self._positive_id(raw)

    @staticmethod
    def _content_dict(row: dict, include_body: bool) -> dict:
        value = {"content_id": row["content_id"], "title": row["title"], "status": row["status"], "created_at": row["created_at"].isoformat(), "updated_at": row["updated_at"].isoformat()}
        if include_body:
            value["body"] = row["body"]
        return value

    def _accepted(self, event_type: str, content_id) -> None:
        with COUNTER_LOCK:
            COUNTERS["accepted"] += 1
        logger.info(json.dumps({"level": "info", "message": event_type, "content_id": content_id, "request_id": self.request_id}, separators=(",", ":")))


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), PortalHandler)
    server.daemon_threads = True
    logger.info(json.dumps({"level": "info", "message": "service_started", "port": PORT}))
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
