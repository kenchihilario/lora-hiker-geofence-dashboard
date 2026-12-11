#!/usr/bin/env python3
"""Focused contract and local-stub tests for the stdlib serial bridge."""

from __future__ import annotations

import json
import io
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import contextlib
import types
from datetime import datetime, timezone
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tools.serial_bridge as bridge_module  # noqa: E402
from tools.serial_bridge import (  # noqa: E402
    build_ingest_payload,
    format_downlink_line,
    parse_uplink_line,
    _process_line,
    _serial_lines,
    validate_base_url,
)

PASS = 0
FAIL = 0


def check(condition: bool, description: str) -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"PASS {description}")
    else:
        FAIL += 1
        print(f"FAIL {description}", file=sys.stderr)


def rejects(callable_, description: str) -> None:
    try:
        callable_()
    except (ValueError, TypeError):
        check(True, description)
    else:
        check(False, description)


def test_parser_and_contract() -> None:
    direct = parse_uplink_line("U,H1,12,14.8,121.0,7.5,7,84,00001,DIRECT\n")
    check(direct is not None and direct["sequence_number"] == 12, "parses required direct line")
    check(direct is not None and direct["flags"] == {
        "link_lost": False, "low_battery": False, "emergency": False,
        "turn_back_received": False, "test_mode": True,
    }, "maps the five flag bits in the required order")

    optional = parse_uplink_line("U,H1,13,14.8,121.0,7.5,7,84,00001,DIRECT,-90,8.5,,,\n")
    check(optional is not None and optional.get("rssi_dbm") == -90 and optional.get("snr_db") == 8.5,
          "parses optional direct RSSI and SNR while omitting blanks")
    relay = parse_uplink_line("U,H2,14,14.8,121.0,7.5,7,84,00001,CHECKPOINT_RELAY,-90,8.5,CP1,-80,125\n")
    check(relay is not None and relay.get("checkpoint_id") == "CP1"
          and relay.get("checkpoint_rssi_dbm") == -80 and relay.get("relay_hop_delay_ms") == 125,
          "parses relay reception metadata")
    check(parse_uplink_line("  # comment\n") is None and parse_uplink_line(" \r\n") is None,
          "ignores comments and blank lines")

    firmware_samples = [
        "U,N1,1,14.599730,121.003662,7.4,10,52,00001,DIRECT,-52,13.5",
        "U,N1,2,14.599697,121.003680,6.8,10,52,00101,DIRECT,-53,13.3",
        "U,N1,65535,14.599700,121.003717,111.9,0,52,00001,DIRECT,-54,10.3",
        "U,N1,0,14.599702,121.003648,6.9,11,52,00001,DIRECT,-51,13.8",
    ]
    relay_sample = "U,H2,14,14.8,121.0,7.5,7,84,00001,CHECKPOINT_RELAY,-90,8.5,CP1,-80,125"
    parsed_samples = [parse_uplink_line(line) for line in firmware_samples]
    parsed_relay = parse_uplink_line(relay_sample)
    check([item["sequence_number"] for item in parsed_samples if item] == [1, 2, 65535, 0]
          and parsed_samples[1]["flags"]["emergency"] is True
          and parsed_samples[2]["gps_accuracy_m"] == 111.9
          and parsed_samples[2]["satellite_count"] == 0
          and parsed_samples[2]["rssi_dbm"] == -54
          and parsed_samples[2]["snr_db"] == 10.3,
          "parses the documented USB direct-line examples including sequence wrap, SOS flag, weak fix, RSSI and SNR")
    check(parsed_relay is not None and parsed_relay["path_type"] == "CHECKPOINT_RELAY",
          "parses the documented USB relay-line shape")
    fixed_now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
    direct_envelopes = [build_ingest_payload(item, "BASE", fixed_now) for item in parsed_samples if item]
    relay_envelope = build_ingest_payload(parsed_relay, "BASE", fixed_now) if parsed_relay else None
    check([item["uplink"]["sequence_number"] for item in direct_envelopes] == [1, 2, 65535, 0]
          and all(item["reception"]["path_type"] == "DIRECT" for item in direct_envelopes)
          and all(item["reception"]["received_at"] == "2026-12-09 12:00:00" for item in direct_envelopes),
          "direct sequence and wrap examples become the expected API envelopes")
    check(relay_envelope is not None
          and relay_envelope["uplink"]["node_id"] == "H2"
          and relay_envelope["uplink"]["sequence_number"] == 14
          and relay_envelope["reception"] == {
              "base_id": "BASE", "path_type": "CHECKPOINT_RELAY",
              "received_at": "2026-12-09 12:00:00", "rssi_dbm": -90,
              "snr_db": 8.5, "checkpoint_id": "CP1",
              "checkpoint_rssi_dbm": -80, "relay_hop_delay_ms": 125,
          }, "relay USB line becomes the expected API uplink/reception envelope")

    rejects(lambda: parse_uplink_line("U,H1,1,14,121,7,7,84,00001\n"), "rejects incorrect field count")
    rejects(lambda: parse_uplink_line("U,H1,1,14,121,7,7,84,00x01,DIRECT\n"), "rejects malformed flags")
    rejects(lambda: parse_uplink_line("U,H1,1,14,121,7,7,84,00001,RELAY\n"), "rejects unknown path")
    rejects(lambda: parse_uplink_line("U,H1,nope,14,121,7,7,84,00001,DIRECT\n"), "rejects nonnumeric sequence")
    rejects(lambda: parse_uplink_line("U,H1,1,14,121,7,7,84,00001,CHECKPOINT_RELAY\n"),
            "rejects relay without checkpoint metadata")
    rejects(lambda: parse_uplink_line("U,H1,1,14,121,7,7,84,00001,DIRECT,,,,,,\n"),
            "rejects too many fields")
    rejects(lambda: parse_uplink_line("U,,1,14,121,7,7,84,00001,DIRECT\n"), "rejects empty node id")
    for index, label in ((3, "latitude"), (4, "longitude"), (5, "accuracy"),
                         (6, "satellites"), (7, "battery")):
        fields = ["U", "H1", "1", "14", "121", "7", "7", "84", "00001", "DIRECT"]
        fields[index] = "not-a-number"
        rejects(lambda fields=fields: parse_uplink_line(",".join(fields)), f"rejects nonnumeric {label}")
    for index, value, label in ((3, "90.1", "latitude"), (4, "180.1", "longitude")):
        fields = ["U", "H1", "1", "14", "121", "7", "7", "84", "00001", "DIRECT"]
        fields[index] = value
        rejects(lambda fields=fields: parse_uplink_line(",".join(fields)), f"rejects out-of-range {label}")

    assert direct is not None
    payload = build_ingest_payload(direct, "BASE7")
    check(set(payload) == {"uplink", "reception"}, "ingest body contains only uplink and reception")
    check(set(payload["uplink"]) == {
        "node_id", "sequence_number", "latitude", "longitude", "gps_accuracy_m",
        "satellite_count", "battery_level", "flags",
    }, "uplink body uses exact API field names")
    check(set(payload["reception"]) == {"base_id", "path_type", "received_at"}
          and payload["reception"]["base_id"] == "BASE7",
          "reception body contains required API keys and UTC timestamp")
    check(format_downlink_line({"hiker_node_id": "H1", "sequence_number": 12,
                                "command_type": "ACK"}) == "D,H1,12,ACK\n",
          "formats dashboard command as a D line")
    rejects(lambda: format_downlink_line({"hiker_node_id": "H1", "sequence_number": 1,
                                          "command_type": "UNKNOWN"}), "rejects unknown downlink command")
    rejects(lambda: validate_base_url("http://192.168.1.4:8000/api"), "refuses non-loopback server URL")
    rejects(lambda: validate_base_url("https://127.0.0.1/api"), "refuses HTTPS URL")

    class NoRequestConnection:
        def request(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("non-uplink input must not reach HTTP")

    ignored_log = io.StringIO()
    _process_line("D,H1,12,ACK\n", NoRequestConnection(), "/api", "BASE", "test-token", lambda _line: None, ignored_log)
    check(ignored_log.getvalue() == "ignored non-U line\n", "ignores non-U input with one short stderr note")
    comment_log = io.StringIO()
    _process_line("# base diagnostic only\n", NoRequestConnection(), "/api", "BASE", "test-token", lambda _line: None, comment_log)
    check(comment_log.getvalue() == "", "silently ignores generic base debug comments without an ingest request")
    malformed_log = io.StringIO()
    _process_line("U,H1,bad\n", NoRequestConnection(), "/api", "BASE", "test-token", lambda _line: None, malformed_log)
    check(malformed_log.getvalue().startswith("rejected line: U line must contain"),
          "still rejects malformed lines beginning with U,")
    non_ascii_log = io.StringIO()
    _process_line(b"U,H1,1,14.8,121.0,7.5,7,84,00001,DIRECT,\xff\n", NoRequestConnection(),
                  "/api", "BASE", "test-token", lambda _line: None, non_ascii_log)
    check(non_ascii_log.getvalue() == "rejected line: input is not ASCII\n",
          "rejects non-ASCII bytes through line processing")


def test_fake_generator() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "fake_esp32.py"), "--count", "2", "--interval-s", "0"],
        text=True, capture_output=True, check=False,
    )
    lines = [line for line in result.stdout.splitlines() if line.startswith("U,")]
    check(result.returncode == 0 and len(lines) == 2 and lines[0].split(",")[2] == "1"
          and lines[1].split(",")[2] == "2", "fake generator outputs requested increasing sequences")
    check("no radio delivery" in result.stdout.lower(), "fake generator labels output as illustrative")


