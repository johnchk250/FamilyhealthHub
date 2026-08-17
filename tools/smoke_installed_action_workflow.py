"""Read-only smoke test of the deployed action workflow and live migration."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
import urllib.request
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", type=Path, default=Path(r"C:\Users\EO005119\AppData\Local\Programs\FamilyHealthHub"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.install_dir))
    import app

    connection = sqlite3.connect(app.DB_PATH)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(actions)")}
    action_count = connection.execute("SELECT COUNT(*) FROM actions").fetchone()[0]
    event_count = connection.execute("SELECT COUNT(*) FROM action_events").fetchone()[0]
    baseline_count = connection.execute("SELECT COUNT(*) FROM action_events WHERE event_type='baseline'").fetchone()[0]
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
    connection.close()

    server = app.create_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        def get(path: str):
            with urllib.request.urlopen(base + path, timeout=5) as response:
                content_type = response.headers.get("Content-Type", "")
                return json.load(response) if "json" in content_type else response.read().decode("utf-8")

        dashboard = get("/api/dashboard")
        actions = get("/api/actions")
        history = get(f"/api/action/{actions[0]['id']}/history")
        js = get("/static/app.js")
        assert dashboard["stats"]["open_actions"] == 7
        assert len(actions) == action_count == 29
        assert history["history"]
        assert "Update outcome" in js and "Deferred / rescheduled" in js
        assert {"outcome_reason", "resolved_at", "superseded_by_action_id"} <= columns
        assert baseline_count == action_count
        assert event_count >= baseline_count
        assert integrity == "ok" and foreign_keys == []
        print(json.dumps({
            "status": "ok",
            "actions": action_count,
            "baseline_events": baseline_count,
            "open_actions": dashboard["stats"]["open_actions"],
            "deployed_ui": True,
        }, sort_keys=True))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
