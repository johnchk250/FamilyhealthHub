from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
import webbrowser
from contextlib import closing

import init_db
from ai_runtime import RUNTIMES, close_antigravity_cli, close_codex_app_server
from app import create_server
from storage import DB_PATH

WINDOW_STATE_KEY = "desktop_window_state"
DEFAULT_WIDTH = 1180
DEFAULT_HEIGHT = 760
MIN_WIDTH = 900
MIN_HEIGHT = 620
WINDOW_MARGIN = 24


def load_window_state() -> dict:
    try:
        with closing(sqlite3.connect(DB_PATH)) as c:
            row = c.execute("SELECT value FROM app_meta WHERE key=?", (WINDOW_STATE_KEY,)).fetchone()
        value = json.loads(row[0]) if row else {}
        return value if isinstance(value, dict) else {}
    except (OSError, sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
        return {}


def save_window_state(state: dict) -> None:
    try:
        with closing(sqlite3.connect(DB_PATH)) as c:
            c.execute(
                "INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)",
                (WINDOW_STATE_KEY, json.dumps(state)),
            )
            c.commit()
    except (OSError, sqlite3.Error):
        pass


def screen_work_area(screen) -> tuple[int, int, int, int]:
    frame = getattr(screen, "frame", None)
    return (
        int(getattr(frame, "X", screen.x)),
        int(getattr(frame, "Y", screen.y)),
        int(getattr(frame, "Width", screen.width)),
        int(getattr(frame, "Height", screen.height)),
    )


def usable_window_state(saved: dict, screens: list) -> dict:
    if not screens:
        return {"width": DEFAULT_WIDTH, "height": DEFAULT_HEIGHT, "maximized": False}
    areas = [screen_work_area(s) for s in screens]
    x, y = saved.get("x"), saved.get("y")
    width, height = saved.get("width"), saved.get("height")
    valid_numbers = all(isinstance(v, int) and not isinstance(v, bool) for v in (x, y, width, height))
    target = None
    if valid_numbers:
        for area in areas:
            ax, ay, aw, ah = area
            # A visible title-bar-sized intersection makes the saved position recoverable.
            if x < ax + aw - 80 and x + width > ax + 80 and y < ay + ah - 32 and y + 32 > ay:
                target = area
                break
    if target is None:
        target = areas[0]
        ax, ay, aw, ah = target
        width = min(DEFAULT_WIDTH, max(MIN_WIDTH, aw - 2 * WINDOW_MARGIN))
        height = min(DEFAULT_HEIGHT, max(MIN_HEIGHT, ah - 2 * WINDOW_MARGIN))
        x = ax + max(0, (aw - width) // 2)
        y = ay + max(0, (ah - height) // 2)
        maximized = False
    else:
        ax, ay, aw, ah = target
        width = min(max(width, MIN_WIDTH), max(MIN_WIDTH, aw - 2 * WINDOW_MARGIN))
        height = min(max(height, MIN_HEIGHT), max(MIN_HEIGHT, ah - 2 * WINDOW_MARGIN))
        x = min(max(x, ax), ax + aw - 80)
        y = min(max(y, ay), ay + ah - 32)
        maximized = bool(saved.get("maximized"))
    return {"x": x, "y": y, "width": width, "height": height, "maximized": maximized}


class WindowStateTracker:
    def __init__(self, initial: dict):
        self.state = dict(initial)
        self.normal = {k: initial[k] for k in ("x", "y", "width", "height")}

    def moved(self, x: int, y: int) -> None:
        if not self.state.get("maximized"):
            self.normal.update(x=int(x), y=int(y))

    def resized(self, width: int, height: int) -> None:
        if not self.state.get("maximized") and width >= MIN_WIDTH and height >= MIN_HEIGHT:
            self.normal.update(width=int(width), height=int(height))

    def maximized(self) -> None:
        self.state["maximized"] = True

    def restored(self) -> None:
        self.state["maximized"] = False

    def closing(self) -> None:
        save_window_state({**self.normal, "maximized": bool(self.state.get("maximized"))})


class DesktopBridge:
    def drag_file(self, path):
        import native_drag

        hwnd = None
        try:
            import webview as _wv

            if _wv.windows:
                hwnd = int(_wv.windows[0].native.Handle)
        except Exception:
            hwnd = None

        # DoDragDrop must run on the UI thread that owns the input queue,
        # otherwise GetKeyState sees the wrong button state and the drag
        # drops immediately when the cursor leaves the chip.
        try:
            import webview as _wv2

            win = _wv2.windows[0] if _wv2.windows else None
            if win and hasattr(win.native, "Invoke"):
                native = win.native
                if native.InvokeRequired:
                    from System import Action

                    result: dict = {}
                    error: dict = {}

                    def _do():
                        try:
                            result["r"] = native_drag.ole_drag_file(path, hwnd)
                        except BaseException as e:
                            error["e"] = e

                    native.Invoke(Action(_do))
                    if "e" in error:
                        raise error["e"]
                    return result.get("r", {"ok": True})
        except BaseException:
            pass
        return native_drag.ole_drag_file(path, hwnd)

    def reveal_in_explorer(self, path):
        import subprocess

        p = str(path or "").strip()
        if not p:
            raise ValueError("No file to reveal")
        subprocess.Popen(["explorer", "/select,", p])
        return {"ok": True}


def main() -> int:
    boot_view = ""
    if len(sys.argv) >= 3 and sys.argv[1] == "--view":
        candidate = sys.argv[2].strip()
        if candidate and all(ch.isalnum() or ch in ":-_" for ch in candidate):
            boot_view = candidate
    init_db.initialize()
    httpd = create_server(0)
    port = httpd.server_address[1]
    fragment = httpd.api_token + ("|" + boot_view if boot_view else "")
    url = f"http://127.0.0.1:{port}/#{fragment}"
    thread = threading.Thread(target=httpd.serve_forever, name="FamilyHealthHubServer", daemon=True)
    thread.start()
    try:
        import webview
    except Exception:
        # Fallback keeps the app usable if pywebview failed to install.
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            httpd.shutdown()
            httpd.server_close()
            RUNTIMES.stop()
            close_codex_app_server()
            close_antigravity_cli()
        return 0

    geometry = usable_window_state(load_window_state(), list(webview.screens))
    tracker = WindowStateTracker(geometry)
    window = webview.create_window(
        "Family Health Hub",
        url,
        width=geometry["width"],
        height=geometry["height"],
        x=geometry["x"],
        y=geometry["y"],
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        maximized=geometry["maximized"],
        confirm_close=False,
        background_color="#0b1217",
        js_api=DesktopBridge(),
    )
    window.events.moved += tracker.moved
    window.events.resized += tracker.resized
    window.events.maximized += tracker.maximized
    window.events.restored += tracker.restored
    window.events.closing += tracker.closing
    try:
        webview.start(debug=False, private_mode=False)
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        finally:
            RUNTIMES.stop()
            close_codex_app_server()
            close_antigravity_cli()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