def test_serial_timeout_keeps_reader_alive() -> None:
    valid_line = b"U,H1,22,14.8,121.0,7.5,7,84,00001,DIRECT\n"

    class FakeSerial:
        def __init__(self) -> None:
            self.reads = iter((b"", valid_line))
            self.calls = 0

        def readline(self) -> bytes:
            self.calls += 1
            return next(self.reads, b"")

    fake = FakeSerial()
    serial_module = SimpleNamespace(Serial=lambda **_kwargs: fake)
    with patch.dict(sys.modules, {"serial": serial_module}):
        lines, connection = _serial_lines("COM-test", 115200)
        first_line = next(iter(lines))
    check(first_line == valid_line and fake.calls == 2 and connection is fake,
          "serial reader skips an empty timeout read and yields the next U line")


def test_serial_partial_line_is_discarded_on_drop() -> None:
    class FakeSerial:
        def __init__(self) -> None:
            self.reads = iter((b"U,H1,22,14.8,121.0,7.5,7,84,00001",))

        def readline(self) -> bytes:
            try:
                return next(self.reads)
            except StopIteration as exc:
                raise OSError("USB disconnected") from exc

    fake = FakeSerial()
    serial_module = SimpleNamespace(Serial=lambda **_kwargs: fake)
    log = io.StringIO()
    with patch.dict(sys.modules, {"serial": serial_module}):
        lines, connection = _serial_lines("COM-test", 115200, log=log)
        try:
            next(iter(lines))
        except OSError:
            pass
    connection.close = lambda: None
    check(log.getvalue().count("discarded incomplete serial line on disconnect") == 1,
          "partial serial line is discarded and logged once on drop")


def test_serial_line_split_across_reads_is_joined() -> None:
    expected = b"U,H1,25,14.8,121.0,7.5,7,84,00001,DIRECT\n"

    class FakeSerial:
        def __init__(self) -> None:
            self.reads = iter((expected[:-1], expected[-1:]))
            self.calls = 0

        def readline(self) -> bytes:
            self.calls += 1
            return next(self.reads)

        def close(self) -> None:
            pass

    fake = FakeSerial()
    with patch.dict(sys.modules, {"serial": SimpleNamespace(Serial=lambda **_kwargs: fake)}):
        lines, connection = _serial_lines("COM-test", 115200, log=io.StringIO())
        reader = iter(lines)
        actual = next(reader)
        reader.close()
    connection.close()
    check(actual == expected and fake.calls == 2,
          "line split across two serial reads is joined and yielded once")


def test_serial_overlong_line_is_discarded_and_reader_continues() -> None:
    expected = b"U,H1,26,14.8,121.0,7.5,7,84,00001,DIRECT\n"

    class FakeSerial:
        def __init__(self) -> None:
            self.reads = iter((
                b"x" * (bridge_module.SERIAL_PENDING_MAX_BYTES + 1),
                b"discarded remainder\n",
                expected,
            ))

        def readline(self) -> bytes:
            return next(self.reads)

        def close(self) -> None:
            pass

    fake = FakeSerial()
    log = io.StringIO()
    with patch.dict(sys.modules, {"serial": SimpleNamespace(Serial=lambda **_kwargs: fake)}):
        lines, connection = _serial_lines("COM-test", 115200, log=log)
        reader = iter(lines)
        actual = next(reader)
        reader.close()
    connection.close()
    check(actual == expected and log.getvalue().count("discarded overlong serial line") == 1,
          "over-cap line is logged once and discarded while the next complete line is yielded")


def test_serial_complete_over_cap_read_is_discarded() -> None:
    expected = b"U,H1,27,14.8,121.0,7.5,7,84,00001,DIRECT\n"

    class FakeSerial:
        def __init__(self) -> None:
            self.reads = iter((b"x" * (bridge_module.SERIAL_PENDING_MAX_BYTES + 1) + b"\n", expected))

        def readline(self) -> bytes:
            return next(self.reads)

        def close(self) -> None:
            pass

    fake = FakeSerial()
    log = io.StringIO()
    with patch.dict(sys.modules, {"serial": SimpleNamespace(Serial=lambda **_kwargs: fake)}):
        lines, connection = _serial_lines("COM-test", 115200, log=log)
        reader = iter(lines)
        actual = next(reader)
        reader.close()
    connection.close()
    check(actual == expected and log.getvalue().count("discarded overlong serial line") == 1,
          "complete over-cap read is discarded once and the next complete line is yielded")


class _FakeStatusReporter:
    def __init__(self) -> None:
        self.ticks = 0

    def tick(self) -> None:
        self.ticks += 1


class _FakeSerialHandle:
    def __init__(self) -> None:
        self.close_count = 0

    def close(self) -> None:
        self.close_count += 1


def _raises_serial_drop():
    raise OSError("USB disconnected")
    yield b""  # pragma: no cover - makes this a generator


def _line_then_interrupt(line: bytes):
    yield line
    raise KeyboardInterrupt()


def test_serial_reconnect_after_drop() -> None:
    first_line = b"U,H1,22,14.8,121.0,7.5,7,84,00001,DIRECT\n"
    second_line = b"U,H1,23,14.8,121.0,7.5,7,84,00001,DIRECT\n"
    first_handle = _FakeSerialHandle()
    second_handle = _FakeSerialHandle()
    state: dict[str, object | None] = {"handle": first_handle}
    processed: list[bytes] = []
    delays: list[int] = []
    log = io.StringIO()

    def open_reader(_port: str, _baud: int, **_kwargs: object):
        check(first_handle.close_count == 1, "old serial handle closes before reconnect open")
        return _line_then_interrupt(second_line), second_handle

    def wait(delay: int, _reporter: object) -> None:
        delays.append(delay)

    try:
        bridge_module._run_serial_with_reconnect(
            "COM7", 115200, iter((first_line,)), first_handle, state,
            lambda line: (processed.append(line) or True), _FakeStatusReporter(), log,
            open_reader=open_reader, wait_for_retry=wait,
        )
    except KeyboardInterrupt:
        pass
    check(processed == [first_line, second_line] and delays == [1],
          "complete line before drop and line after successful reconnect are processed")
    check(first_handle.close_count == 1 and second_handle.close_count == 1 and state["handle"] is None,
          "each serial handle closes once across reconnect and Ctrl+C")
    check("serial reconnect attempt 1 opened COM7" in log.getvalue(),
          "successful reconnect attempt is logged")
    check("serial port dropped (OSError):" in log.getvalue(),
          "serial drop log includes the exception class")


