"""End-to-end smoke test for the audited task-outcome workflow.

Uses a temporary vault and never reads or writes the user's live health data.
"""
from __future__ import annotations

import json
import gc
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path


def request(base: str, path: str, payload: dict | None = None, expected: int = 200):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status, body = response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, json.load(exc)
    assert status == expected, (path, status, body)
    return body


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="fhh-action-smoke-") as temp:
        os.environ["FHH_DATA_HOME"] = temp
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import app

        server = app.create_server(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            person = request(base, "/api/person", {"name": "Workflow Test", "relation": "Self"})
            created = request(base, "/api/action", {
                "person_id": person["id"],
                "title": "Complete planned investigation",
                "action_type": "test",
                "due_date": "2026-08-20",
                "priority": "high",
                "reason": "Documented follow-up plan",
                "responsible_person": "Self",
            })
            action_id = created["id"]

            request(base, f"/api/action/{action_id}/edit", {
                "person_id": person["id"],
                "title": "Complete planned investigation",
                "action_type": "test",
                "due_date": "2026-08-21",
                "priority": "normal",
                "reason": "Documented follow-up plan",
                "responsible_person": "Self",
                "recurrence": "once",
                "notes": "Bring the source report",
            })
            request(base, f"/api/action/{action_id}/resolve", {"outcome": "deferred", "reason": "Waiting for appointment"}, 400)
            deferred = request(base, f"/api/action/{action_id}/resolve", {
                "outcome": "deferred",
                "reason": "Waiting for appointment",
                "due_date": "2026-09-01",
            })
            assert deferred["action"]["status"] == "deferred"
            assert request(base, "/api/dashboard")["stats"]["open_actions"] == 1

            done = request(base, f"/api/action/{action_id}/resolve", {
                "outcome": "done",
                "outcome_date": "2026-08-14",
                "completion_evidence": "Performed at clinic; result stored separately.",
            })
            assert done["action"]["status"] == "done"
            assert done["action"]["completion_evidence"]
            assert request(base, "/api/dashboard")["stats"]["open_actions"] == 0

            reopened = request(base, f"/api/action/{action_id}/resolve", {"outcome": "reopen", "due_date": "2026-09-02"})
            assert reopened["action"]["status"] == "open"
            cancelled = request(base, f"/api/action/{action_id}/resolve", {
                "outcome": "cancelled",
                "outcome_date": "2026-08-14",
            })
            assert cancelled["action"]["status"] == "cancelled"
            assert cancelled["action"]["outcome_reason"] == "Cancelled / no longer needed (no note provided)."

            reopened_again = request(base, f"/api/action/{action_id}/resolve", {"outcome": "reopen", "due_date": "2026-09-03"})
            assert reopened_again["action"]["status"] == "open"
            declined = request(base, f"/api/action/{action_id}/resolve", {
                "outcome": "declined",
                "outcome_date": "2026-08-16",
            })
            assert declined["action"]["status"] == "declined"
            assert declined["action"]["outcome_reason"] == "Decided not to proceed (no note provided)."

            history = request(base, f"/api/action/{action_id}/history")
            event_types = {event["event_type"] for event in history["history"]}
            assert {"created", "edited", "deferred", "done", "reopen", "cancelled", "declined"} <= event_types
            print(json.dumps({"status": "ok", "events": len(history["history"]), "final_status": history["action"]["status"]}, sort_keys=True))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            gc.collect()


if __name__ == "__main__":
    main()
