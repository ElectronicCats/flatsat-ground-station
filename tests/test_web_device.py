"""Tests for the web transport: the CLI driving a running webapp."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from modules.core.web_device import WebDevice, WebDeviceError

# ── A tiny fake of the ground station webapp ────────────────────────────────


class _Handler(BaseHTTPRequestHandler):
    """Answers the subset of the webapp API the CLI uses."""

    routes = {}
    hits = {}

    def log_message(self, *args):  # silence the test output
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - required by BaseHTTPRequestHandler
        path = self.path.split("?")[0]
        self.hits[path] = self.hits.get(path, 0) + 1
        handler = self.routes.get(path)
        if handler is None:
            self._send(404, {"error": "not found"})
            return
        code, payload = handler
        self._send(code, payload)

    def do_POST(self):  # noqa: N802 - required by BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            payload = {}
        handler = self.routes.get(self.path)
        if handler is None:
            self._send(404, {"error": "not found"})
            return
        code, response = handler
        self._send(code, {"echo": payload, "response": response})


@pytest.fixture
def webapp():
    """Run a fake webapp and yield its base URL."""
    _Handler.hits = {}
    _Handler.routes = {
        "/api/hardware/status": (200, {"mode": "hardware", "serial_number": "ABC123", "active_radio": 2}),
        "/api/satellite/info": (
            200,
            {
                "fw_version": "1.2.3",
                "git_sha": "deadbee",
                "mode": "ground_station",
                "flight": "NOMINAL",
                "difficulty": 2,
                "sc_id": 2,
                "local": {"fw_version": "1.2.3", "git_sha": "deadbee"},
                "satellite": {"available": True, "battery_mv": 4100, "uptime": 99},
            },
        ),
        "/api/satellite/sensors": (
            200,
            {"available": True, "temperature": 22.5, "pressure": 1013.0, "humidity": 40.0},
        ),
        "/api/telemetry": (
            200,
            [
                {
                    "id": 7,
                    "apid": 31,
                    "raw_hex": "081FC00000140000009B4B",
                    "rssi": -27,
                    "snr": 12,
                    "timestamp": "2026-01-01T00:00:00",
                }
            ],
        ),
        "/api/satellite/lora_config": (200, {"frequency": 915000000, "sf": 7, "bw": 125000, "power": 14}),
    }
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


# ── Tests ───────────────────────────────────────────────────────────────────


def test_connect_reports_hardware(webapp):
    dev = WebDevice(webapp)
    result = dev.connect()
    assert result["shell"] is True
    assert dev.is_connected is True


def test_connect_fails_without_webapp():
    dev = WebDevice("http://127.0.0.1:1")
    with pytest.raises(WebDeviceError):
        dev.connect()


def test_status_command_uses_the_webapp(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    out = dev.send_shell_command_full("status")
    assert "ground_station" in out
    assert "NOMINAL" in out
    assert "1.2.3" in out


def test_fw_version_command(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    assert "1.2.3" in dev.send_shell_command_full("fw_version")


def test_sensors_command(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    out = dev.send_shell_command_full("sensors")
    assert "Temperature" in out
    assert "22.5" in out


def _row(row_id, raw_hex="081FC00000140000009B4B", rssi=-27, snr=12):
    return {"id": row_id, "apid": 31, "raw_hex": raw_hex, "rssi": rssi, "snr": snr, "timestamp": "2026-01-01T00:00:00"}


def _set_telemetry(rows):
    """Rows as the webapp returns them: newest first (ORDER BY id DESC)."""
    _Handler.routes["/api/telemetry"] = (200, sorted(rows, key=lambda r: r["id"], reverse=True))


def test_read_line_reformats_the_frame(webapp):
    """The CLI expects the 'RX: <hex> | RSSI: x | SNR: y' radio format."""
    dev = WebDevice(webapp)
    dev.connect()
    _set_telemetry([_row(7), _row(8, raw_hex="0801C0000012", rssi=-30, snr=9)])
    line = dev.read_line_from_radio(0, timeout=1.0)
    assert line.startswith("RX: 0801C0000012")
    assert "RSSI: -30" in line
    assert "SNR: 9" in line


def test_read_line_does_not_repeat_the_same_frame(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    _set_telemetry([_row(7), _row(8)])
    assert dev.read_line_from_radio(0, timeout=0.3) is not None
    # The same row must not be reported twice in a row
    assert dev.read_line_from_radio(0, timeout=0.3) is None


def test_read_line_skips_rows_stored_before_connect(webapp):
    """Issue #11 (a): frames already in the DB are history, not live traffic."""
    dev = WebDevice(webapp)
    dev.connect()  # the fixture already holds row 7
    assert dev.read_line_from_radio(0, timeout=0.3) is None


def test_read_line_reports_every_frame_of_a_burst_in_order(webapp):
    """Issue #11 (b): several rows between two polls must all come out, oldest first."""
    dev = WebDevice(webapp)
    dev.connect()
    _set_telemetry([_row(7), _row(8, raw_hex="AA"), _row(9, raw_hex="BB"), _row(10, raw_hex="CC")])
    lines = [dev.read_line_from_radio(0, timeout=0.3) for _ in range(4)]
    assert [line.split()[1] if line else None for line in lines] == ["AA", "BB", "CC", None]


def test_read_line_waits_for_the_timeout_without_hammering_the_webapp(webapp):
    """Issue #11 (c): with nothing new, wait out `timeout` at a modest poll rate."""
    import time

    dev = WebDevice(webapp)
    dev.connect()
    before = _Handler.hits.get("/api/telemetry", 0)
    start = time.monotonic()
    assert dev.read_line_from_radio(0, timeout=1.0) is None
    elapsed = time.monotonic() - start
    polls = _Handler.hits["/api/telemetry"] - before
    assert 0.9 <= elapsed < 2.0
    assert polls <= 6


def test_read_line_returns_a_new_frame_without_waiting_the_full_timeout(webapp):
    import time

    dev = WebDevice(webapp)
    dev.connect()
    _set_telemetry([_row(7), _row(8)])
    start = time.monotonic()
    assert dev.read_line_from_radio(0, timeout=5.0) is not None
    assert time.monotonic() - start < 1.0


def test_read_line_starts_from_scratch_on_an_empty_table(webapp):
    _Handler.routes["/api/telemetry"] = (200, [])
    dev = WebDevice(webapp)
    dev.connect()
    _set_telemetry([_row(1)])
    assert dev.read_line_from_radio(0, timeout=0.3) is not None


def test_unsupported_command_returns_none(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    assert dev.send_shell_command_full("reboot") is None


def test_disconnect_is_harmless(webapp):
    dev = WebDevice(webapp)
    dev.connect()
    dev.disconnect()
    assert dev.is_connected is False


def test_cli_accepts_the_web_option():
    """The -w/--web flag is wired into the CLI root group."""
    from click.testing import CliRunner

    from modules.core.cli import cli

    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "--web" in result.output


def test_resolve_web_prefers_the_explicit_url():
    """-w is a flag: it must never swallow the sub-command name."""
    from modules.core.session import resolve_web

    assert resolve_web(True, None) == "http://127.0.0.1:5000"
    assert resolve_web(True, "http://10.0.0.5:5000") == "http://10.0.0.5:5000"
    assert resolve_web(None, None) is None
    assert resolve_web(False, None) is None


def test_web_flag_before_the_subcommand():
    """'flatsat -w status' must not eat 'status' as the value of -w."""
    from click.testing import CliRunner

    from modules.core.cli import cli

    result = CliRunner().invoke(cli, ["-w", "--help"])
    assert result.exit_code == 0
    assert "Missing command" not in result.output