def test_serial_reconnect_backoff_and_instant_drop() -> None:
    initial_handle = _FakeSerialHandle()
    state: dict[str, object | None] = {"handle": initial_handle}
    delays: list[int] = []
    attempts: list[int] = []
    log = io.StringIO()

    def open_fails(_port: str, _baud: int, **_kwargs: object):
        attempts.append(1)
        raise OSError("port not present")

    def stop_after_backoff(delay: int, _reporter: object) -> None:
        delays.append(delay)
        if len(delays) > 5:
            raise KeyboardInterrupt()

    try:
        bridge_module._run_serial_with_reconnect(
            "COM7", 115200, _raises_serial_drop(), initial_handle, state,
            lambda _line: False, _FakeStatusReporter(), log,
            open_reader=open_fails, wait_for_retry=stop_after_backoff,
        )
    except KeyboardInterrupt:
        pass
    check(delays == [1, 2, 4, 8, 10, 10] and len(attempts) == 5,
          "repeated opens back off exponentially and cap at 10 seconds")
    check(log.getvalue().count("serial reconnect attempt ") == 5,
          "one reconnect result line is logged per open attempt")

    initial_handle = _FakeSerialHandle()
    handles = [initial_handle, _FakeSerialHandle(), _FakeSerialHandle()]
    state = {"handle": initial_handle}
    delays = []
    opened = [0]

    def open_instant_drop(_port: str, _baud: int, **_kwargs: object):
        opened[0] += 1
        handle = handles[opened[0]]
        if opened[0] == 1:
            return _raises_serial_drop(), handle
        return _line_then_interrupt(b"U,H1,24,14.8,121.0,7.5,7,84,00001,DIRECT\n"), handle

    try:
        bridge_module._run_serial_with_reconnect(
            "COM7", 115200, _raises_serial_drop(), initial_handle, state,
            lambda _line: True, _FakeStatusReporter(), io.StringIO(),
            open_reader=open_instant_drop,
            wait_for_retry=lambda delay, _reporter: delays.append(delay),
        )
    except KeyboardInterrupt:
        pass
    check(delays == [1, 2], "instant-drop reconnect does not reset backoff on open")
    check(all(handle.close_count == 1 for handle in handles) and state["handle"] is None,
          "instant-drop sessions close each handle before another retry")


def test_ctrl_c_closes_serial_handle() -> None:
    handle = _FakeSerialHandle()
    state: dict[str, object | None] = {"handle": handle}
    delays: list[int] = []
    try:
        bridge_module._run_serial_with_reconnect(
            "COM7", 115200, _raises_keyboard_interrupt(), handle, state,
            lambda _line: False, _FakeStatusReporter(), io.StringIO(),
            wait_for_retry=lambda delay, _reporter: delays.append(delay),
        )
    except KeyboardInterrupt:
        pass
    check(handle.close_count == 1 and state["handle"] is None and not delays,
          "Ctrl+C exits immediately and closes the current serial handle once")


def _raises_keyboard_interrupt():
    raise KeyboardInterrupt()
    yield b""  # pragma: no cover - makes this a generator


def test_first_serial_open_failure_does_not_reconnect() -> None:
    stderr = io.StringIO()
    with patch.dict(os.environ, {"TRAILWATCH_BRIDGE_TOKEN": "test-token"}), \
         patch.object(bridge_module, "load_bridge_config", return_value={}), \
         patch.object(bridge_module, "_serial_lines", side_effect=OSError("bad COM port")) as open_mock, \
         contextlib.redirect_stderr(stderr):
        result = bridge_module.main([
            "--port", "COM7", "--baud", "115200", "--base-url", "http://127.0.0.1:8000/api"
        ])
    check(result == 2 and open_mock.call_count == 1 and "serial bridge refused" in stderr.getvalue(),
          "first serial open failure preserves the existing exit instead of retrying")


def test_main_ctrl_c_during_backoff_runs_cleanup_once() -> None:
    class FakeHttpConnection:
        def __init__(self) -> None:
            self.close_count = 0

        def close(self) -> None:
            self.close_count += 1

    serial_handle = _FakeSerialHandle()
    http_connection = FakeHttpConnection()
    status_posts: list[tuple[str, str]] = []

    def open_initial(_port: str, _baud: int, **_kwargs: object):
        return _raises_serial_drop(), serial_handle

    with patch.dict(os.environ, {"TRAILWATCH_BRIDGE_TOKEN": "test-token"}), \
         patch.object(bridge_module, "load_bridge_config", return_value={}), \
         patch.object(bridge_module, "_serial_lines", side_effect=open_initial), \
         patch.object(bridge_module, "_wait_for_reconnect", side_effect=KeyboardInterrupt), \
         patch.object(bridge_module.http.client, "HTTPConnection", return_value=http_connection), \
         patch.object(bridge_module, "_post_component_status",
                      side_effect=lambda _host, _port, _prefix, _token, component, state, *_args: status_posts.append((component, state))), \
         contextlib.redirect_stderr(io.StringIO()):
        result = bridge_module.main([
            "--port", "COM7", "--baud", "115200", "--base-url", "http://127.0.0.1:8000/api"
        ])
    check(result == 0 and serial_handle.close_count == 1 and http_connection.close_count == 1,
          "Ctrl+C during reconnect backoff closes serial and HTTP handles once")
    check(status_posts == [("SERIAL_BRIDGE", "ONLINE"), ("SERIAL_BRIDGE", "OFFLINE")],
          "Ctrl+C during backoff runs bridge status cleanup once")


def test_http_400_logs_are_rate_limited_and_do_not_downlink() -> None:
    body = json.dumps({"error": "bad payload test-token " + "x" * 360})

    class FakeResponse:
        status = 400

        def read(self) -> bytes:
            return body.encode("utf-8")

    class FakeConnection:
        def __init__(self) -> None:
            self.requests = 0

        def request(self, *_args: object, **_kwargs: object) -> None:
            self.requests += 1

        def getresponse(self) -> FakeResponse:
            return FakeResponse()

        def close(self) -> None:
            pass

    connection = FakeConnection()
    log = io.StringIO()
    downlinks: list[str] = []
    limiter = bridge_module.Http400LogLimiter()
    lines = (
        "U,H1,30,14.8,121.0,7.5,7,84,00001,DIRECT\n",
        "U,H1,30,14.8,121.0,7.5,7,84,00001,DIRECT\n",
        "U,H1,31,14.8,121.0,7.5,7,84,00001,DIRECT\n",
    )
    for line in lines:
        _process_line(line, connection, "/api", "BASE", "test-token", downlinks.append, log, limiter)
    logged = log.getvalue().splitlines()
    check(len(logged) == 2 and "node=H1 seq=30 HTTP=400" in logged[0]
          and "node=H1 seq=31 HTTP=400" in logged[1],
          "HTTP 400 logs once per node/sequence and separately logs a second key")
    check(all(len(line.split("body=", 1)[1]) <= 300 for line in logged)
          and "test-token" not in log.getvalue() and "[redacted]" in log.getvalue(),
          "HTTP 400 body is redacted then truncated to 300 characters, including JSON errors")
    check(connection.requests == 3 and not downlinks,
          "HTTP 400 is not retried and never writes a downlink")

    now = [0.0]
    bounded = bridge_module.Http400LogLimiter(max_entries=2, clock=lambda: now[0])
    bounded.should_log("H1", 1)
    bounded.should_log("H1", 2)
    bounded.should_log("H1", 3)
    now[0] = 61.0
    allowed_after_expiry = bounded.should_log("H1", 1)
    check(len(bounded.last_logged) == 1 and allowed_after_expiry,
          "HTTP 400 limiter prunes stale keys and caps retained entries")


