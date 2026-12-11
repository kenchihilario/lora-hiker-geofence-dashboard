#!/usr/bin/env python3
"""DEMO-oriented line bridge for the Trailwatch logical JSON API.

The serial line is a local integration contract, not a LoRa packet or firmware
framing specification. The firmware owner must confirm the serial settings.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from collections.abc import Callable, Iterable, Mapping
from typing import TextIO
from urllib.parse import urlsplit


COMMAND_TYPES = frozenset({"ACK", "OFF_TRAIL_ALERT", "SOS_ACK", "STORM_TURN_BACK"})
FLAG_NAMES = ("link_lost", "low_battery", "emergency", "turn_back_received", "test_mode")
OPTIONAL_LINE_FIELDS = (
    ("rssi_dbm", "int", -200, 100),
    ("snr_db", "float", -50, 50),
    ("checkpoint_id", "text", None, None),
    ("checkpoint_rssi_dbm", "int", -200, 100),
    ("relay_hop_delay_ms", "int", 0, 300000),
)
BRIDGE_CONFIG_PATH = Path(__file__).resolve().parents[1] / "data" / "bridge.json"
PORT_PATTERN = re.compile(r"(?:[Cc][Oo][Mm][0-9]+|/dev/tty[^\s]+)")
SERIAL_PENDING_MAX_BYTES = 1024


def validate_port(port: object) -> str:
    if not isinstance(port, str) or not PORT_PATTERN.fullmatch(port):
        raise ValueError("port must look like COM<number> or /dev/tty*")
    return port


def validate_baud(baud: object) -> int:
    if isinstance(baud, bool) or not isinstance(baud, int) or baud <= 0:
        raise ValueError("baud must be a positive integer")
    return baud


def load_bridge_config(path: str | Path = BRIDGE_CONFIG_PATH) -> dict[str, object]:
    """Read and strictly validate the optional local port configuration."""
    config_path = Path(path)
    if not config_path.exists():
        return {}
    try:
        value = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("data/bridge.json is unreadable or contains invalid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("data/bridge.json must contain a JSON object")
    allowed = {"port", "baud", "base_url"}
    if set(value) - allowed:
        raise ValueError("data/bridge.json contains unsupported keys")
    if "port" in value:
        value["port"] = validate_port(value["port"])
    if "baud" in value:
        value["baud"] = validate_baud(value["baud"])
    if "base_url" in value:
        if not isinstance(value["base_url"], str):
            raise ValueError("base_url in data/bridge.json must be a string")
        try:
            validate_base_url(value["base_url"])
        except ValueError as exc:
            raise ValueError(f"invalid base_url in data/bridge.json: {exc}") from exc
    return value


def resolve_bridge_settings(
    file_config: Mapping[str, object],
    cli_port: str | None,
    cli_baud: int | None,
    cli_base_url: str | None,
) -> tuple[str | None, int | None, str | None]:
    port_value = cli_port if cli_port is not None else file_config.get("port")
    baud_value = cli_baud if cli_baud is not None else file_config.get("baud")
    base_url_value = cli_base_url if cli_base_url is not None else file_config.get("base_url")
    port = validate_port(port_value) if port_value is not None else None
    baud = validate_baud(baud_value) if baud_value is not None else None
    if base_url_value is not None:
        if not isinstance(base_url_value, str):
            raise ValueError("base_url must be a string")
        validate_base_url(base_url_value)
    return port, baud, base_url_value  # type: ignore[return-value]


def list_serial_ports() -> int:
    """List locally discoverable serial devices; pyserial is optional."""
    try:
        from serial.tools import list_ports  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("--list-ports requires pyserial; install it in the project environment first") from exc
    for port in list_ports.comports():
        description = (getattr(port, "description", None) or "No description").strip()
        print(f"{port.device} - {description}")
    return 0


def _integer(value: str, label: str, low: int, high: int) -> int:
    if not re.fullmatch(r"-?\d+", value):
        raise ValueError(f"{label} must be an integer")
    number = int(value, 10)
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return number


def _number(value: str, label: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be numeric") from exc
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"{label} must be a finite number from {low} to {high}")
    return number


def parse_uplink_line(line: str) -> dict[str, object] | None:
    """Parse one U line; return None for comments and blank lines."""
    if not isinstance(line, str):
        raise ValueError("line must be text")
    text = line.rstrip("\r\n")
    if not text.strip() or text.lstrip().startswith("#"):
        return None

    fields = text.split(",")
    if len(fields) < 10 or len(fields) > 15:
        raise ValueError("U line must contain 10 to 15 comma-separated fields")
    if fields[0] != "U":
        raise ValueError("line must start with U")

    node_id = fields[1].strip()
    if not node_id or len(node_id) > 16:
        raise ValueError("node_id must contain 1 to 16 characters")
    sequence = _integer(fields[2], "sequence", 0, 65535)
    latitude = _number(fields[3], "latitude", -90, 90)
    longitude = _number(fields[4], "longitude", -180, 180)
    accuracy = _number(fields[5], "accuracy_m", 0, float("inf"))
    satellites = _integer(fields[6], "satellites", 0, 255)
    battery = _integer(fields[7], "battery", 0, 100)

    flags_text = fields[8]
    if not re.fullmatch(r"[01]{5}", flags_text):
        raise ValueError("flags must be exactly five 0/1 characters")
    flags = {name: bit == "1" for name, bit in zip(FLAG_NAMES, flags_text, strict=True)}

    path_type = fields[9]
    if path_type not in {"DIRECT", "CHECKPOINT_RELAY"}:
        raise ValueError("path must be DIRECT or CHECKPOINT_RELAY")

    parsed: dict[str, object] = {
        "node_id": node_id,
        "sequence_number": sequence,
        "latitude": latitude,
        "longitude": longitude,
        "gps_accuracy_m": accuracy,
        "satellite_count": satellites,
        "battery_level": battery,
        "flags": flags,
        "path_type": path_type,
    }
    for offset, (name, kind, low, high) in enumerate(OPTIONAL_LINE_FIELDS, start=10):
        value = fields[offset] if offset < len(fields) else ""
        if value == "":
            continue
        if kind == "int":
            parsed[name] = _integer(value, name, int(low), int(high))
        elif kind == "float":
            parsed[name] = _number(value, name, float(low), float(high))
        else:
            parsed[name] = value.strip()
            if not parsed[name]:
                raise ValueError("checkpoint_id cannot be blank when supplied")

    if path_type == "CHECKPOINT_RELAY":
        if not parsed.get("checkpoint_id") or "checkpoint_rssi_dbm" not in parsed:
            raise ValueError("CHECKPOINT_RELAY requires checkpoint_id and checkpoint_rssi_dbm")
    elif "checkpoint_id" in parsed or "checkpoint_rssi_dbm" in parsed:
        raise ValueError("DIRECT lines cannot include checkpoint relay fields")

    return parsed


def build_ingest_payload(
    uplink: Mapping[str, object], base_id: str = "BASE", now: dt.datetime | None = None
) -> dict[str, object]:
    """Build exactly the bridge ingest envelope accepted by ApiService."""
    stamp = now or dt.datetime.now(dt.timezone.utc)
    if stamp.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    received_at = stamp.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    flags = uplink["flags"]
    if not isinstance(flags, Mapping):
        raise ValueError("flags must be a mapping")

    payload: dict[str, object] = {
        "uplink": {
            "node_id": uplink["node_id"],
            "sequence_number": uplink["sequence_number"],
            "latitude": uplink["latitude"],
            "longitude": uplink["longitude"],
            "gps_accuracy_m": uplink["gps_accuracy_m"],
            "satellite_count": uplink["satellite_count"],
            "battery_level": uplink["battery_level"],
            "flags": {name: bool(flags[name]) for name in FLAG_NAMES},
        },
        "reception": {
            "base_id": base_id,
            "path_type": uplink["path_type"],
            "received_at": received_at,
        },
    }
    reception = payload["reception"]
    assert isinstance(reception, dict)
    for key in ("rssi_dbm", "snr_db", "checkpoint_id", "checkpoint_rssi_dbm", "relay_hop_delay_ms"):
        if key in uplink:
            reception[key] = uplink[key]
    return payload


def format_downlink_line(command: Mapping[str, object]) -> str:
    """Format the immediate ingest command as one newline-terminated D line."""
    node_id = str(command.get("hiker_node_id", ""))
    command_type = str(command.get("command_type", ""))
    sequence = command.get("sequence_number")
    if not node_id or len(node_id) > 16 or any(ch in node_id for ch in ",\r\n"):
        raise ValueError("command hiker_node_id is invalid for a D line")
    if command_type not in COMMAND_TYPES:
        raise ValueError("command_type is not a supported dashboard command")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= 65535:
        raise ValueError("command sequence_number must be an integer from 0 to 65535")
    return f"D,{node_id},{sequence},{command_type}\n"


def validate_base_url(base_url: str) -> tuple[str, int, str]:
    """Return (host, port, API path prefix) after enforcing loopback-only HTTP."""
    try:
        parsed = urlsplit(base_url)
        port = parsed.port or 80
    except ValueError as exc:
        raise ValueError("base-url must be a valid loopback HTTP URL") from exc
    if (
        parsed.scheme.lower() != "http"
        or (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("base-url must use http://127.0.0.1 or http://localhost")
    return parsed.hostname or "127.0.0.1", port, parsed.path.rstrip("/")


def _api_request(
    connection: http.client.HTTPConnection,
    path: str,
    token: str,
    method: str,
    payload: Mapping[str, object] | None = None,
) -> tuple[int, dict[str, object] | None, str]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    headers = {"X-Bridge-Token": token, "Connection": "keep-alive"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    raw = response.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        data = None
    return response.status, data if isinstance(data, dict) else None, raw


def _safe_message(value: object, token: str) -> str:
    message = str(value).replace("\r", " ").replace("\n", " ")
    return message.replace(token, "[redacted]") if token else message


def _http_error_text(data: Mapping[str, object] | None, raw: str, token: str) -> str:
    if data and data.get("error") is not None:
        return _safe_message(data["error"], token)
    return _safe_message(raw[:300] or "empty response", token)


class Http400LogLimiter:
    """Suppress repeated HTTP 400 logs for the same node and sequence."""

    def __init__(
        self,
        window_seconds: float = 60.0,
        max_entries: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0 or max_entries <= 0:
            raise ValueError("HTTP 400 log limits must be positive")
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self.clock = clock
        self.last_logged: dict[tuple[str, int], float] = {}

    def should_log(self, node_id: str, sequence: int) -> bool:
        now = self.clock()
        stale = [key for key, timestamp in self.last_logged.items()
                 if now - timestamp >= self.window_seconds]
        for key in stale:
            del self.last_logged[key]

        key = (node_id, sequence)
        previous = self.last_logged.get(key)
        if previous is not None and now - previous < self.window_seconds:
            return False

        if len(self.last_logged) >= self.max_entries:
            oldest = min(self.last_logged, key=self.last_logged.get)
            del self.last_logged[oldest]
        self.last_logged[key] = now
        return True


DEFAULT_HTTP_400_LOG_LIMITER = Http400LogLimiter()


def base_status_from_line(line: str) -> str | None:
    """Map known base-station diagnostic comments to a radio state."""
    message = line.strip().upper()
    if not message.startswith("#"):
        return None
    message = message[1:].strip()
    if message.startswith("BASE READY") or message.startswith("LISTENING... RADIO OK") or message.startswith("RADIO RESTARTED"):
        return "ONLINE"
    if message.startswith(("RADIO PROBLEM", "RADIO RESTART FAILED", "RADIO NOT READY")):
        return "OFFLINE"
    return None


def _post_component_status(
    host: str,
    port: int,
    api_prefix: str,
    token: str,
    component: str,
    state: str,
    details: str,
    log: TextIO,
) -> bool:
    """Best-effort status post, isolated from the persistent uplink connection."""
    connection: http.client.HTTPConnection | None = None
    try:
        connection = http.client.HTTPConnection(host, port, timeout=1.5)
        status, data, raw = _api_request(
            connection,
            f"{api_prefix}/bridge/status",
            token,
            "POST",
            {"component": component, "state": state, "details": _safe_message(details[:200], token)},
        )
        if 200 <= status < 300 and data and data.get("ok"):
            return True
        error = _http_error_text(data, raw, token)
        print(f"bridge status post failed ({component}): HTTP {status} {error[:120]}", file=log, flush=True)
    except Exception as exc:
        print(f"bridge status post failed ({component}): {_safe_message(exc, token)[:140]}", file=log, flush=True)
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
    return False


class BridgeStatusReporter:
    """Posts component state on transitions and lightweight periodic refreshes."""

    def __init__(self, post: Callable[[str, str, str], object], log: TextIO, clock: Callable[[], float] = time.monotonic):
        self.post = post
        self.log = log
        self.clock = clock
        self.started_at = clock()
        self.last_bridge_post = float("-inf")
        self.last_base_post = float("-inf")
        self.last_base_output = self.started_at
        self.bridge_state: str | None = None
        self.base_state: str | None = None
        self.base_details = ""
        self.silence_reported = False

    def _send(self, component: str, state: str, details: str, now: float) -> None:
        try:
            self.post(component, state, details[:200])
        except Exception:
            print(f"bridge status post failed ({component})", file=self.log, flush=True)
        if component == "SERIAL_BRIDGE":
            self.bridge_state = state
            self.last_bridge_post = now
        else:
            self.base_state = state
            self.base_details = details[:200]
            self.last_base_post = now

    def start(self) -> None:
        now = self.clock()
        self.last_base_output = now
        self._send("SERIAL_BRIDGE", "ONLINE", "serial bridge started", now)

    def observe_line(self, raw_line: str | bytes) -> None:
        now = self.clock()
        if isinstance(raw_line, bytes):
            line = raw_line.decode("utf-8", errors="replace")
        else:
            line = raw_line
        original = line.rstrip("\r\n")[:200]
        self.last_base_output = now
        state = base_status_from_line(original)
        if self.silence_reported:
            self.silence_reported = False
            if state != "OFFLINE":
                self._send("BASE_CAMP", "ONLINE", original or "base output resumed", now)
        if state is not None and (state != self.base_state or now - self.last_base_post >= 5):
            self._send("BASE_CAMP", state, original, now)

    def tick(self) -> None:
        now = self.clock()
        if now - self.last_bridge_post >= 5:
            self._send("SERIAL_BRIDGE", "ONLINE", "serial bridge heartbeat", now)
        if now - self.last_base_output >= 20:
            if not self.silence_reported:
                self.silence_reported = True
                self._send("BASE_CAMP", "OFFLINE", "no output from base for 20 s", now)
        elif self.base_state == "ONLINE" and now - self.last_base_post >= 5:
            self._send("BASE_CAMP", "ONLINE", self.base_details, now)

    def stop(self) -> None:
        self._send("SERIAL_BRIDGE", "OFFLINE", "serial bridge stopped", self.clock())


def _process_line(
    raw_line: str | bytes,
    connection: http.client.HTTPConnection,
    api_prefix: str,
    base_id: str,
    token: str,
    write_downlink: Callable[[str], None],
    log: TextIO,
    http_400_limiter: Http400LogLimiter | None = None,
) -> bool:
    line_started = time.perf_counter()
    if isinstance(raw_line, bytes):
        try:
            line = raw_line.decode("ascii")
        except UnicodeDecodeError:
            if raw_line.strip() and not raw_line.lstrip().startswith(b"#") and not raw_line.startswith(b"U,"):
                print("ignored non-U line", file=log, flush=True)
            else:
                print("rejected line: input is not ASCII", file=log, flush=True)
            return False
    else:
        line = raw_line

    content = line.rstrip("\r\n")
    if not content.strip() or content.lstrip().startswith("#"):
        return False
    if not content.startswith("U,"):
        print("ignored non-U line", file=log, flush=True)
        return False

    try:
        uplink = parse_uplink_line(line)
    except ValueError as exc:
        print(f"rejected line: {_safe_message(exc, token)}", file=log, flush=True)
        return False
    if uplink is None:
        return False

    node_id = str(uplink["node_id"])
    sequence = int(uplink["sequence_number"])
    ingest_status: int | str = "connection-error"
    d_line_ms: str = "n/a (no command)"
    extra = ""
    try:
        payload = build_ingest_payload(uplink, base_id)
        ingest_status, data, raw = _api_request(connection, f"{api_prefix}/bridge/ingest", token, "POST", payload)
    except (OSError, http.client.HTTPException, TimeoutError) as exc:
        connection.close()
        extra = f" error={_safe_message(exc, token)}"
        print(f"node={node_id} seq={sequence} HTTP={ingest_status} D-line-ms={d_line_ms}{extra}", file=log, flush=True)
        return True

    if ingest_status == 400:
        limiter = http_400_limiter or DEFAULT_HTTP_400_LOG_LIMITER
        if limiter.should_log(node_id, sequence):
            body = _safe_message(raw, token)[:300] or "<empty response>"
            print(f"node={node_id} seq={sequence} HTTP=400 body={body}", file=log, flush=True)
        return True
    if not 200 <= ingest_status < 300:
        extra = f" error={_http_error_text(data, raw, token)}"
    elif data is None:
        extra = " error=invalid JSON response"
    else:
        command = data.get("command")
        if isinstance(command, dict):
            try:
                d_line = format_downlink_line(command)
                write_downlink(d_line)
                d_line_ms = f"{(time.perf_counter() - line_started) * 1000:.1f}"
            except (ValueError, OSError, UnicodeError) as exc:
                extra = f" downlink-error={_safe_message(exc, token)}"
                d_line = ""
            if d_line:
                command_id = command.get("id")
                if isinstance(command_id, bool) or not isinstance(command_id, int) or command_id <= 0:
                    extra = " status-error=ingest command has invalid id"
                else:
                    try:
                        status_code, status_data, status_raw = _api_request(
                            connection,
                            f"{api_prefix}/commands/{command_id}/status",
                            token,
                            "POST",
                            {"status": "SENT_TO_BASE"},
                        )
                        if not 200 <= status_code < 300 or not status_data or not status_data.get("ok"):
                            extra += f" status-http={status_code} status-error={_http_error_text(status_data, status_raw, token)}"
                    except (OSError, http.client.HTTPException, TimeoutError) as exc:
                        connection.close()
                        extra += f" status-error={_safe_message(exc, token)}"
        elif data.get("duplicate"):
            d_line_ms = "n/a (duplicate; no command)"

    print(f"node={node_id} seq={sequence} HTTP={ingest_status} D-line-ms={d_line_ms}{extra}", file=log, flush=True)
    return True


def _serial_lines(
    port: str,
    baud: int,
    on_idle: Callable[[], None] | None = None,
    log: TextIO | None = None,
) -> tuple[Iterable[bytes], object]:
    # The firmware owner must confirm this default baud rate before hardware use.
    try:
        import serial  # type: ignore[import-not-found]  # loaded only for --port
    except ImportError as exc:
        raise RuntimeError("--port requires pyserial; install it in the project environment first") from exc
    connection = serial.Serial(port=port, baudrate=baud, timeout=1)

    def lines() -> Iterable[bytes]:
        pending = bytearray()
        discarding_overlong_line = False

        def log_overlong_line() -> None:
            print(
                f"discarded overlong serial line (>{SERIAL_PENDING_MAX_BYTES} bytes)",
                file=log if log is not None else sys.stderr,
                flush=True,
            )

        while True:
            try:
                chunk = connection.readline()
            except OSError:
                if pending:
                    print(
                        f"discarded incomplete serial line on disconnect ({len(pending)} bytes)",
                        file=log if log is not None else sys.stderr,
                        flush=True,
                    )
                    pending.clear()
                raise
            if chunk:
                if discarding_overlong_line:
                    newline = chunk.find(b"\n")
                    if newline < 0:
                        continue
                    chunk = chunk[newline + 1:]
                    discarding_overlong_line = False
                    if not chunk:
                        continue
                while chunk:
                    newline = chunk.find(b"\n")
                    if newline < 0:
                        if len(pending) + len(chunk) > SERIAL_PENDING_MAX_BYTES:
                            log_overlong_line()
                            pending.clear()
                            discarding_overlong_line = True
                        else:
                            pending.extend(chunk)
                        break

                    end = newline + 1
                    if len(pending) + end > SERIAL_PENDING_MAX_BYTES:
                        log_overlong_line()
                        pending.clear()
                    else:
                        pending.extend(chunk[:end])
                        yield bytes(pending)
                        pending.clear()
                    chunk = chunk[end:]
            elif on_idle is not None:
                on_idle()

    return lines(), connection


def _wait_for_reconnect(
    delay_seconds: int,
    status_reporter: BridgeStatusReporter,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    remaining = float(delay_seconds)
    while remaining > 0:
        interval = min(1.0, remaining)
        sleep(interval)
        remaining -= interval
        status_reporter.tick()


def _run_serial_with_reconnect(
    port: str,
    baud: int,
    lines: Iterable[bytes],
    initial_handle: object,
    handle_state: dict[str, object | None],
    process_line: Callable[[bytes], bool],
    status_reporter: BridgeStatusReporter,
    log: TextIO,
    open_reader: Callable[..., tuple[Iterable[bytes], object]] = _serial_lines,
    wait_for_retry: Callable[[int, BridgeStatusReporter], None] | None = None,
) -> None:
    """Keep one serial reader active, reopening after runtime drops only."""
    retry_delay = 1
    waiting_for_valid_line = False
    reconnect_attempt = 0
    active_lines = lines
    active_handle: object | None = initial_handle
    handle_state["handle"] = active_handle
    wait = wait_for_retry or _wait_for_reconnect

    while True:
        try:
            for raw_line in active_lines:
                if process_line(raw_line) and waiting_for_valid_line:
                    waiting_for_valid_line = False
                    retry_delay = 1
            raise OSError("serial reader ended")
        except KeyboardInterrupt:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            print(
                f"serial port dropped ({type(exc).__name__}): {_safe_message(exc, '')}",
                file=log,
                flush=True,
            )
        finally:
            if active_handle is not None:
                try:
                    active_handle.close()  # type: ignore[attr-defined]
                except OSError as exc:
                    print(f"serial close failed: {_safe_message(exc, '')}", file=log, flush=True)
                active_handle = None
                handle_state["handle"] = None

        if waiting_for_valid_line:
            retry_delay = min(retry_delay * 2, 10)

        while True:
            wait(retry_delay, status_reporter)
            reconnect_attempt += 1
            try:
                active_lines, active_handle = open_reader(
                    port, baud, on_idle=status_reporter.tick, log=log
                )
            except (RuntimeError, OSError, ValueError) as exc:
                retry_delay = min(retry_delay * 2, 10)
                print(
                    f"serial reconnect attempt {reconnect_attempt} failed; "
                    f"next attempt in {retry_delay}s: {_safe_message(exc, '')}",
                    file=log,
                    flush=True,
                )
                continue

            handle_state["handle"] = active_handle
            print(
                f"serial reconnect attempt {reconnect_attempt} opened {port}; "
                "waiting for first valid line",
                file=log,
                flush=True,
            )
            waiting_for_valid_line = True
            break


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local-only Trailwatch ASCII line bridge")
    parser.add_argument("--base-url", help="local dashboard API, e.g. http://127.0.0.1:8002/api")
    parser.add_argument("--base-id", default="BASE")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--port", help="serial port such as COM4 (requires pyserial)")
    source.add_argument("--stdin", action="store_true", help="read U lines from stdin; write D lines to stdout")
    parser.add_argument("--baud", type=int, help="serial baud rate (the firmware owner must confirm it)")
    parser.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_ports:
        try:
            return list_serial_ports()
        except RuntimeError as exc:
            print(f"serial bridge refused: {exc}", file=sys.stderr)
            return 2
    try:
        file_config = load_bridge_config(BRIDGE_CONFIG_PATH)
        port_value, baud_value, base_url_value = resolve_bridge_settings(
            file_config, args.port, args.baud, args.base_url
        )
    except (OSError, ValueError) as exc:
        print(f"serial bridge refused: {exc}", file=sys.stderr)
        return 2
    if base_url_value is None:
        print("serial bridge refused: base URL missing; use --base-url or set it in data/bridge.json", file=sys.stderr)
        return 2
    if not args.stdin and port_value is None:
        print("serial bridge refused: port missing; use --port or set it in data/bridge.json (or choose --stdin)", file=sys.stderr)
        return 2
    if not args.stdin and baud_value is None:
        print("serial bridge refused: baud missing; use --baud or set it in data/bridge.json", file=sys.stderr)
        return 2
    try:
        host, port, api_prefix = validate_base_url(base_url_value)
    except ValueError as exc:
        print(f"serial bridge refused: {exc}", file=sys.stderr)
        return 2
    token = os.environ.get("TRAILWATCH_BRIDGE_TOKEN", "")
    if not token:
        print("serial bridge refused: TRAILWATCH_BRIDGE_TOKEN is not set", file=sys.stderr)
        return 2
    if not args.base_id or any(ch in args.base_id for ch in ",\r\n"):
        print("serial bridge refused: --base-id must be a non-empty single field", file=sys.stderr)
        return 2

    serial_handle = None
    serial_handle_state: dict[str, object | None] = {"handle": None}
    status_reporter = BridgeStatusReporter(
        lambda component, state, details: _post_component_status(
            host, port, api_prefix, token, component, state, details, sys.stderr
        ),
        sys.stderr,
    )
    try:
        if args.stdin:
                        
            if hasattr(sys.stdin, "reconfigure"):
                sys.stdin.reconfigure(encoding="utf-8-sig")
            lines: Iterable[str | bytes] = sys.stdin
            write_downlink = lambda text: (sys.stdout.write(text), sys.stdout.flush())
        else:
            try:
                assert port_value is not None and baud_value is not None
                serial_lines, serial_handle = _serial_lines(
                    port_value, baud_value, on_idle=status_reporter.tick, log=sys.stderr
                )
            except (RuntimeError, OSError, ValueError) as exc:
                print(f"serial bridge refused: {_safe_message(exc, token)}", file=sys.stderr)
                return 2
            lines = serial_lines
            serial_handle_state["handle"] = serial_handle

            def write_downlink(text: str) -> None:
                current_handle = serial_handle_state["handle"]
                if current_handle is None:
                    raise OSError("serial port is disconnected")
                current_handle.write(text.encode("ascii"))  # type: ignore[attr-defined]
                current_handle.flush()  # type: ignore[attr-defined]

        connection = http.client.HTTPConnection(host, port, timeout=1.5)
        http_400_limiter = Http400LogLimiter()
        try:
            print("serial bridge ready (local HTTP only)", file=sys.stderr, flush=True)
            status_reporter.start()

            def process_input_line(raw_line: str | bytes) -> bool:
                if isinstance(raw_line, bytes):
                    if not raw_line.endswith(b"\n") and raw_line.strip() and not raw_line.lstrip().startswith(b"#"):
                        print("rejected line: missing newline terminator", file=sys.stderr, flush=True)
                        return False
                elif not raw_line.endswith("\n") and raw_line.strip() and not raw_line.lstrip().startswith("#"):
                    print("rejected line: missing newline terminator", file=sys.stderr, flush=True)
                    return False
                valid_uplink = _process_line(
                    raw_line,
                    connection,
                    api_prefix,
                    args.base_id,
                    token,
                    write_downlink,
                    sys.stderr,
                    http_400_limiter,
                )
                if raw_line.strip():
                    status_reporter.observe_line(raw_line)
                status_reporter.tick()
                return valid_uplink

            if args.stdin:
                for raw_line in lines:
                    process_input_line(raw_line)
            else:
                assert port_value is not None and baud_value is not None
                _run_serial_with_reconnect(
                    port_value,
                    baud_value,
                    lines,
                    serial_handle,
                    serial_handle_state,
                    process_input_line,
                    status_reporter,
                    sys.stderr,
                )
        except KeyboardInterrupt:
            print("serial bridge stopped", file=sys.stderr, flush=True)
        finally:
            status_reporter.stop()
            connection.close()
    except KeyboardInterrupt:
        print("serial bridge stopped", file=sys.stderr, flush=True)
        return 0
    finally:
        current_handle = serial_handle_state["handle"]
        if current_handle is not None:
            current_handle.close()  # type: ignore[attr-defined]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
