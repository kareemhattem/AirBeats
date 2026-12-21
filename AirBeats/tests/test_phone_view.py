# Phone view tests — run with: python tests/test_phone_view.py  (or pytest)
# No glove needed: the server is started on a free local port and the real
# Qt window is built off-screen.
import json
import os
import queue
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from gui.phone_server import PhoneServer, lan_ips


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
        return r.status, r.headers.get("Content-Type"), r.read()


def _post(port, body):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/cmd", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _server(**kw):
    srv = PhoneServer(_free_port(), update_hz=50, **kw)
    srv.meta = {"instruments": ["piano"], "scales": ["major"]}
    assert srv.start()
    return srv


def test_page_meta_state_and_icons():
    srv = _server()
    try:
        code, ctype, body = _get(srv.port, "/")
        assert code == 200 and ctype.startswith("text/html")
        assert b"/api/stream" in body and b"viewport-fit=cover" in body
        srv.publish({"status": "live", "roll": 12.5})
        assert json.loads(_get(srv.port, "/api/state")[2]) == {"status": "live", "roll": 12.5}
        meta = json.loads(_get(srv.port, "/api/meta")[2])
        assert meta["instruments"] == ["piano"] and meta["control"] is True
        assert json.loads(_get(srv.port, "/manifest.json")[2])["display"] == "standalone"
        assert _get(srv.port, "/icon.svg")[2].startswith(b"<svg")
        try:
            _get(srv.port, "/nope")
            assert False, "404 expected"
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.stop()


def test_commands_are_queued_and_validated():
    srv = _server()
    try:
        assert _post(srv.port, {"cmd": "volume", "value": 40}) == (200, {"ok": True})
        assert srv.commands.get_nowait() == ("volume", 40)
        assert _post(srv.port, {"cmd": "format_disk"})[0] == 400
        assert _post(srv.port, b"not json")[0] == 400
        assert srv.commands.empty()
        srv.allow_control = False
        assert _post(srv.port, {"cmd": "tone"})[0] == 403
        assert srv.commands.empty()
    finally:
        srv.stop()


def test_stream_pushes_updates_and_counts_phones():
    srv = _server()
    got = []
    try:
        srv.publish({"n": 0})
        sock = socket.create_connection(("127.0.0.1", srv.port), timeout=3)
        sock.sendall(b"GET /api/stream HTTP/1.1\r\nHost: x\r\n\r\n")

        def reader():
            buf = b""
            while len(got) < 3:
                chunk = sock.recv(4096)
                if not chunk:
                    return
                buf += chunk
                while b"\n\n" in buf:
                    ev, buf = buf.split(b"\n\n", 1)
                    for line in ev.split(b"\n"):
                        if line.startswith(b"data: "):
                            got.append(json.loads(line[6:]))
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        for _ in range(50):
            if srv.clients:
                break
            time.sleep(0.02)
        assert srv.clients == ["127.0.0.1"]
        for n in (1, 2):
            time.sleep(0.05)
            srv.publish({"n": n})
        t.join(3)
        assert [g["n"] for g in got] == [0, 1, 2]
        sock.close()
    finally:
        srv.stop()
    assert srv.clients == []


def test_stop_frees_the_port_and_busy_port_moves_on():
    blocker = socket.socket()
    blocker.bind(("0.0.0.0", 0))
    blocker.listen()
    busy = blocker.getsockname()[1]
    try:
        srv = PhoneServer(busy)
        assert srv.start() and srv.port != busy
        srv.stop()
        assert not srv.running
    finally:
        blocker.close()
    assert lan_ips()


def test_main_window_feeds_and_obeys_the_phone():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import config
    config.WEB_PORT = _free_port()
    from PyQt6.QtWidgets import QApplication
    from gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    try:
        assert win.phone.running
        assert win.phone.icon_png.startswith(b"\x89PNG")
        win._slow_tick()
        assert win._phone_urls and win.phone_url.text().startswith("<a href")
        state = json.loads(_get(win.phone.port, "/api/state")[2])
        assert state["status"] == "disconnected" and len(state["fingers"]) == 4
        assert any(h["name"] == "Phone view" for h in state["health"])

        # a fake packet, as the acquisition thread would queue it
        win.last = {"flex_pct": [0.1, 0.9, 0.0, 0.5], "roll": 30.0, "pitch": -10.0,
                    "pressure_pct": 0.4, "accel_magnitude": 1.0,
                    "musical_state": {"held_notes": [64], "pitch_bend": 100}}
        win.engine.status = "replay"
        s = win._phone_state({"rate_hz": 50.0, "loss_pct": 0.0, "corrupt_pct": 0.0})
        json.dumps(s, allow_nan=False)
        assert s["fingers"][1]["pct"] == 0.9 and s["held"] == [64] and s["roll"] == 30.0
        assert s["link"]["rate"] == 50.0
        win.engine.status = "disconnected"

        # commands from the phone move the same widgets as a click
        names = [win.inst_box.itemText(i) for i in range(win.inst_box.count())]
        other = next(n for n in names if n != win.inst_box.currentText())
        for body in ({"cmd": "volume", "value": 23}, {"cmd": "instrument", "value": other},
                     {"cmd": "tilt", "value": True}, {"cmd": "instrument", "value": "nope"},
                     {"cmd": "volume", "value": "x"}):
            assert _post(win.phone.port, body)[0] == 200
        win._tick()
        assert win.volume.value() == 23
        assert win.inst_box.currentText() == other == win.engine.synth.instrument_name
        assert win.tilt.isChecked()

        win.phone_ctl.setChecked(False)
        assert _post(win.phone.port, {"cmd": "volume", "value": 80})[0] == 403
        win.phone_on.setChecked(False)
        assert not win.phone.running and "off" in win.phone_url.text()
        win.phone_on.setChecked(True)
        assert win.phone.running
    finally:
        win.close()
    assert not win.phone.running


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