def test_base_status_reporting() -> None:
    cases = {
        "# BASE ready": "ONLINE",
        "# listening... radio OK": "ONLINE",
        "# RADIO PROBLEM: init failed": "OFFLINE",
        "# RADIO RESTART FAILED": "OFFLINE",
        "# RADIO NOT READY": "OFFLINE",
        "# RADIO RESTARTED": "ONLINE",
    }
    check(all(bridge_module.base_status_from_line(line) == state for line, state in cases.items()),
          "parses each base ready, listening, problem, restart-failed, not-ready, and restarted comment")
    check(bridge_module.base_status_from_line("# unrelated boot message") is None
          and bridge_module.base_status_from_line("U,H1,1,14.8,121,7,7,84,00000,DIRECT") is None,
          "does not infer a base radio state from unrelated comments or uplinks")

    now = [0.0]
    posts: list[tuple[str, str, str]] = []
    log = io.StringIO()
    reporter = bridge_module.BridgeStatusReporter(lambda *values: posts.append(values), log, lambda: now[0])
    reporter.start()
    reporter.observe_line("# BASE ready\n")
    reporter.observe_line("# BASE ready\n")
    base_posts = [item for item in posts if item[0] == "BASE_CAMP"]
    check(posts[0][:2] == ("SERIAL_BRIDGE", "ONLINE") and len(base_posts) == 1
          and base_posts[0] == ("BASE_CAMP", "ONLINE", "# BASE ready"),
          "posts bridge startup and base state transition once with original line details")
    now[0] = 5.0
    reporter.tick()
    check(sum(item[0] == "SERIAL_BRIDGE" and item[1] == "ONLINE" for item in posts) == 2
          and sum(item[0] == "BASE_CAMP" and item[1] == "ONLINE" for item in posts) == 2,
          "refreshes online bridge and base states on the five-second interval")
    now[0] = 6.0
    reporter.observe_line("# RADIO PROBLEM: radio init failed\n")
    reporter.observe_line("# RADIO PROBLEM: radio init failed\n")
    check(sum(item[0] == "BASE_CAMP" and item[1] == "OFFLINE" for item in posts) == 1
          and posts[-1][2] == "# RADIO PROBLEM: radio init failed",
          "posts explicit base offline only on transition and preserves the original comment")
    now[0] = 20.0
    reporter.tick()
    check(len([item for item in posts if item[0] == "CHECKPOINT"]) == 0,
          "never posts checkpoint component status")
    reporter.observe_line("# BASE ready" + (" x" * 130))
    check(len(posts[-1][2]) <= 200, "truncates base diagnostic details to 200 characters")

    silence_posts: list[tuple[str, str, str]] = []
    silent_clock = [0.0]
    silent = bridge_module.BridgeStatusReporter(lambda *values: silence_posts.append(values), io.StringIO(), lambda: silent_clock[0])
    silent.start()
    silent_clock[0] = 19.0
    silent.tick()
    check(not any(item[0] == "BASE_CAMP" for item in silence_posts), "does not mark base offline before 20 seconds of silence")
    silent_clock[0] = 20.0
    silent.tick()
    silent_clock[0] = 22.0
    silent.tick()
    offline = [item for item in silence_posts if item[0] == "BASE_CAMP" and item[1] == "OFFLINE"]
    check(offline == [("BASE_CAMP", "OFFLINE", "no output from base for 20 s")],
          "posts base offline once after 20 seconds without output")
    silent_clock[0] = 23.0
    silent.observe_line("garbage boot line\n")
    check(silence_posts[-1] == ("BASE_CAMP", "ONLINE", "garbage boot line"),
          "returns base online when any serial output resumes after silence")


def test_status_post_is_isolated_and_redacts_token() -> None:
    token = "status-secret-token"
    requested: list[tuple[str, str, dict[str, object] | None, dict[str, str]]] = []

    class Response:
        status = 200
        def read(self) -> bytes:
            return b'{"ok":true}'

    class FakeConnection:
        def __init__(self, _host: str, _port: int, timeout: float):
            check(timeout == 1.5, "status requests use the bounded 1.5 second timeout")
        def request(self, method: str, path: str, body: bytes | None, headers: dict[str, str]) -> None:
            requested.append((method, path, json.loads(body) if body else None, headers))
        def getresponse(self) -> Response:
            return Response()
        def close(self) -> None:
            return

    with patch.object(bridge_module.http.client, "HTTPConnection", FakeConnection):
        ok = bridge_module._post_component_status("127.0.0.1", 8000, "/api", token, "SERIAL_BRIDGE", "ONLINE", "bridge started", io.StringIO())
    check(ok and requested[0][0:3] == ("POST", "/api/bridge/status", {
        "component": "SERIAL_BRIDGE", "state": "ONLINE", "details": "bridge started",
    }) and requested[0][3]["X-Bridge-Token"] == token, "posts status to the authenticated bridge status route")

    class BrokenConnection:
        def __init__(self, *_args: object, **_kwargs: object):
            raise OSError(f"offline {token}")

    failure_log = io.StringIO()
    with patch.object(bridge_module.http.client, "HTTPConnection", BrokenConnection):
        reporter = bridge_module.BridgeStatusReporter(
            lambda component, state, details: bridge_module._post_component_status(
                "127.0.0.1", 8000, "/api", token, component, state, details, failure_log
            ), failure_log,
        )
        reporter.start()
    check("bridge status post failed" in failure_log.getvalue() and token not in failure_log.getvalue(),
          "status posting catches errors, logs a short message, and never prints the token")

    class IngestResponse:
        status = 201
        def read(self) -> bytes:
            return b'{"ok":true,"duplicate":true,"command":null}'

    class IngestConnection:
        def __init__(self) -> None:
            self.paths: list[str] = []
        def request(self, _method: str, path: str, **_kwargs: object) -> None:
            self.paths.append(path)
        def getresponse(self) -> IngestResponse:
            return IngestResponse()
        def close(self) -> None:
            return

    ingest_connection = IngestConnection()
    _process_line("U,H1,15,14.8,121.0,7.5,7,84,00000,DIRECT\n", ingest_connection, "/api", "BASE", token, lambda _line: None, io.StringIO())
    check("/api/bridge/ingest" in ingest_connection.paths,
          "uplink ingest continues independently after a status-post failure")


def test_bridge_config_and_port_listing() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        config_path = Path(temp_dir) / "bridge.json"
        config_path.write_text(json.dumps({
            "port": "COM6", "baud": 115200, "base_url": "http://127.0.0.1:8000/api",
        }), encoding="utf-8")
        config = bridge_module.load_bridge_config(config_path)
        check(config == {"port": "COM6", "baud": 115200, "base_url": "http://127.0.0.1:8000/api"},
              "loads and validates bridge.json settings")
        overridden = bridge_module.resolve_bridge_settings(
            config, "COM9", 9600, "http://localhost:8002/api"
        )
        check(overridden == ("COM9", 9600, "http://localhost:8002/api"),
              "command-line settings override bridge.json")

        config_path.write_text("{bad json", encoding="utf-8")
        with patch.object(bridge_module, "BRIDGE_CONFIG_PATH", config_path):
            output = io.StringIO()
            errors = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                exit_code = bridge_module.main(["--stdin", "--base-url", "http://127.0.0.1:8000/api"])
        check(exit_code == 2 and "invalid JSON" in errors.getvalue(),
              "refuses to start with malformed bridge.json")

        config_path.write_text(json.dumps({
            "port": "not-a-port", "baud": 115200, "base_url": "http://127.0.0.1:8000/api",
        }), encoding="utf-8")
        rejects(lambda: bridge_module.load_bridge_config(config_path), "rejects invalid configured port")
        config_path.write_text(json.dumps({
            "port": "COM6", "baud": 115200, "base_url": "http://192.168.1.8:8000/api",
        }), encoding="utf-8")
        rejects(lambda: bridge_module.load_bridge_config(config_path), "rejects non-loopback configured URL")

    serial_pkg = types.ModuleType("serial")
    serial_pkg.__path__ = []  # type: ignore[attr-defined]
    tools_pkg = types.ModuleType("serial.tools")
    tools_pkg.__path__ = []  # type: ignore[attr-defined]
    ports_module = types.ModuleType("serial.tools.list_ports")
    ports_module.comports = lambda: [types.SimpleNamespace(device="COM6", description="USB Serial Adapter")]  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {
        "serial": serial_pkg, "serial.tools": tools_pkg, "serial.tools.list_ports": ports_module,
    }):
        output = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            exit_code = bridge_module.main(["--list-ports"])
    check(exit_code == 0 and output.getvalue() == "COM6 - USB Serial Adapter\n" and not errors.getvalue(),
          "--list-ports imports fake list_ports and prints device with description")

    with patch.dict(sys.modules, {"serial": None}):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            exit_code = bridge_module.main(["--list-ports"])
    check(exit_code == 2 and "--list-ports requires pyserial" in errors.getvalue(),
          "--list-ports gives a clear error when pyserial is missing")


