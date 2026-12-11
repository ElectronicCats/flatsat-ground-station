import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from webapp.config import TestConfig
from webapp.db import init_db
from webapp.seed import seed_db


@pytest.fixture
def app():
    from webapp.app import create_app

    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    app = create_app(TestConfig, db_path=db_path)
    with app.app_context():
        init_db()
        seed_db()
        yield app
    os.close(db_fd)
    os.unlink(db_path)


@pytest.fixture
def auth_client(app):
    client = app.test_client()
    client.post("/login", data={"username": "operator", "password": "operator123"})
    return client


def test_hardware_status_idle(auth_client):
    resp = auth_client.get("/api/hardware/status")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "idle"


@patch("webapp.app.discover_devices")
def test_hardware_scan(mock_discover, auth_client):
    mock_dev = MagicMock()
    mock_dev.identity.serial_number = "TESTSERIAL"
    mock_dev.is_complete = True
    mock_dev.radio0_port = "/dev/ttyACM0"
    mock_dev.radio1_port = "/dev/ttyACM1"
    mock_dev.shell_port = "/dev/ttyACM2"
    mock_dev.health.name = "HEALTHY"
    mock_discover.return_value = [mock_dev]

    resp = auth_client.post("/api/hardware/scan")
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["devices"]) == 1
    assert data["devices"][0]["serial_number"] == "TESTSERIAL"


def test_hardware_connect_no_device(auth_client):
    resp = auth_client.post(
        "/api/hardware/connect",
        json={"serial_number": "NONEXISTENT"},
        content_type="application/json",
    )
    assert resp.status_code == 404


def test_hardware_disconnect_goes_idle(auth_client):
    resp = auth_client.post("/api/hardware/disconnect")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "idle"


def test_simulate_mode(auth_client):
    resp = auth_client.post("/api/hardware/simulate")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "simulated"
    assert data["mock_running"] is True

    # Stop goes back to idle
    resp = auth_client.post("/api/hardware/stop")
    assert resp.get_json()["mode"] == "idle"


@patch("webapp.app.discover_devices")
@patch("webapp.app.FlatSatDevice")
def test_hardware_connect_success(mock_device_cls, mock_discover, auth_client):
    mock_discovered = MagicMock()
    mock_discovered.identity.serial_number = "ABC123"
    mock_discovered.is_complete = True
    mock_discovered.radio0_port = "/dev/ttyACM0"
    mock_discovered.radio1_port = "/dev/ttyACM1"
    mock_discovered.shell_port = "/dev/ttyACM2"
    mock_discovered.health.name = "HEALTHY"
    mock_discover.return_value = [mock_discovered]

    mock_dev = MagicMock()
    mock_dev.connect.return_value = {"radio0": True, "radio1": True, "shell": True}
    mock_dev.is_connected = True
    mock_dev.serial_number = "ABC123"
    mock_dev.send_shell_command_full.return_value = "difficulty: 0"
    mock_device_cls.return_value = mock_dev

    # First scan
    auth_client.post("/api/hardware/scan")

    # Then connect
    resp = auth_client.post(
        "/api/hardware/connect",
        json={"serial_number": "ABC123"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "hardware"

    # Status should now be hardware
    resp = auth_client.get("/api/hardware/status")
    assert resp.get_json()["mode"] == "hardware"


@patch("modules.core.serial_manager.serial.tools.list_ports.comports")
@patch("webapp.app.FlatSatDevice")
def test_hardware_scan_and_connect_duplicate_serials_macos(mock_device_cls, mock_comports, auth_client):
    dup_serial = "5033423532300008"
    ports = []
    for loc, base in (("1-1", 110), ("2-1", 210)):
        for offset, role in ((1, "Cat-Radio0"), (3, "Cat-Radio1"), (5, "Cat-Shell")):
            p = MagicMock()
            p.vid = 0x1209
            p.pid = 0xBABC
            p.device = f"/dev/cu.usbmodem{base}{offset}"
            p.serial_number = dup_serial
            p.location = loc
            p.description = f"Flat-Sat - {role}"
            p.interface = None
            p.product = "Flat-Sat"
            p.hwid = f"USB VID:PID=1209:BABC SER={dup_serial} LOCATION={loc}"
            ports.append(p)
    mock_comports.return_value = ports

    scan_resp = auth_client.post("/api/hardware/scan")
    assert scan_resp.status_code == 200
    devices = scan_resp.get_json()["devices"]
    assert len(devices) == 2
    assert [d["serial_number"] for d in devices] == [f"{dup_serial}@1-1", f"{dup_serial}@2-1"]

    mock_dev = MagicMock()
    mock_dev.connect.return_value = {"radio0": True, "radio1": True, "shell": True}
    mock_dev.is_connected = True
    mock_dev.serial_number = f"{dup_serial}@2-1"
    mock_dev.send_shell_command_full.return_value = "difficulty: 0"
    mock_device_cls.return_value = mock_dev

    conn_resp = auth_client.post(
        "/api/hardware/connect",
        json={"serial_number": f"{dup_serial}@2-1"},
        content_type="application/json",
    )
    assert conn_resp.status_code == 200
    selected_discovered = mock_device_cls.call_args[0][0]
    assert selected_discovered.shell_port == "/dev/cu.usbmodem2105"

