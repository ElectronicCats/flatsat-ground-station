from unittest.mock import MagicMock, patch

from core.constants import (
    ENDPOINT_RADIO0,
    ENDPOINT_RADIO1,
    ENDPOINT_SHELL,
    DeviceHealth,
)
from core.serial_manager import (
    DeviceIdentity,
    DiscoveredDevice,
    _extract_serial_number,
    _extract_usb_location,
    _group_ports_by_device,
    _map_endpoints,
    discover_devices,
)


def test_extract_serial_number():
    assert _extract_serial_number("USB VID:PID=1209:BABC SER=503342353230000E") == "503342353230000E"


def test_extract_serial_number_none():
    assert _extract_serial_number("") is None
    assert _extract_serial_number("no serial here") is None


def test_device_identity_equality():
    a = DeviceIdentity("ABC123")
    b = DeviceIdentity("ABC123")
    c = DeviceIdentity("DEF456")
    assert a == b
    assert a != c
    assert hash(a) == hash(b)


def test_discovered_device_complete():
    dev = DiscoveredDevice(
        identity=DeviceIdentity("ABC"),
        ports={
            ENDPOINT_RADIO0: "/dev/ttyACM0",
            ENDPOINT_RADIO1: "/dev/ttyACM1",
            ENDPOINT_SHELL: "/dev/ttyACM2",
        },
    )
    assert dev.is_complete
    assert dev.health == DeviceHealth.HEALTHY
    assert dev.radio0_port == "/dev/ttyACM0"
    assert dev.radio1_port == "/dev/ttyACM1"
    assert dev.shell_port == "/dev/ttyACM2"


def test_discovered_device_partial():
    dev = DiscoveredDevice(
        identity=DeviceIdentity("ABC"),
        ports={ENDPOINT_SHELL: "/dev/ttyACM2"},
    )
    assert not dev.is_complete
    assert dev.health == DeviceHealth.PARTIAL
    assert dev.radio0_port is None


def test_map_endpoints_by_description():
    ports = [
        MagicMock(device="/dev/ttyACM0", description="Flat-Sat - Cat-Radio0"),
        MagicMock(device="/dev/ttyACM1", description="Flat-Sat - Cat-Radio1"),
        MagicMock(device="/dev/ttyACM2", description="Flat-Sat - Cat-Shell"),
    ]
    result = _map_endpoints(ports)
    assert result[ENDPOINT_RADIO0] == "/dev/ttyACM0"
    assert result[ENDPOINT_RADIO1] == "/dev/ttyACM1"
    assert result[ENDPOINT_SHELL] == "/dev/ttyACM2"


def test_map_endpoints_positional_fallback():
    ports = [
        MagicMock(device="/dev/ttyACM0", description="Unknown CDC"),
        MagicMock(device="/dev/ttyACM1", description="Unknown CDC"),
        MagicMock(device="/dev/ttyACM2", description="Unknown CDC"),
    ]
    result = _map_endpoints(ports)
    assert result[ENDPOINT_RADIO0] == "/dev/ttyACM0"
    assert result[ENDPOINT_RADIO1] == "/dev/ttyACM1"
    assert result[ENDPOINT_SHELL] == "/dev/ttyACM2"


def test_group_ports_by_device():
    p1 = MagicMock(hwid="SER=AAAA", device="/dev/ttyACM0", location=None)
    p2 = MagicMock(hwid="SER=AAAA", device="/dev/ttyACM1", location=None)
    p3 = MagicMock(hwid="SER=BBBB", device="/dev/ttyACM2", location=None)
    groups = _group_ports_by_device([p1, p2, p3])
    assert len(groups) == 2
    assert len(groups["AAAA"]) == 2
    assert len(groups["BBBB"]) == 1


@patch("core.serial_manager.serial.tools.list_ports.comports")
def test_discover_devices_empty(mock_comports):
    mock_comports.return_value = []
    assert discover_devices() == []


@patch("core.serial_manager.serial.tools.list_ports.comports")
def test_discover_devices_finds_flatsat(mock_comports):
    ports = []
    for i, desc in enumerate(["Cat-Radio0", "Cat-Radio1", "Cat-Shell"]):
        p = MagicMock()
        p.vid = 0x1209
        p.pid = 0xBABC
        p.device = f"/dev/ttyACM{i}"
        p.description = f"Flat-Sat - {desc}"
        p.hwid = "SER=TESTSERIAL"
        p.location = None
        ports.append(p)
    mock_comports.return_value = ports

    devices = discover_devices()
    assert len(devices) == 1
    assert devices[0].is_complete
    assert devices[0].identity.serial_number == "TESTSERIAL"