def test_php_bridge_token_helper() -> None:
    php_cli = Path(r"C:\xampp\php\php.exe")
    if not php_cli.is_file():
        found = shutil.which("php")
        php_cli = Path(found) if found else Path()
    helper = ROOT / "tools" / "print_bridge_token.php"
    if not php_cli.is_file():
        check(False, "PHP helper test requires an available PHP CLI")
        return

    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        temp_root = Path(temp_dir)
        temp_tools = temp_root / "tools"
        temp_tools.mkdir()
        helper_copy = temp_tools / "print_bridge_token.php"
        shutil.copyfile(helper, helper_copy)
        config_file = temp_root / "config.php"
        config_file.write_text(
            "<?php return ['bridge_tokens' => ['demo' => 'demo-test-token', 'live' => 'live-test-token']];",
            encoding="utf-8",
        )
        for mode, expected in (("demo", "demo-test-token"), ("live", "live-test-token")):
            result = subprocess.run(
                [str(php_cli), str(helper_copy), mode],
                text=True, capture_output=True, check=False,
            )
            check(result.returncode == 0 and result.stdout == expected and not result.stdout.endswith("\n"),
                  f"PHP helper returns only the selected {mode} token without a newline")

        unknown = subprocess.run(
            [str(php_cli), str(helper_copy), "unknown"],
            text=True, capture_output=True, check=False,
        )
        check(unknown.returncode != 0 and unknown.stdout == "" and unknown.stderr == "",
              "PHP helper prints nothing for an unknown mode")


def run_launcher_preflight(
    project_root: Path,
    available_ports: tuple[str, ...],
    *,
    no_prompt: bool = True,
    port: str | None = None,
    prompt_responses: tuple[str, ...] = (),
    no_available_ports: bool = False,
    port_check_results: tuple[str, ...] = ("FREE",),
    processes: tuple[dict[str, object], ...] = (),
) -> subprocess.CompletedProcess[str]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("Windows PowerShell is required for launcher preflight tests")
    command = [
        powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
        str(ROOT / "tools" / "launch_bridge.ps1"), "-ProjectRoot", str(project_root), "-PreflightOnly",
        "-TestMode", "-TestPortCheckResults", "|".join(port_check_results),
        "-TestProcessesJson", json.dumps(processes),
    ]
    if no_prompt:
        command.append("-NoPrompt")
    if port is not None:
        command.extend(["-Port", port])
    if available_ports:
        command.extend(["-TestAvailablePorts", "|".join(available_ports)])
    if prompt_responses:
        command.extend(["-TestPromptResponses", "|".join(prompt_responses)])
    if no_available_ports:
        command.append("-TestNoAvailablePorts")
    return subprocess.run(command, text=True, capture_output=True, check=False, timeout=10)


def test_launcher_first_run_setup() -> None:
    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        root = Path(temp_dir)
        data = root / "data"
        data.mkdir()
        runtime = root / ".runtime"
        runtime.mkdir()
        (runtime / "dashboard-server.port").write_text("8006", encoding="utf-8")
        example = ROOT / "data" / "bridge.example.json"
        shutil.copyfile(example, data / "bridge.example.json")
        created = run_launcher_preflight(root, ("COM6",))
        created_config = data / "bridge.json"
        check(created.returncode == 0 and created_config.is_file()
              and "Created data/bridge.json" in created.stdout
              and json.loads(created_config.read_text(encoding="utf-8"))["port"] == "COM6"
              and "http://127.0.0.1:8006/api" in created.stdout,
              f"launcher creates bridge.json from the example on first run ({created.returncode}; {created.stdout!r}; {created.stderr!r})")

    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        root = Path(temp_dir)
        data = root / "data"
        runtime = root / ".runtime"
        data.mkdir()
        runtime.mkdir()
        (data / "bridge.json").write_text(
            json.dumps({"port": "COM6", "baud": 115200}), encoding="utf-8",
        )
        (runtime / "dashboard-server.port").write_text("8011", encoding="utf-8")
        result = run_launcher_preflight(root, ("COM6",))
        check(result.returncode == 0 and "http://127.0.0.1:8011/api" in result.stdout,
              f"launcher resolves missing base_url from the saved dashboard port ({result.returncode}; {result.stdout!r}; {result.stderr!r})")

    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        root = Path(temp_dir)
        data = root / "data"
        runtime = root / ".runtime"
        data.mkdir()
        runtime.mkdir()
        (data / "bridge.json").write_text(json.dumps({"port": "COM6", "baud": 115200}), encoding="utf-8")
        missing = run_launcher_preflight(root, ("COM6",))
        missing_error = " ".join(missing.stderr.split())
        check(missing.returncode != 0 and "Start Launch Dashboard.bat first" in missing_error,
              "launcher explains how to proceed when the dashboard port file is missing")

    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        root = Path(temp_dir)
        data = root / "data"
        data.mkdir()
        (data / "bridge.json").write_text(json.dumps({
            "port": "COM6", "baud": 115200, "base_url": "http://127.0.0.1:8000/api",
        }), encoding="utf-8")
        selected = run_launcher_preflight(root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
                                          prompt_responses=("1",))
        saved = json.loads((data / "bridge.json").read_text(encoding="utf-8"))
        check(selected.returncode == 0 and "1) COM7 - USB-SERIAL CH340 (COM7)" in selected.stdout
              and "Resolved bridge serial port: COM7" in selected.stdout
              and saved == {"port": "COM7", "baud": 115200, "base_url": "http://127.0.0.1:8000/api"},
              f"menu lists ports, selects a replacement COM port, and saves only the port value ({selected.returncode}; {selected.stdout!r}; {selected.stderr!r})")


def make_launcher_fixture() -> tuple[tempfile.TemporaryDirectory, Path, Path]:
    temp_dir = tempfile.TemporaryDirectory(dir=ROOT / ".runtime")
    root = Path(temp_dir.name)
    data = root / "data"
    runtime = root / ".runtime"
    data.mkdir()
    runtime.mkdir()
    config = data / "bridge.json"
    config.write_text(json.dumps({
        "port": "COM6", "baud": 115200, "base_url": "http://127.0.0.1:8000/api",
    }), encoding="utf-8")
    return temp_dir, root, config


