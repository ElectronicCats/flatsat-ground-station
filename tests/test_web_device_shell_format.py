"""WebDevice must answer shell queries in the firmware's format.

The CLI parses WebDevice answers with modules/core/shell_parser.py, exactly as
if they came from the serial console. These tests pin that contract with the
literal firmware responses captured from a real board (fw dev-3aa4142-dirty,
2026-12-15) and with the WebDevice answers for the same board state.
"""

import pytest

from modules.core.shell_parser import (
    parse_difficulty,
    parse_flight,
    parse_fw_version,
    parse_mode,
    parse_sc_id,
)
from modules.core.web_device import WebDevice

# Literal answers from the firmware's Shell port (echo + "\r" removed).
FIRMWARE = {
    "difficulty": "difficulty: 2 (medium)\r\n",
    "mode": "role: satellite\r\n",
    "sc_id": "spacecraft_id: 0x02\r\n",
    "flight": "\r\n".join(
        [
            "flight: nominal",
            "battery: 4200 mV",
            "tm_rate: 5 sec",
            "uptime: 784 sec",
            "tc_count: 0",
            "error_count: 0",
            "",
        ]
    ),
    "fw_version": "\r\n".join(
        [
            "FW: dev-3aa4142-dirty",
            "Git: 3aa4142 (dirty)",
            "Built: 2026-10-06T17:46:47Z",
            "Compiler: GNU 12.2.0",
            "",
        ]
    ),
}

# /api/satellite/info as the webapp builds it for that same board.
INFO = {
    "fw_version": "dev-3aa4142-dirty",
    "git_sha": "3aa4142",
    "git_dirty": True,
    "build_date": "2026-10-06T17:46:47Z",
    "mode": "satellite",
    "flight": "nominal",
    "battery_mv": 4200,
    "tm_rate": 5,
    "difficulty": 2,
    "sc_id": 2,
    "local": {
        "fw_version": "dev-3aa4142-dirty",
        "git_sha": "3aa4142",
        "git_dirty": True,
        "build_date": "2026-10-06T17:46:47Z",
        "mode": "satellite",
        "flight": "nominal",
        "battery_mv": 4200,
        "tm_rate": 5,
        "uptime": 784,
        "tc_count": 0,
        "error_count": 0,
        "difficulty": 2,
        "sc_id": 2,
    },
    "satellite": {"available": True, "battery_mv": 4200, "uptime": 784},
}

PARSERS = {
    "difficulty": parse_difficulty,
    "mode": parse_mode,
    "sc_id": parse_sc_id,
    "flight": parse_flight,
    "fw_version": parse_fw_version,
}


def _web_device(info):
    dev = WebDevice("http://127.0.0.1:1")
    dev._request = lambda method, path, payload=None, timeout=10.0: info
    return dev


@pytest.mark.parametrize("verb", sorted(PARSERS))
def test_web_answer_parses_like_the_firmware_answer(verb):
    """Same board state, same parsed value, whichever transport answered."""
    parser = PARSERS[verb]
    web = _web_device(INFO).send_shell_command_full(verb)
    assert parser(web) == parser(FIRMWARE[verb])


def test_difficulty_is_not_lost_over_the_webapp():
    """Regression: 'flatsat -w sniff' printed 'SDLS level 0' on a level-2 board."""
    assert parse_difficulty(_web_device(INFO).send_shell_command_full("difficulty")) == 2


@pytest.mark.parametrize("level", [0, 1, 2, 3])
def test_every_difficulty_level_round_trips(level):
    info = {**INFO, "difficulty": level}
    assert parse_difficulty(_web_device(info).send_shell_command_full("difficulty")) == level


@pytest.mark.parametrize("mode", ["satellite", "ground_station", "raw"])
def test_every_mode_round_trips(mode):
    info = {**INFO, "mode": mode}
    assert parse_mode(_web_device(info).send_shell_command_full("mode")) == mode


@pytest.mark.parametrize("sc_id", [0x02, 0x0A, 0xFF])
def test_every_sc_id_round_trips(sc_id):
    info = {**INFO, "sc_id": sc_id}
    assert parse_sc_id(_web_device(info).send_shell_command_full("sc_id")) == sc_id


@pytest.mark.parametrize("verb", ["difficulty", "mode", "sc_id", "flight"])
def test_unknown_values_answer_like_a_silent_board(verb):
    """Missing data must not be invented: None, like a board that did not answer."""
    info = {"local": {}, "satellite": {}}
    assert _web_device(info).send_shell_command_full(verb) is None