def test_group_ports_by_device_using_serial_number():
    p1 = MagicMock(serial_number="ABC123", hwid="SER=UNKNOWN", device="/dev/ttyACM0", location=None)
    p2 = MagicMock(serial_number="ABC123", hwid="SER=UNKNOWN", device="/dev/ttyACM1", location=None)
    p3 = MagicMock(serial_number="XYZ789", hwid="SER=UNKNOWN", device="/dev/ttyACM2", location=None)
    groups = _group_ports_by_device([p1, p2, p3])
    assert len(groups) == 2
    assert len(groups["ABC123"]) == 2
    assert len(groups["XYZ789"]) == 1


def test_extract_usb_location_cross_platform():
    # macOS: location has no ':' interface suffix
    p_mac = MagicMock(location="1-1", hwid="USB VID:PID=1209:BABC SER=5033423532300008 LOCATION=1-1")
    assert _extract_usb_location(p_mac) == "1-1"

    p_mac_hub = MagicMock(location="20-1.2", hwid="")
    assert _extract_usb_location(p_mac_hub) == "20-1.2"

    # Linux: bus-port:config.interface
    p_linux = MagicMock(location="1-1:1.0", hwid="USB VID:PID=1209:BABC SER=5033423532300008 LOCATION=1-1:1.0")
    assert _extract_usb_location(p_linux) == "1-1"

    # Windows: location may be None while HWID embeds LOCATION=
    p_win_hwid = MagicMock(location=None, hwid="USB VID:PID=1209:BABC SER=5033423532300008 LOCATION=1-2:x.4")
    assert _extract_usb_location(p_win_hwid) == "1-2"

    # macOS HWID fallback without ':'
    p_mac_hwid = MagicMock(location=None, hwid="USB VID:PID=1209:BABC LOCATION=2-1")
    assert _extract_usb_location(p_mac_hwid) == "2-1"

    # No location info at all
    p_none = MagicMock(location=None, hwid="USB VID:PID=1209:BABC SER=AAAA")
    assert _extract_usb_location(p_none) is None


def test_group_ports_fallback_macos_location_without_colon():
    ports = [
        MagicMock(
            serial_number=None,
            hwid="USB VID:PID=1209:BABC LOCATION=1-1",
            device=f"/dev/cu.usbmodem110{i}",
            location="1-1",
        )
        for i in (1, 3, 5)
    ]
    groups = _group_ports_by_device(ports)
    assert len(groups) == 1
    assert "1-1" in groups
    assert len(groups["1-1"]) == 3


def _make_usb_port(device, serial, location, description="Flat-Sat", interface=None):
    p = MagicMock()
    p.vid = 0x1209
    p.pid = 0xBABC
    p.device = device
    p.serial_number = serial
    p.location = location
    p.description = description
    p.interface = interface
    p.product = "Flat-Sat"
    loc_part = f" LOCATION={location}" if location else ""
    ser_part = f" SER={serial}" if serial else ""
    p.hwid = f"USB VID:PID=1209:BABC{ser_part}{loc_part}"
    return p