def test_port_menu_and_noninteractive_modes() -> None:
    temp_dir, root, config = make_launcher_fixture()
    try:
        config.write_text(json.dumps({"port": "COM5", "baud": 115200,
                                      "base_url": "http://127.0.0.1:8000/api"}), encoding="utf-8")
        exact_listing = run_launcher_preflight(
            root,
            ("", "COM1 - Communications Port (COM1)", "", "COM7 - USB-SERIAL CH340 (COM7)", ""),
            no_prompt=False, prompt_responses=("__EMPTY__", "2"),
        )
        check(exact_listing.returncode == 0
              and "1) COM1 - Communications Port (COM1)" in exact_listing.stdout
              and "2) COM7 - USB-SERIAL CH340 (COM7)" in exact_listing.stdout
              and "[Enter =" not in exact_listing.stdout
              and exact_listing.stdout.count("Type a number, R or Q.") == 1
              and "Type a number, R or Q." in exact_listing.stdout
              and "Resolved bridge serial port: COM7" in exact_listing.stdout
              and exact_listing.stdout.count("Available serial ports:") == 2,
              "menu skips blank lines, Enter alone does not select, and a listed number selects COM7")
    finally:
        temp_dir.cleanup()

    temp_dir, root, config = make_launcher_fixture()
    try:
        config.write_text(json.dumps({"port": "COM7", "baud": 57600,
                                      "base_url": "http://127.0.0.1:8002/api"}), encoding="utf-8")
        saved_default = run_launcher_preflight(
            root, ("COM1 - Communications Port (COM1)", "COM7 - USB-SERIAL CH340 (COM7)"),
            no_prompt=False, prompt_responses=("1",),
        )
        check(saved_default.returncode == 0 and "2) COM7 - USB-SERIAL CH340 (COM7) (last used)" in saved_default.stdout
              and "[Enter =" not in saved_default.stdout
              and "Resolved bridge serial port: COM1" in saved_default.stdout,
              "saved port is labelled last used but does not auto-select")
    finally:
        temp_dir.cleanup()

    temp_dir, root, config = make_launcher_fixture()
    try:
        config.write_text(json.dumps({"port": "COM5", "baud": 115200,
                                      "base_url": "http://127.0.0.1:8000/api"}), encoding="utf-8")
        ch340_default = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("__EMPTY__", "1"),
        )
        check(ch340_default.returncode == 0 and "[Enter =" not in ch340_default.stdout
              and ch340_default.stdout.count("Available serial ports:") == 2
              and "Type a number, R or Q." in ch340_default.stdout
              and "Resolved bridge serial port: COM7" in ch340_default.stdout,
              "single CH340 port does not auto-select after Enter")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        no_default = run_launcher_preflight(
            root, ("COM1 - Communications Port (COM1)", "COM2 - USB Adapter (COM2)"),
            no_prompt=False, prompt_responses=("2",),
        )
        check(no_default.returncode == 0 and "[Enter =" not in no_default.stdout
              and "Resolved bridge serial port: COM2" in no_default.stdout,
              f"menu requires a number when there is no default port ({no_default.returncode}; {no_default.stdout!r}; {no_default.stderr!r})")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        invalid_then_number = run_launcher_preflight(
            root, ("COM1 - Communications Port (COM1)", "COM2 - USB Adapter (COM2)"),
            no_prompt=False, prompt_responses=("not a number", "2"),
        )
        check(invalid_then_number.returncode == 0 and "Type a number, R or Q." in invalid_then_number.stdout
              and "Resolved bridge serial port: COM2" in invalid_then_number.stdout,
              f"invalid menu input is rejected and selection is retried ({invalid_then_number.returncode}; {invalid_then_number.stdout!r}; {invalid_then_number.stderr!r})")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        rescanned = run_launcher_preflight(
            root, ("COM1 - Communications Port (COM1)", "COM7 - USB-SERIAL CH340 (COM7)"),
            no_prompt=False, prompt_responses=("R", "2"),
        )
        check(rescanned.returncode == 0 and rescanned.stdout.count("Available serial ports:") == 2
              and "Resolved bridge serial port: COM7" in rescanned.stdout,
              "R rescans and displays the port menu again")
        quit_menu = run_launcher_preflight(
            root, ("COM1 - Communications Port (COM1)",), no_prompt=False,
            prompt_responses=("Q",),
        )
        check(quit_menu.returncode != 0 and "Available serial ports:" in quit_menu.stdout
              and "Resolved bridge serial port:" not in quit_menu.stdout,
              "Q exits without choosing or starting the bridge")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        none_found = run_launcher_preflight(root, (), no_prompt=False, no_available_ports=True,
                                            prompt_responses=("Q",))
        check(none_found.returncode != 0 and "No serial ports found" in none_found.stdout
              and "Type R to rescan or Q to quit" in none_found.stdout,
              f"empty port list offers rescan or quit and never starts bridge ({none_found.returncode}; {none_found.stdout!r}; {none_found.stderr!r})")
    finally:
        temp_dir.cleanup()

    temp_dir, root, config = make_launcher_fixture()
    try:
        explicit_present = run_launcher_preflight(root, ("COM7 - USB-SERIAL CH340 (COM7)",),
                                                  no_prompt=False, port="COM7")
        check(explicit_present.returncode == 0 and "Resolved bridge serial port: COM7" in explicit_present.stdout
              and "Available serial ports:" not in explicit_present.stdout,
              "-Port skips the menu when that port is present")
        explicit_absent = run_launcher_preflight(root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
                                                 port="COM6", prompt_responses=("1",))
        check(explicit_absent.returncode == 0 and "Available serial ports:" in explicit_absent.stdout
              and "Resolved bridge serial port: COM7" in explicit_absent.stdout,
              "-Port falls back to the menu when requested port is absent")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        no_prompt_saved = run_launcher_preflight(root, ("COM6 - USB Serial (COM6)",))
        check(no_prompt_saved.returncode == 0 and "Resolved bridge serial port: COM6" in no_prompt_saved.stdout
              and "Available serial ports:" not in no_prompt_saved.stdout,
              "-NoPrompt uses the saved present port without showing a menu")
        no_prompt_missing = run_launcher_preflight(root, ("COM7 - USB Serial (COM7)",))
        check(no_prompt_missing.returncode != 0 and "NoPrompt port COM6" in no_prompt_missing.stderr,
              "-NoPrompt fails clearly when the saved port is absent")
    finally:
        temp_dir.cleanup()


def test_bridge_batch_no_argument_dispatch() -> None:
    batch = (ROOT / "Launch Bridge.bat").read_text(encoding="utf-8").replace("\r\n", "\n")
    nested_if_else = re.search(r"(?im)^\s*if\b[^\n]*\bif\b[^\n]*\(\s*\n[\s\S]*?\n\s*\)\s*else\s*\(", batch)
    check(nested_if_else is None, "Launch Bridge.bat has no nested-if/else binding pattern")

    dispatch = re.search(r"(?is)if\s+defined\s+PORT_ARG\s*\(\s*(.*?)\s*\)\s*else\s*\(\s*(.*?)\s*\)", batch)
    no_argument_reaches_powershell = bool(dispatch and "powershell.exe" in dispatch.group(2)
                                          and "%*" in dispatch.group(2))
    check(no_argument_reaches_powershell, "Launch Bridge.bat no-argument path calls PowerShell")
    check("findstr.exe /i /c:\"-NoPrompt\"" in batch and "if errorlevel 1 pause" in batch,
          "Launch Bridge.bat skips pause when -NoPrompt is present")


