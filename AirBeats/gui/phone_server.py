# =============================================================================
# AirBeats — phone view server
# gui/phone_server.py
#
# Serves a mobile web page (gui/phone_page.py) on the local network so a phone
# on the same Wi-Fi can watch the glove live and control the app:
#   GET  /              the page
#   GET  /api/meta      instruments, scales (sent once)
#   GET  /api/state     latest state as JSON
#   GET  /api/stream    the same state, pushed live (Server-Sent Events)
#   POST /api/cmd       {"cmd": "...", "value": ...}  -> queued for the GUI
#
# Standard library only. Runs in its own threads; the Qt window publishes the
# state (publish) and runs the queued commands (commands) on its own thread,
# so no Qt object is ever touched from here.
# =============================================================================

import json
import queue
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gui.phone_page import PAGE, ICON_SVG

COMMANDS = {"connect", "disconnect", "record", "instrument", "scale", "volume",
            "tone", "rezero", "panic", "tilt"}
PORT_TRIES = 10
MAX_BODY = 4096


def lan_ips() -> list:
    """This PC's IPv4 addresses a phone on the same network can reach, the
    one used for the default route first. Sends no packets."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))     # UDP connect: picks a route only
            ips.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    ips = [ip for ip in ips if not ip.startswith(("127.", "169.254.", "0."))]
    return ips or ["127.0.0.1"]


class PhoneServer:
    def __init__(self, port: int, update_hz: float = 15, allow_control: bool = True):
        self.wanted_port = int(port)
        self.port = None
        self.update_interval = 1.0 / max(1.0, float(update_hz))
        self.allow_control = allow_control
        self.commands = queue.Queue(maxsize=200)
        self.meta = {}
        self.icon_png = None
        self.error = ""
        self._httpd = None
        self._thread = None
        self._running = False
        self._cond = threading.Condition()
        self._state = b"{}"
        self._version = 0
        self._clients = {}            # id -> client IP, one per open stream
        self._next_id = 0

    # -------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._running

    @property
    def clients(self) -> list:
        with self._cond:
            return sorted(set(self._clients.values()))

    def urls(self) -> list:
        return [f"http://{ip}:{self.port}/" for ip in lan_ips()] if self.port else []

    def start(self) -> bool:
        if self._running:
            return True
        self.error = ""
        for port in range(self.wanted_port, self.wanted_port + PORT_TRIES):
            try:
                httpd = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
                break
            except OSError as e:
                self.error = f"port {port}: {e.strerror or e}"
        else:
            print(f"[Phone] Could not start the phone view ({self.error}).")
            return False
        httpd.daemon_threads = True
        httpd.app = self
        self._httpd, self.port, self._running, self.error = httpd, port, True, ""
        self._thread = threading.Thread(target=httpd.serve_forever, name="phone-server",
                                        daemon=True)
        self._thread.start()
        print(f"[Phone] Phone view on {', '.join(self.urls())}")
        return True

    def stop(self):
        if not self._running:
            return
        with self._cond:
            self._running = False
            self._cond.notify_all()          # wake every open stream so it ends
        self._httpd.shutdown()
        self._httpd.server_close()
        self._httpd = self._thread = None
        with self._cond:
            self._clients.clear()
        print("[Phone] Phone view stopped.")

    def publish(self, state: dict):
        data = json.dumps(state, separators=(",", ":"), allow_nan=False,
                          default=_jsonable).encode("utf-8")
        with self._cond:
            self._state = data
            self._version += 1
            self._cond.notify_all()

    # --- used by the request handler ------------------------------------------
    def _snapshot(self):
        with self._cond:
            return self._version, self._state

    def _wait_newer(self, version, timeout):
        """Block until the state is newer than `version`, the server stops, or
        the timeout passes. Returns (version, data) or None when stopping."""
        with self._cond:
            self._cond.wait_for(lambda: self._version != version or not self._running,
                                timeout)
            if not self._running:
                return None
            return self._version, self._state

    def _add_client(self, ip):
        with self._cond:
            self._next_id += 1
            self._clients[self._next_id] = ip
            return self._next_id

    def _remove_client(self, cid):
        with self._cond:
            self._clients.pop(cid, None)


def _jsonable(x):
    """numpy scalars / arrays and other odd types -> plain JSON values."""
    if hasattr(x, "tolist"):
        return x.tolist()
    if hasattr(x, "item"):
        return x.item()
    return str(x)


class _Handler(BaseHTTPRequestHandler):
    server_version = "AirBeats"
    protocol_version = "HTTP/1.0"

    @property
    def app(self) -> PhoneServer:
        return self.server.app

    def log_message(self, fmt, *args):      # keep AirBeats.log readable
        pass

    def _send(self, code, body: bytes, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._send(200, self.app._snapshot()[1], "application/json")
        elif path == "/api/meta":
            self._json(200, dict(self.app.meta, control=self.app.allow_control))
        elif path == "/api/stream":
            self._stream()
        elif path == "/manifest.json":
            icons = [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]
            if self.app.icon_png:
                icons.insert(0, {"src": "/icon.png", "sizes": "192x192", "type": "image/png"})
            self._json(200, {"name": "AirBeats", "short_name": "AirBeats", "start_url": "/",
                             "display": "standalone", "background_color": "#0f1117",
                             "theme_color": "#0f1117", "icons": icons})
        elif path == "/icon.svg":
            self._send(200, ICON_SVG.encode("utf-8"), "image/svg+xml")
        elif path in ("/icon.png", "/apple-touch-icon.png", "/favicon.ico") and self.app.icon_png:
            self._send(200, self.app.icon_png, "image/png")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/cmd":
            return self._send(404, b"not found", "text/plain")
        if not self.app.allow_control:
            return self._json(403, {"ok": False, "error": "Control from the phone is "
                                    "switched off in the desktop app."})
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= MAX_BODY:
                raise ValueError("bad length")
            msg = json.loads(self.rfile.read(n))
            cmd = msg.get("cmd")
            if cmd not in COMMANDS:
                raise ValueError(f"unknown command {cmd!r}")
            self.app.commands.put_nowait((cmd, msg.get("value")))
        except queue.Full:
            return self._json(503, {"ok": False, "error": "busy, try again"})
        except (ValueError, AttributeError, TypeError) as e:
            return self._json(400, {"ok": False, "error": str(e)})
        self._json(200, {"ok": True})

    def _stream(self):
        app = self.app
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        cid = app._add_client(self.client_address[0])
        version, data = app._snapshot()
        try:
            self.wfile.write(b"retry: 1500\ndata: " + data + b"\n\n")
            self.wfile.flush()
            while True:
                t0 = time.monotonic()
                got = app._wait_newer(version, timeout=10)
                if got is None:
                    break
                if got[0] == version:
                    self.wfile.write(b": ping\n\n")      # keeps Wi-Fi / proxies open
                else:
                    version, data = got
                    self.wfile.write(b"data: " + data + b"\n\n")
                self.wfile.flush()
                rest = app.update_interval - (time.monotonic() - t0)
                if rest > 0:
                    time.sleep(rest)
        except (OSError, ValueError):
            pass                                          # phone closed the page
        finally:
            app._remove_client(cid)