@patch("core.serial_manager.serial.tools.list_ports.comports")
def test_discover_devices_disambiguates_duplicate_serials_macos(mock_comports):
    # Issue #9 reproduction: two boards share ...0008 at locations 1-1 and 2-1,
    # third board has unique ...0018 at location 3-1.
    dup_serial = "5033423532300008"
    uniq_serial = "5033423532300018"

    ports = [
        _make_usb_port("/dev/cu.usbmodem1101", dup_serial, "1-1", "Flat-Sat - Cat-Radio0"),
        _make_usb_port("/dev/cu.usbmodem1103", dup_serial, "1-1", "Flat-Sat - Cat-Radio1"),
        _make_usb_port("/dev/cu.usbmodem1105", dup_serial, "1-1", "Flat-Sat - Cat-Shell"),
        _make_usb_port("/dev/cu.usbmodem2101", dup_serial, "2-1", "Flat-Sat - Cat-Radio0"),
        _make_usb_port("/dev/cu.usbmodem2103", dup_serial, "2-1", "Flat-Sat - Cat-Radio1"),
        _make_usb_port("/dev/cu.usbmodem2105", dup_serial, "2-1", "Flat-Sat - Cat-Shell"),
        _make_usb_port("/dev/cu.usbmodem3101", uniq_serial, "3-1", "Flat-Sat - Cat-Radio0"),
        _make_usb_port("/dev/cu.usbmodem3103", uniq_serial, "3-1", "Flat-Sat - Cat-Radio1"),
        _make_usb_port("/dev/cu.usbmodem3105", uniq_serial, "3-1", "Flat-Sat - Cat-Shell"),
    ]
    mock_comports.return_value = ports

    devices = discover_devices()
    assert len(devices) == 3

    by_id = {d.identity.serial_number: d for d in devices}
    assert f"{dup_serial}@1-1" in by_id
    assert f"{dup_serial}@2-1" in by_id
    assert uniq_serial in by_id

    d1 = by_id[f"{dup_serial}@1-1"]
    d2 = by_id[f"{dup_serial}@2-1"]
    d3 = by_id[uniq_serial]

    assert d1.is_complete and d2.is_complete and d3.is_complete
    assert d1.radio0_port == "/dev/cu.usbmodem1101"
    assert d1.shell_port == "/dev/cu.usbmodem1105"
    assert d2.radio0_port == "/dev/cu.usbmodem2101"
    assert d2.shell_port == "/dev/cu.usbmodem2105"
    assert d3.radio0_port == "/dev/cu.usbmodem3101"
    assert d3.shell_port == "/dev/cu.usbmodem3105"
    assert d1.identity.usb_location == "1-1"
    assert d2.identity.usb_location == "2-1"
    assert d3.identity.usb_location == "3-1"
    assert d1.identity != d2.identity


@patch("core.serial_manager.serial.tools.list_ports.comports")
def test_discover_devices_disambiguates_duplicate_serials_linux(mock_comports):
    dup_serial = "5033423532300008"
    ports = [
        _make_usb_port("/dev/ttyACM0", dup_serial, "1-1:1.0", "Flat-Sat - Cat-Radio0"),
        _make_usb_port("/dev/ttyACM1", dup_serial, "1-1:1.2", "Flat-Sat - Cat-Radio1"),
        _make_usb_port("/dev/ttyACM2", dup_serial, "1-1:1.4", "Flat-Sat - Cat-Shell"),
        _make_usb_port("/dev/ttyACM3", dup_serial, "2-1:1.0", "Flat-Sat - Cat-Radio0"),
        _make_usb_port("/dev/ttyACM4", dup_serial, "2-1:1.2", "Flat-Sat - Cat-Radio1"),
        _make_usb_port("/dev/ttyACM5", dup_serial, "2-1:1.4", "Flat-Sat - Cat-Shell"),
    ]
    mock_comports.return_value = ports

    devices = discover_devices()
    assert len(devices) == 2
    assert [d.identity.serial_number for d in devices] == [f"{dup_serial}@1-1", f"{dup_serial}@2-1"]
    assert devices[0].shell_port == "/dev/ttyACM2"
    assert devices[1].shell_port == "/dev/ttyACM5"


@patch("core.serial_manager.serial.tools.list_ports.comports")
def test_discover_devices_keeps_single_board_intact_when_one_windows_interface_lacks_location(mock_comports):
    # On Windows, one CDC interface may occasionally omit port.location.
    # A single board must NOT be split into two devices.
    ports = [
        _make_usb_port("COM3", "5033423532300008", "1-2:x.0", "USB Serial Device (COM3)"),
        _make_usb_port("COM4", "5033423532300008", "1-2:x.2", "USB Serial Device (COM4)"),
        _make_usb_port("COM5", "5033423532300008", None, "USB Serial Device (COM5)"),
    ]
    mock_comports.return_value = ports

    devices = discover_devices()
    assert len(devices) == 1
    assert devices[0].identity.serial_number == "5033423532300008"
    assert devices[0].is_complete
    assert devices[0].radio0_port == "COM3"
    assert devices[0].radio1_port == "COM4"
    assert devices[0].shell_port == "COM5"