def test_busy_port_cleanup() -> None:
    # A free port is accepted without any holder list or cleanup prompt.
    temp_dir, root, _config = make_launcher_fixture()
    try:
        free = run_launcher_preflight(root, ("COM7 - USB-SERIAL CH340 (COM7)",),
                                      no_prompt=False, prompt_responses=("1",))
        check(free.returncode == 0 and "Close these?" not in free.stdout
              and "Resolved bridge serial port: COM7" in free.stdout,
              "free port continues without asking to close processes")
    finally:
        temp_dir.cleanup()

    stale_bridge = ({
        "Name": "python.exe", "ProcessId": 9001, "ParentProcessId": 4,
        "CommandLine": 'python tools\\serial_bridge.py --port COM7 --token NEVER_PRINT_THIS',
    },)
    temp_dir, root, _config = make_launcher_fixture()
    try:
        stale = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1", "Y"), port_check_results=("BUSY:PermissionError: Access is denied.", "FREE"),
            processes=stale_bridge,
        )
        check(stale.returncode == 0 and "Python serial_bridge.py" in stale.stdout
              and "TEST MODE: would close python.exe Id 9001" in stale.stdout
              and "NEVER_PRINT_THIS" not in stale.stdout and "--token <redacted>" in stale.stdout
              and "Resolved bridge serial port: COM7" in stale.stdout,
              "busy port lists and offers only the stale bridge process")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        unknown_holder = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1", "1"),
            port_check_results=("BUSY:Access is denied.", "FREE"), processes=(),
        )
        replug = "Could not find what is using COM7. Unplug the ESP32's USB cable, plug it back in, and choose the port again."
        check(unknown_holder.returncode == 0 and replug in unknown_holder.stdout
              and "Resolved bridge serial port: COM7" in unknown_holder.stdout,
              f"unknown port holder is not guessed; launcher returns to menu ({unknown_holder.returncode}; {unknown_holder.stdout!r}; {unknown_holder.stderr!r})")
    finally:
        temp_dir.cleanup()

    arduino_and_helper = (
        {"Name": "serial-monitor.exe", "ProcessId": 9002, "ParentProcessId": 4,
         "CommandLine": "serial-monitor.exe --port COM7"},
        {"Name": "Arduino IDE.exe", "ProcessId": 9003, "ParentProcessId": 4,
         "CommandLine": '"C:\\Program Files\\Arduino IDE\\Arduino IDE.exe"'},
        {"Name": "Code.exe", "ProcessId": 9004, "ParentProcessId": 4,
         "CommandLine": "Code.exe --reuse-window"},
        {"Name": "python.exe", "ProcessId": 9005, "ParentProcessId": 4,
         "CommandLine": "python unrelated.py"},
    )
    temp_dir, root, _config = make_launcher_fixture()
    try:
        categories = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1", "N", "Y"),
            port_check_results=("BUSY:Access is denied.", "FREE"), processes=arduino_and_helper,
        )
        check(categories.returncode == 0
              and "serial-monitor Close these? (Y/N)" in categories.stdout
              and "Arduino IDE Close these? (Y/N)" in categories.stdout
              and "Closing the Arduino IDE may lose unsaved sketch changes." in categories.stdout
              and "TEST MODE: would close Arduino IDE.exe Id 9003" in categories.stdout
              and "TEST MODE: would close serial-monitor.exe" not in categories.stdout
              and "Code.exe" not in categories.stdout and "unrelated.py" not in categories.stdout,
              f"Arduino IDE is separately confirmed and other process names are ignored ({categories.returncode}; {categories.stdout!r}; {categories.stderr!r})")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        declined = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1", "__EMPTY__", "Q"),
            port_check_results=("BUSY:Access is denied.", "BUSY:Access is denied."),
            processes=stale_bridge,
        )
        check(declined.returncode != 0 and "TEST MODE: would close" not in declined.stdout
              and "Could not find what is using COM7." in declined.stdout,
              "Enter means No and declined holders are not stopped")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        still_busy = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1", "Y", "Q"),
            port_check_results=("BUSY:Access is denied.", "BUSY:Access is denied."),
            processes=stale_bridge,
        )
        replug = "Could not find what is using COM7. Unplug the ESP32's USB cable, plug it back in, and choose the port again."
        check(still_busy.returncode != 0 and replug in still_busy.stdout
              and still_busy.stdout.count("Available serial ports:") == 2,
              "still-busy port shows replug instructions and returns to the menu")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        noninteractive = run_launcher_preflight(
            root, ("COM6 - USB Serial (COM6)",), no_prompt=True,
            port_check_results=("BUSY:Access is denied.",), processes=stale_bridge,
        )
        check(noninteractive.returncode != 0 and "-NoPrompt will not stop processes" in noninteractive.stdout
              and "TEST MODE: would close" not in noninteractive.stdout,
              "NoPrompt fails on a busy saved port without stopping processes")
    finally:
        temp_dir.cleanup()

    temp_dir, root, _config = make_launcher_fixture()
    try:
        other_error = run_launcher_preflight(
            root, ("COM7 - USB-SERIAL CH340 (COM7)",), no_prompt=False,
            prompt_responses=("1",), port_check_results=("ERROR:device disappeared during open",),
        )
        check(other_error.returncode != 0 and "device disappeared during open" in other_error.stderr,
              "non-access port-open error is shown and exits")
    finally:
        temp_dir.cleanup()


def test_launcher_real_port_listing_call_path() -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        check(False, "PowerShell is required for launcher listing integration test")
        return

    with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as temp_dir:
        fake_root = Path(temp_dir)
        serial_dir = fake_root / "serial"
        tools_dir = serial_dir / "tools"
        tools_dir.mkdir(parents=True)
        (serial_dir / "__init__.py").write_text("", encoding="utf-8")
        (tools_dir / "__init__.py").write_text("", encoding="utf-8")
        list_ports = tools_dir / "list_ports.py"
        list_ports.write_text(
            "class Port:\n"
            "    def __init__(self, device, description):\n"
            "        self.device = device\n"
            "        self.description = description\n"
            "def comports():\n"
            "    return [Port('COM1', 'Communications Port (COM1)'), "
            "Port('COM7', 'USB-SERIAL CH340 (COM7)')]\n",
            encoding="utf-8",
        )
        script = ROOT / "tools" / "launch_bridge.ps1"
        command = [
            powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
            "-ProjectRoot", str(ROOT), "-TestPortListingOnly",
        ]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(fake_root) + os.pathsep + environment.get("PYTHONPATH", "")
        listed = subprocess.run(command, cwd=ROOT, env=environment, text=True,
                                capture_output=True, check=False, timeout=10)
        check(listed.returncode == 0
              and "1) COM1 - Communications Port (COM1)" in listed.stdout
              and "2) COM7 - USB-SERIAL CH340 (COM7)" in listed.stdout
              and "[Enter =" not in listed.stdout,
              f"launcher invokes real serial_bridge.py --list-ports with fake pyserial entries ({listed.returncode}; {listed.stdout!r}; {listed.stderr!r})")

        list_ports.write_text("def comports():\n    return []\n", encoding="utf-8")
        empty = subprocess.run(command, cwd=ROOT, env=environment, text=True,
                               capture_output=True, check=False, timeout=10)
        diagnostic_labels = (
            "Python executable:", "Python version:", "Command line:", "Working directory:",
            "Exit code: 0", "Raw stdout (0 lines):", "[stdout begin]", "[stdout end]",
            "Raw stderr:", "[stderr begin]", "[stderr end]", "No serial ports found.",
        )
        check(empty.returncode != 0 and all(label in empty.stdout for label in diagnostic_labels),
              f"empty real listing call prints Python and raw stream diagnostics ({empty.returncode}; {empty.stdout!r}; {empty.stderr!r})")

        list_ports.write_text(
            "def comports():\n    raise RuntimeError('fake list_ports failure')\n",
            encoding="utf-8",
        )
        failed = subprocess.run(command, cwd=ROOT, env=environment, text=True,
                                capture_output=True, check=False, timeout=10)
        check(failed.returncode != 0 and "Exit code: 2" in failed.stdout
              and "Raw stderr:" in failed.stdout and "fake list_ports failure" in failed.stdout,
              f"failed real listing call exposes the raw Python stderr without merging it into stdout ({failed.returncode}; {failed.stdout!r}; {failed.stderr!r})")


