"""Сквозные проверки API на уже запущенном локальном Compose-стенде."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE = os.environ.get("PORTAL_BASE_URL", "http://127.0.0.1:8081")
AUTHOR = {"X-Actor-Role": "author", "X-Actor-Ref": "smoke-author"}
OTHER_AUTHOR = {"X-Actor-Role": "author", "X-Actor-Ref": "other-author"}
MODERATOR = {"X-Actor-Role": "moderator", "X-Actor-Ref": "smoke-moderator"}


def call(method: str, path: str, data: dict | None = None, headers: dict | None = None):
    body = json.dumps(data).encode() if data is not None else None
    request_headers = dict(headers or {})
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    request = Request(BASE + path, data=body, method=method, headers=request_headers)
    try:
        with urlopen(request, timeout=5) as response:
            raw = response.read().decode()
            if not raw:
                return response.status, None
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw
    except HTTPError as error:
        raw = error.read().decode()
        if not raw:
            return error.code, None
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, raw


def expect(expected: int, method: str, path: str, data: dict | None = None, headers: dict | None = None):
    status, payload = call(method, path, data, headers)
    assert status == expected, f"{method} {path}: expected {expected}, got {status}: {payload}"
    return payload


def submit(title: str) -> int:
    result = expect(201, "POST", "/contents", {"title": title, "body": "Синтетический текст для проверки"}, AUTHOR)
    assert result["status"] == "pending"
    return result["content_id"]


def main() -> None:
    expect(200, "GET", "/health")
    expect(401, "POST", "/contents", {"title": "x", "body": "y"})
    expect(403, "POST", "/contents", {"title": "x", "body": "y"}, MODERATOR)

    first = submit("Smoke review flow")
    expect(404, "GET", f"/contents/{first}", headers=OTHER_AUTHOR)
    expect(400, "POST", f"/contents/{first}/moderation", {"decision": "unknown"}, MODERATOR)
    rejected = expect(200, "POST", f"/contents/{first}/moderation", {"decision": "prohibited", "reason_code": "other"}, MODERATOR)
    assert rejected["label"] == "Запрещено" and rejected["status"] == "rejected"
    explanation = expect(200, "GET", f"/contents/{first}", headers=AUTHOR)
    assert explanation["moderation"]["label"] == "Запрещено"
    assert explanation["moderation"]["reason"] == "Иная причина, указанная модератором"
    appeal = expect(201, "POST", f"/contents/{first}/appeals", {}, AUTHOR)
    resolved = expect(200, "POST", f"/appeals/{appeal['appeal_id']}/resolve", {"outcome": "overturned"}, MODERATOR)
    assert resolved["content_status"] == "pending"
    expect(200, "POST", f"/contents/{first}/moderation", {"decision": "detailed_review"}, MODERATOR)
    review_queue = expect(200, "GET", "/moderation/queue?status=needs_review", headers=MODERATOR)
    assert any(item["content_id"] == first for item in review_queue["items"])
    allowed = expect(200, "POST", f"/contents/{first}/moderation", {"decision": "allowed"}, MODERATOR)
    assert allowed["label"] == "Разрешено" and allowed["status"] == "approved"
    expect(200, "POST", f"/contents/{first}/publish", headers=MODERATOR)
    listing = expect(200, "GET", "/contents")
    assert any(item["content_id"] == first for item in listing["items"])
    expect(200, "GET", f"/contents/{first}")

    second = submit("Smoke upheld appeal")
    expect(200, "POST", f"/contents/{second}/moderation", {"decision": "prohibited", "reason_code": "other"}, MODERATOR)
    appeal2 = expect(201, "POST", f"/contents/{second}/appeals", {}, AUTHOR)
    kept = expect(200, "POST", f"/appeals/{appeal2['appeal_id']}/resolve", {"outcome": "upheld"}, MODERATOR)
    assert kept["content_status"] == "rejected"

    legacy = expect(202, "POST", "/events", {"content_id": "legacy-smoke", "event_type": "content_submitted", "actor_role": "author", "actor_ref": "smoke-author", "body": "MUST_NOT_BE_LOGGED"})
    assert legacy["status"] == "accepted"
    metrics = expect(200, "GET", "/metrics")
    assert "portal_requests_total" in metrics
    print("PASS: health, role checks, moderation decisions, publication, appeals, legacy event and metrics")


if __name__ == "__main__":
    main()