def test_launcher_project_root_resolution() -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        check(False, "PowerShell is required for project-root resolution tests")
        return
    script = ROOT / "tools" / "launch_bridge.ps1"
    via_file = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-ResolveRootOnly"],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=10,
    )
    quoted_script = str(script).replace("'", "''")
    command_expression = f"& '{quoted_script}' -ResolveRootOnly"
    via_command = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command_expression],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=10,
    )
    expected = str(ROOT.resolve())
    check(via_file.returncode == 0 and via_file.stdout.strip() == f"Resolved project root: {expected}",
          "root resolution works through PowerShell -File")
    check(via_command.returncode == 0 and via_command.stdout.strip() == f"Resolved project root: {expected}",
          "root resolution works through PowerShell -Command")


def test_local_stub_end_to_end() -> None:
    token = "unit-test-secret-do-not-print"
    requests: list[tuple[str, dict[str, object] | None, str | None]] = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format: str, *_args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8") if length else ""
            try:
                body = json.loads(raw_body) if raw_body else None
            except json.JSONDecodeError:
                body = None
            with lock:
                requests.append((self.path, body, self.headers.get("X-Bridge-Token")))
                index = len(requests)
            if self.path.endswith("/bridge/ingest"):
                sequence = body.get("uplink", {}).get("sequence_number") if isinstance(body, dict) else None
                error_statuses = {3: 400, 4: 401, 5: 409, 6: 422, 7: 500}
                if sequence == 2:
                    status, response = 200, {"duplicate": True, "command": None}
                elif sequence == 9:
                    status, response = 201, {
                        "duplicate": True,
                        "command": {
                            "id": 49, "command_type": "SOS_ACK", "type": "SOS received",
                            "route_type": "DIRECT", "route_via_node_id": None,
                            "hiker_node_id": body["uplink"]["node_id"],
                            "sequence_number": 9, "base_id": "BASE",
                        },
                    }
                elif sequence in error_statuses:
                    status = error_statuses[sequence]
                    response = {"error": f"stub HTTP {status} response"}
                else:
                    command_sequence = sequence if isinstance(sequence, int) else 1
                    status, response = 201, {
                        "duplicate": False,
                        "command": {
                            "id": 40 + command_sequence, "command_type": "ACK", "type": "ACK",
                            "route_type": "DIRECT", "route_via_node_id": None,
                            "hiker_node_id": body["uplink"]["node_id"],
                            "sequence_number": command_sequence, "base_id": "BASE",
                        },
                    }
            elif self.path.startswith("/api/commands/") and self.path.endswith("/status"):
                status, response = 200, {"ok": True, "status": "SENT_TO_BASE"}
            elif self.path == "/api/bridge/status":
                status, response = 200, {"ok": True}
            else:
                status, response = 404, {"error": "not found"}
            encoded = json.dumps(response).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        env = os.environ.copy()
        env["TRAILWATCH_BRIDGE_TOKEN"] = token
        uplinks = "\n".join([
            "# ignored comment",
            "# BASE ready",
            "# listening... radio OK",
            "# RADIO PROBLEM: radio initialization failed",
            "# RADIO RESTARTED",
            "U,H1,1,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,2,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,3,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,4,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,5,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,6,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H1,7,14.8,121.0,7.5,7,84,00001,DIRECT",
            "U,H2,8,14.8,121.0,7.5,7,84,00001,CHECKPOINT_RELAY,-90,8.5,CP1,-80,125",
            "U,H1,9,14.8,121.0,7.5,7,84,00101,DIRECT",
            "U,n1,10,14.8,121.0,7.5,7,84,00001,DIRECT",
            "",
        ])
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "serial_bridge.py"), "--base-url",
             f"http://127.0.0.1:{port}/api", "--stdin"],
            input=uplinks, text=True, capture_output=True, env=env, timeout=10, check=False,
        )
        downlinks = [line for line in result.stdout.splitlines() if line.startswith("D,")]
        check(result.returncode == 0, "bridge completes against local-only stub HTTP server")
        check(downlinks == ["D,H1,1,ACK", "D,H2,8,ACK", "D,H1,9,SOS_ACK", "D,n1,10,ACK"],
              f"bridge replies to duplicate SOS and preserves received node ID while skipping ordinary duplicate ({downlinks!r}; {result.stderr.strip()})")
        check(token not in result.stdout and token not in result.stderr, "bridge never prints bridge token")
        with lock:
            recorded = list(requests)
        ingest = [(path, body, sent_token) for path, body, sent_token in recorded
                  if path == "/api/bridge/ingest"]
        statuses = [(path, body, sent_token) for path, body, sent_token in recorded
                    if path.startswith("/api/commands/") and path.endswith("/status")]
        component_statuses = [(path, body, sent_token) for path, body, sent_token in recorded
                              if path == "/api/bridge/status"]
        check(len(ingest) == 10 and len(statuses) == 4,
              f"bridge continues after HTTP 400/401/409/422/500; command statuses follow normal and duplicate-SOS D lines ({len(ingest)} ingest, {len(statuses)} statuses, {[r[0] for r in recorded]!r})")
        check(all(sent_token == token for _, _, sent_token in recorded), "bridge sends X-Bridge-Token header on API calls")
        check(len(ingest) >= 1 and isinstance(ingest[0][1], dict)
              and set(ingest[0][1]) == {"uplink", "reception"}, "stub receives exact bridge JSON envelope")
        check(len(statuses) == 4 and all(body == {"status": "SENT_TO_BASE"} for _, body, _ in statuses),
              f"bridge reports SENT_TO_BASE after writing D line ({[r[1] for r in statuses]!r})")
        check(any(body == {"component": "SERIAL_BRIDGE", "state": "ONLINE", "details": "serial bridge started"}
                  for _, body, _ in component_statuses)
              and any(body == {"component": "SERIAL_BRIDGE", "state": "OFFLINE", "details": "serial bridge stopped"}
                      for _, body, _ in component_statuses),
              "stdin bridge posts SERIAL_BRIDGE ONLINE on start and OFFLINE on exit")
        check(any(body == {"component": "BASE_CAMP", "state": "ONLINE", "details": "# BASE ready"}
                  for _, body, _ in component_statuses)
              and any(body == {"component": "BASE_CAMP", "state": "OFFLINE", "details": "# RADIO PROBLEM: radio initialization failed"}
                      for _, body, _ in component_statuses)
              and any(body == {"component": "BASE_CAMP", "state": "ONLINE", "details": "# RADIO RESTARTED"}
                      for _, body, _ in component_statuses),
              "base diagnostics post ONLINE and OFFLINE transitions without forwarding comment lines")
        check(any(isinstance(body, dict) and body.get("reception", {}).get("path_type") == "CHECKPOINT_RELAY"
                  and body["reception"].get("checkpoint_id") == "CP1" for _, body, _ in ingest),
              "bridge sends checkpoint reception metadata on relay line")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def main() -> int:
    test_parser_and_contract()
    test_fake_generator()
    test_serial_timeout_keeps_reader_alive()
    test_serial_partial_line_is_discarded_on_drop()
    test_serial_line_split_across_reads_is_joined()
    test_serial_overlong_line_is_discarded_and_reader_continues()
    test_serial_complete_over_cap_read_is_discarded()
    test_serial_reconnect_after_drop()
    test_serial_reconnect_backoff_and_instant_drop()
    test_ctrl_c_closes_serial_handle()
    test_first_serial_open_failure_does_not_reconnect()
    test_main_ctrl_c_during_backoff_runs_cleanup_once()
    test_http_400_logs_are_rate_limited_and_do_not_downlink()
    test_base_status_reporting()
    test_status_post_is_isolated_and_redacts_token()
    test_bridge_config_and_port_listing()
    test_php_bridge_token_helper()
    test_launcher_first_run_setup()
    test_port_menu_and_noninteractive_modes()
    test_bridge_batch_no_argument_dispatch()
    test_busy_port_cleanup()
    test_launcher_real_port_listing_call_path()
    test_launcher_project_root_resolution()
    test_local_stub_end_to_end()
    print(f"RESULT: {PASS} PASS, {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
