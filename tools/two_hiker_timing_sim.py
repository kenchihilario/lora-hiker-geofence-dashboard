#!/usr/bin/env python3
"""Repeatable standard-library timing model for two Trailwatch hikers.

This is a discrete-event approximation, not an RF or hardware simulator.
Importing this module has no side effects; run it as a script to simulate.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import heapq
import argparse
import math
import random
import sys
import time


# Every input is tagged by its evidence source. No value below is hardware-measured.
RUNS_PER_SCENARIO = 10  # ASSUMED: repeatable Monte Carlo deployments per main scenario
SIM_HOURS = 8  # ASSUMED: requested hike horizon
BASE_SEED = 20261212  # ASSUMED: fixed seed base; each config/run gets a derived seed
NODES = ("N1", "N2")
SF = 9  # FROM CODE / locked profile
BW_HZ = 125_000  # FROM CODE / locked profile
CR_INDEX = 1  # FROM CODE: LoRa CR 4/5 uses formula index 1
CRC_ON = 1  # FROM CODE / locked profile
IMPLICIT_HEADER = 0  # FROM CODE: explicit header
LDRO = 0  # CALCULATED: Tsym=4.096 ms, below 16 ms
PREAMBLE_SYMBOLS = 8  # ASSUMED: library default; sketches do not set it
DIRECT_BYTES = 50  # ASSUMED representative direct U payload length
RELAY_BYTES = 72  # ASSUMED representative checkpoint-relayed U length
ACK_BYTES = 10  # ASSUMED representative D,node,seq,ACK length
PHONE_FIX_PERIOD_MS = 5_000  # FROM CODE: GPS/fused location request interval
MIN_GAP_MS = 9_000  # FROM CODE
SEND_JITTER_MS = 1_000  # FROM CODE: random(0, 1001), inclusive outcomes 0..1000
GAP_RANGES_MS = {
    "wide_9_10": (9_000, 10_000),  # FROM CODE
    "wide_9_15": (9_000, 15_000),  # ASSUMED widening comparison
    "wide_9_19": (9_000, 19_000),  # ASSUMED widening comparison
}
RELAY_UP_DELAY_MS = 500  # FROM CODE
RELAY_UP_JITTER_MS = 150  # FROM CODE: random(0,151), inclusive
RELAY_DOWN_DELAY_MS = 150  # FROM CODE
RELAY_DOWN_JITTER_MS = 100  # FROM CODE: random(0,101), inclusive
HIKER_BUSY_CAP_MS = 300  # FROM CODE
BASE_BUSY_CAP_MS = 300  # FROM CODE: Final_Basecamp (1).ino:32
BASE_REPLY_JITTER_MS = 100  # FROM CODE: random(0,100), 0..99 ms after busy wait
LBT_DETECT_MS = 33.0  # ASSUMED rough sync detection after ~8 SF9 symbols
LBT_POLL_MS = 1.0  # ASSUMED loop/register sampling granularity
DIRECT_TIMEOUT_MS = 2_000  # FROM CODE / locked contract
RELAY_TIMEOUT_MS = 4_000  # FROM CODE / locked contract
N1_CHECKPOINT_TOGGLE = False  # FROM USER: OFF means 2 s even if route is relayed
N2_CHECKPOINT_TOGGLE = True  # FROM USER: ON means 4 s even if route is direct
MISSES_TO_LINK_LOST = 3  # FROM CODE / locked contract
HTTP_SOCKET_TIMEOUT_MS = 1_500  # FROM CODE: requests that exceed this produce no reply
HTTP_LOGNORMAL_MEDIAN_MS = 100.0  # ASSUMED center requested by user
HTTP_LOGNORMAL_SIGMA = 0.50  # ASSUMED lognormal spread; sensitivity profiles are fixed values
HTTP_FIXED_MS = (50, 200, 1_000, 1_400)  # ASSUMED requested latency sweeps
DASHBOARD_RECEIPT_DELAY_MS = 500  # ASSUMED bridge/API delay added to each gap's ending receipt
HIKER_REPLY_DEADLINE_MS = 4_500  # ASSUMED: fixed Hiker-side no-reply deadline, independent of phone toggle
MISS_BACKOFF_MAX_MS = {"0_3": 3_000, "0_6": 6_000, "0_9": 9_000}  # ASSUMED selectable ranges
OUTAGE_NODE = "N1"  # ASSUMED representative out-of-range hiker
OUTAGE_START_MS = 30 * 60_000  # ASSUMED outage begins after 30 minutes of normal operation
OUTAGE_DURATION_MS = 30 * 60_000  # USER REQUEST: no uplinks received for 30 minutes
SERIAL_BAUD = 115_200  # FROM CODE
SERIAL_UPLINK_BYTES = 70  # ASSUMED representative base serial line length
SERIAL_BITS_PER_BYTE = 10  # ASSUMED UART start/data/stop framing
SERIAL_D_WRITE_MS = 2.0  # ASSUMED serial D write plus flush overhead
TX_NOTICE_DELAY_MS = 0.0  # ASSUMED Android receives TX line immediately at radio TX-done
NODE_SLOT_OFFSET_MS = {"N1": 0.0, "N2": 4_750.0}  # ASSUMED half of 9.5 s
FIXED_PERIOD_MS = 9_500.0  # ASSUMED requested fixed-period comparison
INITIAL_JITTER_MS = 9_000  # ASSUMED requested 0..9000 ms, added to the 9 s first gap
DEFAULT_SCHEDULES = (
    "current", "schedule7_hiker_0_3", "schedule7_hiker_0_6",
    "schedule7_hiker_0_9", "wide_9_19",
)
SCHEDULES = DEFAULT_SCHEDULES + (
    "D2a", "D2b", "random_initial", "wide_9_10", "wide_9_15",
    "fixed_9500_random_phase", "schedule7_phone_0_6",
)
ROUTES = ("direct_only", "relayed_only", "mixed_N1_direct_N2_relay", "dual_path")
CHANNELS = ("hidden_terminal", "LBT_effective")
CAPTURE_PROBABILITIES = (0.0, 0.5)
MAIN_HTTP_PROFILE = "lognormal_100ms"
HTTP_SWEEP_SCHEDULES = ("current",)  # HTTP sensitivity run on every route/channel/capture
AIRTIME_MS = {
    "HIKER_UP": 328.704,  # CALCULATED Semtech formula, 50 B
    "CHK_UP": 431.104,  # CALCULATED Semtech formula, 72 B
    "BASE_DOWN": 144.384,  # CALCULATED Semtech formula, 10 B
    "CHK_DOWN": 144.384,  # CALCULATED Semtech formula, 10 B
}
FIXED_PHASE_COLLISION_PROBABILITY = 2 * AIRTIME_MS["HIKER_UP"] / FIXED_PERIOD_MS  # CALCULATED for independent uniform phases


def airtime_ms(payload_bytes: int) -> float:
    """Semtech AN1200.13 packet airtime formula for explicit header, CRC on."""
    symbol_s = (1 << SF) / BW_HZ
    numerator = 8 * payload_bytes - 4 * SF + 28 + 16 * CRC_ON - 20 * IMPLICIT_HEADER
    denominator = 4 * (SF - 2 * LDRO)
    payload_symbols = 8 + max(math.ceil(numerator / denominator) * (CR_INDEX + 4), 0)
    return (PREAMBLE_SYMBOLS + 4.25 + payload_symbols) * symbol_s * 1_000


def wilson(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    if trials == 0:
        return 0.0, 0.0
    p = successes / trials
    den = 1 + z * z / trials
    center = (p + z * z / (2 * trials)) / den
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * trials)) / trials) / den
    return max(0.0, center - half), min(1.0, center + half)


def pct(value: float, ci: tuple[float, float] | None = None) -> str:
    if ci is None:
        return f"{value * 100:.2f}%"
    return f"{value * 100:.2f}% [{ci[0] * 100:.2f},{ci[1] * 100:.2f}]"


@dataclass
class Tx:
    start: float
    end: float
    kind: str
    sender: str
    receivers: tuple[str, ...]
    node: str | None = None
    seq: int | None = None
    slot: dict[str, object] | None = None
    alive: bool = True
    collided: bool = False
    tx_id: int = 0


@dataclass
class NodeStats:
    attempts: int = 0
    uplink_collision_cycles: int = 0
    peer_uplink_collision_cycles: int = 0
    downlink_attempts: int = 0
    downlink_collisions: int = 0
    hits: int = 0
    misses: int = 0
    late_successes: int = 0
    link_lost_events: int = 0
    consecutive_misses: int = 0
    link_lost: bool = False
    streaks: Counter = field(default_factory=Counter)
    causes: Counter = field(default_factory=Counter)
    reply_latencies: list[float] = field(default_factory=list)
    late_latencies: list[float] = field(default_factory=list)
    miss_times: list[float] = field(default_factory=list)
    link_lost_times: list[float] = field(default_factory=list)
    successful_uplink_times: list[float] = field(default_factory=list)

    def close_streak(self) -> None:
        if self.consecutive_misses:
            label = "1" if self.consecutive_misses == 1 else "2" if self.consecutive_misses == 2 else "3+"
            self.streaks[label] += 1
            self.consecutive_misses = 0


class Simulation:
    def __init__(self, schedule: str, route: str, channel: str, capture: float,
                 http_profile: str, seed: int, toggles: dict[str, bool],
                 misses_before_backoff: int, outage_node: str | None = None) -> None:
        self.schedule = schedule
        self.route = route
        self.channel = channel
        self.capture = capture
        self.http_profile = http_profile
        self.toggles = toggles.copy()
        self.misses_before_backoff = misses_before_backoff
        self.outage_node = outage_node
        self.rng = random.Random(seed)
        self.horizon = SIM_HOURS * 3_600_000.0
        self.events: list[tuple[float, int, int, str, object]] = []
        self.event_seq = 0
        self.tx_seq = 0
        self.active: list[Tx] = []
        self.nodes = {node: NodeStats() for node in NODES}
        self.hiker_miss_streaks = {node: 0 for node in NODES}
        self.node_generation = {node: 0 for node in NODES}
        self.pending_fix = {node: True for node in NODES}
        self.bridge_queue: list[tuple[str, int, dict[str, object]]] = []
        self.bridge_busy = False
        self.api_seen: set[tuple[str, int]] = set()
        self.successful_uplink_seen: set[tuple[str, int]] = set()
        self.chk_seen_u: set[tuple[str, int]] = set()
        self.chk_pending_u: set[tuple[str, int]] = set()
        self.chk_seen_d: set[tuple[str, int]] = set()
        self.tx_counts = Counter()
        self.first_start: dict[str, float] = {}
        self.first_due: dict[str, float] = {}
        self.hiker_starts: dict[str, list[float]] = {node: [] for node in NODES}
        self.fixed_boot_phase: dict[str, float] = {}
        self.fixed_zone = False
        self.fixed_collision_cycles = 0
        self.fixed_cycles = 0
        self.event_count = 0
        self.ignore_ack_interference = False

    def push(self, at: float, kind: str, payload: object, priority: int = 1) -> None:
        self.event_seq += 1
        heapq.heappush(self.events, (at, priority, self.event_seq, kind, payload))

    def route_for(self, node: str) -> str:
        if self.route == "direct_only":
            return "direct"
        if self.route == "relayed_only":
            return "relay"
        if self.route == "mixed_N1_direct_N2_relay":
            return "direct" if node == "N1" else "relay"
        return "dual"

    def timeout_for(self, node: str) -> float:
        if self.route == "relayed_only":
            return RELAY_TIMEOUT_MS
        return RELAY_TIMEOUT_MS if self.toggles[node] else DIRECT_TIMEOUT_MS

    def schedule7_settings(self) -> tuple[str, int] | None:
        if self.schedule.startswith("schedule7_hiker_"):
            return "hiker", MISS_BACKOFF_MAX_MS[self.schedule.removeprefix("schedule7_hiker_")]
        if self.schedule.startswith("schedule7_phone_"):
            return "phone", MISS_BACKOFF_MAX_MS[self.schedule.removeprefix("schedule7_phone_")]
        return None

    def apply_miss_backoff(self, slot: dict[str, object], max_backoff_ms: int) -> None:
        node = str(slot["node"])
        self.node_generation[node] += 1
        backoff = self.rng.randint(0, max_backoff_ms)
        due = float(slot.get("fallback_due", self.horizon)) + backoff
        self.push(due, "hiker_due", (node, self.node_generation[node]), priority=1)

    def on_hiker_backoff_deadline(self, slot: dict[str, object]) -> None:
        settings = self.schedule7_settings()
        if settings is None or settings[0] != "hiker" or slot.get("hiker_reply_received"):
            return
        node = str(slot["node"])
        self.hiker_miss_streaks[node] += 1
        if self.hiker_miss_streaks[node] >= self.misses_before_backoff:
            self.apply_miss_backoff(slot, settings[1])

    def draw_http(self) -> float:
        if self.http_profile == MAIN_HTTP_PROFILE:
            return self.rng.lognormvariate(math.log(HTTP_LOGNORMAL_MEDIAN_MS), HTTP_LOGNORMAL_SIGMA)
        return float(self.http_profile.removeprefix("fixed_").removesuffix("ms"))

    def initial_time(self, node: str) -> float:
        if self.schedule == "D2a":
            return 9_000.0 + NODE_SLOT_OFFSET_MS[node]
        if self.schedule == "random_initial":
            return 9_000.0 + self.rng.randint(0, INITIAL_JITTER_MS)
        if self.schedule == "fixed_9500_random_phase":
            if node not in self.fixed_boot_phase:
                # Independent reboot phase per board; the per-node slot offset is then applied.
                self.fixed_boot_phase[node] = self.rng.uniform(0, FIXED_PERIOD_MS)
            return (self.fixed_boot_phase[node] + NODE_SLOT_OFFSET_MS[node]) % FIXED_PERIOD_MS
        return 9_000.0

    def draw_gap(self) -> float:
        if self.schedule == "fixed_9500_random_phase":
            return FIXED_PERIOD_MS
        low, high = GAP_RANGES_MS.get(self.schedule, GAP_RANGES_MS["wide_9_10"])
        return float(self.rng.randint(low, high))

    def next_route_receivers(self, node: str) -> tuple[str, ...]:
        route = self.route_for(node)
        return ("BASE",) if route == "direct" else (("CHK",) if route == "relay" else ("BASE", "CHK"))

    def is_outage_uplink(self, tx: Tx) -> bool:
        return (tx.kind == "HIKER_UP" and tx.node == self.outage_node
                and OUTAGE_START_MS <= tx.start < OUTAGE_START_MS + OUTAGE_DURATION_MS)

    def start_tx(self, now: float, kind: str, sender: str, receivers: tuple[str, ...],
                 node: str | None = None, seq: int | None = None,
                 slot: dict[str, object] | None = None) -> Tx:
        duration = AIRTIME_MS[kind]
        self.tx_seq += 1
        tx = Tx(now, now + duration, kind, sender, receivers, node, seq, slot, tx_id=self.tx_seq)
        downlinks = {"BASE_DOWN", "CHK_DOWN"}
        overlaps = [other for other in self.active if other.end > now and other.start < tx.end
                    and not self.is_outage_uplink(other) and not self.is_outage_uplink(tx)
                    and not (self.ignore_ack_interference and (kind in downlinks or other.kind in downlinks))]
        if overlaps:
            group = overlaps + [tx]
            for item in group:
                item.collided = True
            if kind == "HIKER_UP":
                for item in overlaps:
                    if item.kind == "HIKER_UP":
                        assert slot is not None and item.slot is not None
                        slot["peer_ul_collision"] = True
                        item.slot["peer_ul_collision"] = True
            winner = self.rng.choice(group) if self.rng.random() < self.capture else None
            for item in group:
                item.alive = item is winner
        self.active.append(tx)
        self.tx_counts[kind] += 1
        if kind == "HIKER_UP":
            assert node is not None
            self.nodes[node].attempts += 1
            self.pending_fix[node] = False
            self.first_start.setdefault(node, now)
            self.hiker_starts[node].append(now)
            fallback_due = now + self.draw_gap()
            if slot is not None:
                slot["fallback_due"] = fallback_due
                slot["send_generation"] = self.node_generation[node]
            self.push(fallback_due, "hiker_due", (node, self.node_generation[node]), priority=1)
        if kind in ("BASE_DOWN", "CHK_DOWN") and node is not None:
            self.nodes[node].downlink_attempts += 1
        self.push(tx.end, "tx_end", tx, priority=0)
        return tx

    def try_tx(self, now: float, due: float, sender: str, busy_cap: float,
               kind: str, receivers: tuple[str, ...], node: str, seq: int,
               slot: dict[str, object]) -> None:
        own_tx = [tx for tx in self.active if tx.sender == sender and tx.end > now]
        if own_tx:
            self.push(min(tx.end for tx in own_tx), "try_tx", (due, sender, busy_cap, kind, receivers, node, seq, slot))
            return
        if self.channel == "LBT_effective":
            other_active = [tx for tx in self.active if tx.sender != sender and tx.end > now
                            and not self.is_outage_uplink(tx)]
            heard = [tx for tx in other_active if now - tx.start >= LBT_DETECT_MS]
            if heard and now < due + busy_cap:
                # Jump to the next meaningful register poll: packet end or the give-up cap.
                next_poll = min(min(tx.end for tx in heard), due + busy_cap)
                self.push(min(next_poll, due + busy_cap), "try_tx",
                          (due, sender, busy_cap, kind, receivers, node, seq, slot))
                return
            not_yet_detected = [tx for tx in other_active if now - tx.start < LBT_DETECT_MS]
            if not_yet_detected and now < due + busy_cap:
                # Mask 0x06 ignores early SignalDetected; model a later loop sample after sync.
                next_poll = min(min(tx.start + LBT_DETECT_MS + LBT_POLL_MS for tx in not_yet_detected),
                                due + busy_cap)
                self.push(next_poll, "try_tx",
                          (due, sender, busy_cap, kind, receivers, node, seq, slot))
                return
        self.start_tx(now, kind, sender, receivers, node, seq, slot)

    def begin_hiker_uplink(self, now: float, node: str, generation: int) -> None:
        if generation != self.node_generation[node] or not self.pending_fix[node]:
            return
        if self.schedule == "fixed_9500_random_phase" and node not in self.first_due:
            self.first_due[node] = now
        seq = self.nodes[node].attempts & 0xFFFF
        slot: dict[str, object] = {
            "node": node, "seq": seq, "state": "PENDING", "collision_seen": False,
            "downlink_collision_seen": False, "downlink_generated": False,
            "collision_counted": False,
        }
        self.try_tx(now, now, node, HIKER_BUSY_CAP_MS, "HIKER_UP",
                    self.next_route_receivers(node), node, seq, slot)

    def on_hiker_tx_done(self, now: float, tx: Tx) -> None:
        assert tx.slot is not None and tx.node is not None
        slot = tx.slot
        slot["tx_done"] = now
        slot["state"] = "OPEN"  # TX,seq reaches Android at TX-done; reply timer starts now
        slot["deadline"] = now + TX_NOTICE_DELAY_MS + self.timeout_for(tx.node)
        self.push(float(slot["deadline"]), "deadline", slot, priority=2)
        settings = self.schedule7_settings()
        if settings is not None and settings[0] == "hiker":
            slot["hiker_reply_received"] = False
            slot["hiker_backoff_deadline"] = now + HIKER_REPLY_DEADLINE_MS
            self.push(float(slot["hiker_backoff_deadline"]), "hiker_backoff_deadline", slot, priority=2)

    def on_phone_fix(self, now: float, node: str) -> None:
        if now > self.horizon:
            return
        self.pending_fix[node] = True  # newest phone GPS line replaces any pending fix
        self.push(now + PHONE_FIX_PERIOD_MS, "phone_fix", node, priority=3)

    def enqueue_bridge(self, now: float, node: str, seq: int, slot: dict[str, object]) -> None:
        self.bridge_queue.append((node, seq, slot))
        if not self.bridge_busy:
            self.start_bridge_job(now)

    def start_bridge_job(self, now: float) -> None:
        if not self.bridge_queue:
            self.bridge_busy = False
            return
        self.bridge_busy = True
        node, seq, slot = self.bridge_queue.pop(0)
        ingest = self.draw_http()
        if ingest > HTTP_SOCKET_TIMEOUT_MS:
            self.push(now + HTTP_SOCKET_TIMEOUT_MS, "bridge_done", (node, seq, slot), priority=0)
            return
        key = (node, seq)
        duplicate = key in self.api_seen
        if not duplicate:
            self.api_seen.add(key)
            slot["downlink_generated"] = True
            self.push(now + ingest + SERIAL_D_WRITE_MS,
                      "base_down_due", (node, seq, slot), priority=1)
            # The bridge sends command-status after D; it blocks the single reader until both POSTs finish.
            status = min(self.draw_http(), HTTP_SOCKET_TIMEOUT_MS)
            bridge_time = ingest + SERIAL_D_WRITE_MS + status
        else:
            bridge_time = ingest
        self.push(now + bridge_time, "bridge_done", (node, seq, slot), priority=0)

    def receive_base_uplink(self, now: float, node: str, seq: int, slot: dict[str, object]) -> None:
        slot["uplink_reached_base"] = True
        key = (node, seq)
        if key not in self.successful_uplink_seen:
            self.successful_uplink_seen.add(key)
            self.nodes[node].successful_uplink_times.append(now)
        serial_ms = SERIAL_UPLINK_BYTES * SERIAL_BITS_PER_BYTE * 1_000 / SERIAL_BAUD
        self.enqueue_bridge(now + serial_ms, node, seq, slot)

    def receive_checkpoint_uplink(self, now: float, node: str, seq: int,
                                  slot: dict[str, object]) -> None:
        key = (node, seq)
        if key in self.chk_seen_u or key in self.chk_pending_u:
            return
        self.chk_pending_u.add(key)
        delay = RELAY_UP_DELAY_MS + self.rng.randint(0, RELAY_UP_JITTER_MS)
        self.push(now + delay, "checkpoint_u_due", (node, seq, slot), priority=1)

    def on_base_down_due(self, now: float, data: tuple[str, int, dict[str, object]]) -> None:
        node, seq, slot = data
        route = self.route_for(node)
        receivers: list[str] = []
        if route in ("direct", "dual"):
            receivers.append(f"HIKER:{node}")
        if route in ("relay", "dual"):
            receivers.append("CHK")
        if self.channel == "LBT_effective":
            self.wait_base_channel(now, now, tuple(receivers), node, seq, slot)
        else:
            jitter = self.rng.randrange(BASE_REPLY_JITTER_MS)
            self.push(now + jitter, "base_send", (tuple(receivers), node, seq, slot), priority=1)

    def wait_base_channel(self, now: float, due: float, receivers: tuple[str, ...],
                          node: str, seq: int, slot: dict[str, object]) -> None:
        active = [tx for tx in self.active if tx.sender != "BASE" and tx.end > now
                  and not self.is_outage_uplink(tx)]
        heard = [tx for tx in active if now - tx.start >= LBT_DETECT_MS]
        if heard and now < due + BASE_BUSY_CAP_MS:
            self.push(min(min(tx.end for tx in heard), due + BASE_BUSY_CAP_MS),
                      "base_wait", (due, receivers, node, seq, slot), priority=1)
            return
        early = [tx for tx in active if now - tx.start < LBT_DETECT_MS]
        if early and now < due + BASE_BUSY_CAP_MS:
            poll_at = min(min(tx.start + LBT_DETECT_MS + LBT_POLL_MS for tx in early),
                          due + BASE_BUSY_CAP_MS)
            self.push(poll_at, "base_wait", (due, receivers, node, seq, slot), priority=1)
            return
        jitter = self.rng.randrange(BASE_REPLY_JITTER_MS)
        self.push(now + jitter, "base_send", (receivers, node, seq, slot), priority=1)

    def on_hiker_downlink(self, now: float, node: str, seq: int,
                          slot: dict[str, object]) -> None:
        if seq != int(slot["seq"]):
            return
        slot["hiker_reply_received"] = True
        self.hiker_miss_streaks[node] = 0
        st = self.nodes[node]
        latency = now - float(slot.get("tx_done", now))
        state = str(slot.get("state", "PENDING"))
        # LocationTrackingService passes a same-node ACK into HikerSafetyState, which resets its streak.
        st.close_streak()
        st.consecutive_misses = 0
        st.link_lost = False
        if state == "OPEN" and now <= float(slot.get("deadline", -1)):
            slot["state"] = "HIT"
            st.hits += 1
            st.reply_latencies.append(latency)
            if self.schedule == "D2b":
                self.node_generation[node] += 1
                due = now + self.draw_gap() + NODE_SLOT_OFFSET_MS[node]
                self.push(due, "hiker_due", (node, self.node_generation[node]), priority=1)
            return
        if state == "MISSED":
            if not slot.get("late_counted"):
                slot["late_counted"] = True
                st.late_successes += 1
                st.late_latencies.append(latency)
                prior = str(slot.get("miss_cause", "no_reply"))
                st.causes[prior] -= 1
                st.causes["late"] += 1
                slot["miss_cause"] = "late"

    def on_deadline(self, slot: dict[str, object]) -> None:
        if slot.get("state") != "OPEN":
            return
        node = str(slot["node"])
        st = self.nodes[node]
        slot["state"] = "MISSED"
        st.misses += 1
        st.consecutive_misses += 1
        st.miss_times.append(float(slot.get("deadline", 0.0)))
        if slot.get("collision_seen") or slot.get("downlink_collision_seen"):
            cause = "collision"
        elif slot.get("downlink_generated"):
            cause = "late"
        else:
            cause = "no_reply"
        slot["miss_cause"] = cause
        st.causes[cause] += 1
        if st.consecutive_misses >= MISSES_TO_LINK_LOST and not st.link_lost:
            st.link_lost = True
            st.link_lost_events += 1
            st.link_lost_times.append(float(slot.get("deadline", 0.0)))
        settings = self.schedule7_settings()
        if (settings is not None and settings[0] == "phone"
                and st.consecutive_misses >= self.misses_before_backoff):
            self.apply_miss_backoff(slot, settings[1])

    def on_tx_end(self, now: float, tx: Tx) -> None:
        self.active = [item for item in self.active if item.tx_id != tx.tx_id]
        if tx.collided:
            self.tx_counts[f"{tx.kind}_collision"] += 1
            if tx.slot is not None:
                if tx.kind in ("HIKER_UP", "CHK_UP"):
                    tx.slot["collision_seen"] = True
                    if not tx.slot.get("collision_counted"):
                        tx.slot["collision_counted"] = True
                        self.nodes[str(tx.node)].uplink_collision_cycles += 1
                else:
                    tx.slot["downlink_collision_seen"] = True
                    if tx.kind in ("BASE_DOWN", "CHK_DOWN"):
                        self.nodes[str(tx.node)].downlink_collisions += 1
        if tx.kind == "HIKER_UP" and tx.slot is not None and tx.slot.get("peer_ul_collision"):
            if not tx.slot.get("peer_ul_counted"):
                tx.slot["peer_ul_counted"] = True
                self.nodes[str(tx.node)].peer_uplink_collision_cycles += 1
        if tx.kind == "HIKER_UP":
            self.on_hiker_tx_done(now, tx)
        elif tx.kind == "CHK_UP" and tx.node is not None and tx.seq is not None:
            self.chk_seen_u.add((tx.node, tx.seq))
            self.chk_pending_u.discard((tx.node, tx.seq))
        elif tx.kind == "CHK_DOWN" and tx.node is not None and tx.seq is not None:
            self.chk_seen_d.add((tx.node, tx.seq))
        if not tx.alive:
            return
        for receiver in tx.receivers:
            if self.is_outage_uplink(tx):
                continue  # ASSUMED: the selected hiker is inaudible to every receiver during the outage
            if receiver == "BASE" and tx.kind in ("HIKER_UP", "CHK_UP"):
                assert tx.node is not None and tx.seq is not None and tx.slot is not None
                self.receive_base_uplink(now, tx.node, tx.seq, tx.slot)
            elif receiver == "CHK" and tx.kind == "HIKER_UP":
                assert tx.node is not None and tx.seq is not None and tx.slot is not None
                self.receive_checkpoint_uplink(now, tx.node, tx.seq, tx.slot)
            elif receiver == "CHK" and tx.kind == "BASE_DOWN":
                assert tx.node is not None and tx.seq is not None and tx.slot is not None
                key = (tx.node, tx.seq)
                if key not in self.chk_seen_d:
                    delay = RELAY_DOWN_DELAY_MS + self.rng.randint(0, RELAY_DOWN_JITTER_MS)
                    self.push(now + delay, "checkpoint_d_due", (tx.node, tx.seq, tx.slot), priority=1)
            elif receiver.startswith("HIKER:") and tx.kind in ("BASE_DOWN", "CHK_DOWN"):
                assert tx.node is not None and tx.seq is not None and tx.slot is not None
                self.on_hiker_downlink(now, tx.node, tx.seq, tx.slot)

    def finish_fixed_metrics(self) -> None:
        if self.schedule != "fixed_9500_random_phase" or len(self.first_due) != 2:
            return
        first_delta = abs(self.first_due["N1"] - self.first_due["N2"])
        phase_delta = min(first_delta % FIXED_PERIOD_MS, FIXED_PERIOD_MS - (first_delta % FIXED_PERIOD_MS))
        self.fixed_zone = phase_delta < AIRTIME_MS["HIKER_UP"]
        # Use actual TX starts so LBT-induced phase shifts can break (or preserve) lock.
        a_starts, b_starts = self.hiker_starts["N1"], self.hiker_starts["N2"]
        j = 0
        for a in a_starts:
            a_end = a + AIRTIME_MS["HIKER_UP"]
            while j < len(b_starts) and b_starts[j] + AIRTIME_MS["HIKER_UP"] <= a:
                j += 1
            overlaps = j < len(b_starts) and b_starts[j] < a_end and b_starts[j] + AIRTIME_MS["HIKER_UP"] > a
            self.fixed_cycles += 1
            if overlaps:
                self.fixed_collision_cycles += 1

    def run(self) -> dict[str, object]:
        for node in NODES:
            self.push(self.initial_time(node), "hiker_due", (node, 0), priority=1)
            self.push(PHONE_FIX_PERIOD_MS, "phone_fix", node, priority=3)
        while self.events:
            now, _, _, kind, payload = heapq.heappop(self.events)
            if now > self.horizon:
                break
            self.event_count += 1
            if kind == "phone_fix":
                self.on_phone_fix(now, str(payload))
            elif kind == "hiker_due":
                node, generation = payload  # type: ignore[misc]
                self.begin_hiker_uplink(now, node, generation)
            elif kind == "try_tx":
                due, sender, cap, tx_kind, receivers, node, seq, slot = payload  # type: ignore[misc]
                self.try_tx(now, due, sender, cap, tx_kind, receivers, node, seq, slot)
            elif kind == "tx_end":
                self.on_tx_end(now, payload)  # type: ignore[arg-type]
            elif kind == "checkpoint_u_due":
                node, seq, slot = payload  # type: ignore[misc]
                key = (node, seq)
                if key in self.chk_seen_u:
                    continue
                self.try_tx(now, now, "CHK", HIKER_BUSY_CAP_MS, "CHK_UP", ("BASE",), node, seq, slot)
            elif kind == "checkpoint_d_due":
                node, seq, slot = payload  # type: ignore[misc]
                self.try_tx(now, now, "CHK", HIKER_BUSY_CAP_MS, "CHK_DOWN",
                            (f"HIKER:{node}",), node, seq, slot)
            elif kind == "base_down_due":
                self.on_base_down_due(now, payload)  # type: ignore[arg-type]
            elif kind == "base_wait":
                due, receivers, node, seq, slot = payload  # type: ignore[misc]
                self.wait_base_channel(now, due, receivers, node, seq, slot)
            elif kind == "base_send":
                receivers, node, seq, slot = payload  # type: ignore[misc]
                self.start_tx(now, "BASE_DOWN", "BASE", receivers, node, seq, slot)
            elif kind == "bridge_done":
                node, seq, slot = payload  # type: ignore[misc]
                if not slot.get("downlink_generated"):
                    slot["api_failed"] = True
                self.bridge_busy = False
                self.start_bridge_job(now)
            elif kind == "deadline":
                self.on_deadline(payload)  # type: ignore[arg-type]
            elif kind == "hiker_backoff_deadline":
                self.on_hiker_backoff_deadline(payload)  # type: ignore[arg-type]
        for st in self.nodes.values():
            st.close_streak()
        self.finish_fixed_metrics()
        return {
            "nodes": self.nodes,
            "attempts": sum(st.attempts for st in self.nodes.values()),
            "uplink_collision_cycles": sum(st.uplink_collision_cycles for st in self.nodes.values()),
            "peer_uplink_collision_cycles": sum(st.peer_uplink_collision_cycles for st in self.nodes.values()),
            "downlink_attempts": sum(st.downlink_attempts for st in self.nodes.values()),
            "downlink_collisions": sum(st.downlink_collisions for st in self.nodes.values()),
            "link_events": sum(st.link_lost_events for st in self.nodes.values()),
            "node_hours": len(NODES) * SIM_HOURS,
            "fixed_zone": self.fixed_zone,
            "fixed_stuck": self.fixed_zone and self.fixed_collision_cycles / max(1, self.fixed_cycles) >= 0.99,
            "fixed_collision_share": self.fixed_collision_cycles / max(1, self.fixed_cycles),
            "hiker_starts": self.hiker_starts,
            "events": self.event_count,
        }


def run_one(schedule: str, route: str, channel: str, capture: float,
            http_profile: str, seed: int, toggles: dict[str, bool],
            misses_before_backoff: int, ignore_ack_interference: bool = False,
            outage_node: str | None = None) -> dict[str, object]:
    simulation = Simulation(schedule, route, channel, capture, http_profile, seed,
                            toggles, misses_before_backoff, outage_node)
    simulation.ignore_ack_interference = ignore_ack_interference
    return simulation.run()


def quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def aggregate(results: list[dict[str, object]]) -> dict[str, object]:
    by_node = {node: [result["nodes"][node] for result in results] for node in NODES}  # type: ignore[index]
    nodes = [st for values in by_node.values() for st in values]
    attempts = sum(st.attempts for st in nodes)
    ul_collisions = sum(st.uplink_collision_cycles for st in nodes)
    peer_ul_collisions = sum(st.peer_uplink_collision_cycles for st in nodes)
    down_attempts = sum(st.downlink_attempts for st in nodes)
    down_collisions = sum(st.downlink_collisions for st in nodes)
    hits = sum(st.hits for st in nodes)
    misses = sum(st.misses for st in nodes)
    late = sum(st.late_successes for st in nodes)
    link_events = sum(int(r["link_events"]) for r in results)
    node_hours = sum(int(r["node_hours"]) for r in results)
    deploy_nodes = len(nodes)
    p8_count = sum(st.link_lost_events > 0 for st in nodes)
    node_p8_counts = {node: sum(st.link_lost_events > 0 for st in values)
                      for node, values in by_node.items()}
    node_p8_rates = {node: node_p8_counts[node] / len(values) if values else 0.0
                     for node, values in by_node.items()}
    latencies = [v for st in nodes for v in st.reply_latencies]
    late_latencies = [v for st in nodes for v in st.late_latencies]
    uplink_gaps_by_node = {}
    for node, values in by_node.items():
        received = [st.successful_uplink_times for st in values]
        gaps = [b - a for times in received for a, b in zip(times, times[1:])]
        uplink_gaps_by_node[node] = (quantile(gaps, .50), quantile(gaps, .95), max(gaps, default=0.0))
    all_uplink_gaps = [b - a for values in by_node.values() for st in values
                       for a, b in zip(st.successful_uplink_times, st.successful_uplink_times[1:])]
    streaks = Counter()
    causes = Counter()
    for st in nodes:
        streaks.update(st.streaks)
        causes.update(st.causes)
    total_misses = sum(causes.values())
    cause_share = {c: causes[c] / total_misses if total_misses else 0.0
                   for c in ("collision", "late", "no_reply")}
    return {
        "ul_rate": ul_collisions / attempts if attempts else 0.0,
        "ul_ci": wilson(ul_collisions, attempts),
        "peer_ul_rate": peer_ul_collisions / attempts if attempts else 0.0,
        "peer_ul_ci": wilson(peer_ul_collisions, attempts),
        "dl_rate": down_collisions / down_attempts if down_attempts else 0.0,
        "dl_ci": wilson(down_collisions, down_attempts),
        "p50": quantile(latencies, .50), "p95": quantile(latencies, .95),
        "max": max(latencies, default=0.0), "late": late,
        "node_latency": {node: (quantile([v for st in values for v in st.reply_latencies], .50),
                                quantile([v for st in values for v in st.reply_latencies], .95),
                                max((v for st in values for v in st.reply_latencies), default=0.0))
                         for node, values in by_node.items()},
        "late_p50": quantile(late_latencies, .50), "late_p95": quantile(late_latencies, .95),
        "uplink_gap": (quantile(all_uplink_gaps, .50), quantile(all_uplink_gaps, .95),
                       max(all_uplink_gaps, default=0.0)),
        "node_uplink_gap": uplink_gaps_by_node,
        "hits": hits, "misses": misses,
        "link_per_node_hour": link_events / node_hours if node_hours else 0.0,
        "p8": p8_count / deploy_nodes if deploy_nodes else 0.0,
        "p8_ci": wilson(p8_count, deploy_nodes),
        "node_p8": {node: (node_p8_rates[node], wilson(node_p8_counts[node], len(by_node[node])))
                    for node in NODES},
        "node_link_per_hour": {node: sum(st.link_lost_events for st in values) /
                               (len(values) * SIM_HOURS) if values else 0.0
                               for node, values in by_node.items()},
        "streaks": streaks, "cause_share": cause_share,
        "start_zone": sum(bool(r["fixed_zone"]) for r in results) / len(results) if results else 0.0,
        "fixed_stuck": sum(bool(r["fixed_stuck"]) for r in results) / len(results) if results else 0.0,
    }


def run_outage_case(schedule: str, misses_before_backoff: int, runs: int,
                    toggles: dict[str, bool], seed_offset: int) -> list[dict[str, object]]:
    """Run the explicit N1 out-of-range case under one controlled radio profile."""
    return [run_one(schedule, "direct_only", "hidden_terminal", 0.0, MAIN_HTTP_PROFILE,
                    BASE_SEED + seed_offset + i, toggles, misses_before_backoff,
                    outage_node=OUTAGE_NODE) for i in range(runs)]


def dashboard_gap_metrics(results: list[dict[str, object]]) -> dict[str, object]:
    """Summarize received-uplink gaps after adding assumed dashboard receipt delay."""
    by_node: dict[str, list[float]] = {node: [] for node in NODES}
    for result in results:
        for node in NODES:
            times = result["nodes"][node].successful_uplink_times
            by_node[node].extend(b - a + DASHBOARD_RECEIPT_DELAY_MS for a, b in zip(times, times[1:]))
    pooled = by_node["N1"] + by_node["N2"]
    sample_stats = {}
    for label, values in [*( (node, by_node[node]) for node in NODES), ("pooled", pooled)]:
        sample_stats[label] = {
            "count": len(values),
            "over25": sum(value > 25_000 for value in values) / len(values) if values else 0.0,
            "over20": sum(value > 20_000 for value in values) / len(values) if values else 0.0,
            "seconds_above25_per_node_hour": (
                sum(max(0.0, value - 25_000) for value in values) / 1_000 /
                (len(results) * SIM_HOURS * (2 if label == "pooled" else 1))
                if results else 0.0),
        }
    return sample_stats


def outage_summary(results: list[dict[str, object]]) -> tuple[float, float, float, float]:
    """Return pooled outage gap, first-to-third phone miss, and post-outage gap mean/max."""
    outage_end = OUTAGE_START_MS + OUTAGE_DURATION_MS
    outage_gaps: list[float] = []
    first_to_third: list[float] = []
    post_outage_maxima: list[float] = []
    for result in results:
        starts = [at for at in result["hiker_starts"][OUTAGE_NODE]
                  if OUTAGE_START_MS <= at < outage_end]
        outage_gaps.extend(b - a for a, b in zip(starts, starts[1:]))
        stats = result["nodes"][OUTAGE_NODE]
        misses = [at for at in stats.miss_times if OUTAGE_START_MS <= at < outage_end]
        if len(misses) >= 3:
            first_to_third.append(misses[2] - misses[0])
        received = [at for at in stats.successful_uplink_times if at >= outage_end]
        post_outage_maxima.append(max((b - a for a, b in zip(received, received[1:])), default=0.0))
    avg_outage_gap = sum(outage_gaps) / len(outage_gaps) if outage_gaps else 0.0
    avg_miss_span = sum(first_to_third) / len(first_to_third) if first_to_third else 0.0
    avg_post_max = sum(post_outage_maxima) / len(post_outage_maxima) if post_outage_maxima else 0.0
    observed_post_max = max(post_outage_maxima, default=0.0)
    return avg_outage_gap, avg_miss_span, avg_post_max, observed_post_max


def outage_peer_summary(results: list[dict[str, object]]) -> tuple[float, float, float, float, float]:
    """Return N2 link-loss risk/rate and received-gap percentiles during N1's outage."""
    outage_end = OUTAGE_START_MS + OUTAGE_DURATION_MS
    lost_runs = 0
    lost_events = 0
    gaps: list[float] = []
    for result in results:
        stats = result["nodes"]["N2"]
        events = [at for at in stats.link_lost_times if OUTAGE_START_MS <= at < outage_end]
        lost_runs += bool(events)
        lost_events += len(events)
        received = [at for at in stats.successful_uplink_times
                    if OUTAGE_START_MS <= at < outage_end]
        gaps.extend(b - a + DASHBOARD_RECEIPT_DELAY_MS for a, b in zip(received, received[1:]))
    run_count = len(results)
    node_hours = run_count * OUTAGE_DURATION_MS / 3_600_000.0
    return (lost_runs / run_count if run_count else 0.0,
            lost_events / node_hours if node_hours else 0.0,
            quantile(gaps, .50), quantile(gaps, .95), max(gaps, default=0.0))


def parse_csv_selection(value: str, allowed: tuple[str, ...], option: str,
                        aliases: dict[str, str] | None = None) -> list[str]:
    selected: list[str] = []
    alias_map = aliases or {}
    for raw in value.split(","):
        item = raw.strip()
        item = alias_map.get(item.lower(), item)
        if item not in allowed:
            raise argparse.ArgumentTypeError(f"{option}: unknown value {raw!r}; choose from {', '.join(allowed)}")
        if item not in selected:
            selected.append(item)
    return selected


def parse_toggles(value: str) -> dict[str, bool]:
    toggles = {"N1": N1_CHECKPOINT_TOGGLE, "N2": N2_CHECKPOINT_TOGGLE}
    seen: set[str] = set()
    for item in value.split(","):
        if "=" not in item:
            raise argparse.ArgumentTypeError("--toggles format is N1=OFF,N2=ON")
        node, state = (part.strip().upper() for part in item.split("=", 1))
        if node not in NODES or node in seen or state not in {"ON", "OFF"}:
            raise argparse.ArgumentTypeError("--toggles needs each node once with ON or OFF")
        toggles[node] = state == "ON"
        seen.add(node)
    if seen != set(NODES):
        raise argparse.ArgumentTypeError("--toggles must specify both N1 and N2")
    return toggles


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=10, metavar="N", help="runs per configuration (default: 10)")
    parser.add_argument("--tiered-runs", action="store_true",
                        help="use 200 runs for current/Hiker-trigger schedule7 on direct and mixed, 50 elsewhere")
    parser.add_argument("--hours", type=float, default=8.0, metavar="H", help="simulated hours per run (default: 8)")
    parser.add_argument("--only", metavar="SCHEDULE", help="one schedule or comma-separated schedule names")
    parser.add_argument("--route", metavar="ROUTE", help="route or comma-separated routes: direct, relayed, mixed, dual")
    parser.add_argument("--channel", metavar="CHANNEL", help="channel or comma-separated channels: hidden-terminal, LBT-effective")
    parser.add_argument("--toggles", default="N1=OFF,N2=ON", metavar="N1=OFF,N2=ON",
                        help="phone checkpoint-use toggle per node; relayed_only always uses 4 s")
    parser.add_argument("--misses-before-backoff", type=int, choices=(1, 2), default=1,
                        help="apply Schedule 7 backoff after this many consecutive misses (default: 1)")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.hours <= 0:
        parser.error("--hours must be greater than 0")
    try:
        args.toggles = parse_toggles(args.toggles)
        args.schedules = (parse_csv_selection(args.only, SCHEDULES, "--only")
                          if args.only else list(DEFAULT_SCHEDULES))
        route_aliases = {
            "direct": "direct_only", "direct_only": "direct_only",
            "relayed": "relayed_only", "relayed_only": "relayed_only",
            "mixed": "mixed_N1_direct_N2_relay", "mixed_n1_direct_n2_relay": "mixed_N1_direct_N2_relay",
            "dual": "dual_path", "dual_path": "dual_path",
        }
        channel_aliases = {
            "hidden-terminal": "hidden_terminal", "hidden_terminal": "hidden_terminal",
            "lbt-effective": "LBT_effective", "lbt_effective": "LBT_effective",
        }
        args.routes = (parse_csv_selection(args.route, ROUTES, "--route", route_aliases)
                       if args.route else list(ROUTES))
        args.channels = (parse_csv_selection(args.channel, CHANNELS, "--channel", channel_aliases)
                         if args.channel else list(CHANNELS))
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    if args.tiered_runs and args.runs != 10:
        parser.error("--tiered-runs cannot be combined with --runs")
    return args


def main() -> int:
    global RUNS_PER_SCENARIO, SIM_HOURS
    args = parse_args()
    RUNS_PER_SCENARIO = args.runs
    SIM_HOURS = args.hours
    selected_schedules = args.schedules
    selected_routes = args.routes
    selected_channels = args.channels
    filtered_run = bool(args.only or args.route or args.channel)
    started = time.perf_counter()
    configs: dict[tuple[str, str, str, float, str], list[dict[str, object]]] = {}
    run_counts: dict[tuple[str, str, str, float, str], int] = {}
    config_index = 0
    for schedule in selected_schedules:
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    config_index += 1
                    key = (schedule, route, channel, capture, MAIN_HTTP_PROFILE)
                    if args.tiered_runs:
                        n_runs = 200 if (schedule == "current" or schedule.startswith("schedule7_hiker_")) and route in ("direct_only", "mixed_N1_direct_N2_relay") else 50
                    else:
                        n_runs = RUNS_PER_SCENARIO
                    run_counts[key] = n_runs
                    configs[key] = [run_one(*key[:3], capture, key[4],
                                            BASE_SEED + config_index * 10_000 + i,
                                            args.toggles, args.misses_before_backoff)
                                    for i in range(n_runs)]
    # HTTP sensitivity is run on the current schedule across route/channel/capture dimensions.
    for route in selected_routes:
        for channel in selected_channels:
            for capture in CAPTURE_PROBABILITIES:
                for profile in (() if filtered_run else ("fixed_50ms", "fixed_200ms", "fixed_1000ms", "fixed_1400ms")):
                    config_index += 1
                    key = ("current", route, channel, capture, profile)
                    n_runs = run_counts.get(("current", route, channel, capture, MAIN_HTTP_PROFILE), RUNS_PER_SCENARIO)
                    configs[key] = [run_one(key[0], key[1], key[2], capture, profile,
                                            BASE_SEED + config_index * 10_000 + i,
                                            args.toggles, args.misses_before_backoff)
                                    for i in range(n_runs)]

    # Out-of-range analysis uses a controlled direct/hidden/capture-off profile.
    outage_runs = 200 if args.tiered_runs else RUNS_PER_SCENARIO
    outage_configs: dict[tuple[str, int], list[dict[str, object]]] = {}
    outage_index = 0
    outage_cases = [("current", 1)]
    outage_cases.extend((schedule, args.misses_before_backoff)
                        for schedule in ("schedule7_hiker_0_6", "schedule7_hiker_0_9")
                        if schedule in selected_schedules)
    # When this invocation requests a single miss threshold, the caller can rerun for the other.
    for schedule, threshold in outage_cases:
        key = (schedule, threshold)
        if key in outage_configs:
            continue
        outage_index += 1
        outage_configs[key] = run_outage_case(
            schedule, threshold, outage_runs, args.toggles, 90_000_000 + outage_index * 10_000)

    print("Trailwatch two-hiker timing simulation — approximate, Python standard library")
    total_runs = sum(len(values) for values in configs.values())
    print(f"runs/config={'tiered 200/50' if args.tiered_runs else RUNS_PER_SCENARIO}; total simulations={total_runs}; "
          f"horizon={SIM_HOURS} h; fixed seed base={BASE_SEED}; configs={len(configs)}")
    print(f"airtime formula: Tsym={1000*(1<<SF)/BW_HZ:.3f} ms; direct {airtime_ms(DIRECT_BYTES):.3f} ms; "
          f"relayed {airtime_ms(RELAY_BYTES):.3f} ms; ACK {airtime_ms(ACK_BYTES):.3f} ms")
    print(f"reply timers: toggles N1={'ON' if args.toggles['N1'] else 'OFF'}, N2={'ON' if args.toggles['N2'] else 'OFF'}; "
          "relayed_only uses 4 s for both; phone timers start at Hiker TX-done")
    print(f"Schedule 7 Hiker deadline={HIKER_REPLY_DEADLINE_MS} ms (ASSUMED); "
          f"backoff after {args.misses_before_backoff} consecutive miss(es)")
    print("Wilson 95% intervals shown for collision rates and >=1 LINK LOST deployment risk")
    print("\nMAIN RESULTS — lognormal HTTP with 100 ms median; rates per hiker cycle / per RF downlink TX")
    print("schedule | route | channel | capture | N | all-RF UL collision% [CI] | hiker-peer UL collision% [CI] | downlink collision% [CI] | "
          "reply p50/p95/max ms ALL | N1 p50/p95/max | N2 p50/p95/max | good-uplink gap p50/p95/max ms | late | LINK LOST/node-h | P8 N1 [CI] | P8 N2 [CI]")
    for schedule in selected_schedules:
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    m = aggregate(configs[(schedule, route, channel, capture, MAIN_HTTP_PROFILE)])
                    n1, n2 = m["node_latency"]["N1"], m["node_latency"]["N2"]
                    p8n1, p8n2 = m["node_p8"]["N1"], m["node_p8"]["N2"]
                    key = (schedule, route, channel, capture, MAIN_HTTP_PROFILE)
                    print(f"{schedule} | {route} | {channel} | {capture:.1f} | {run_counts[key]} | {pct(m['ul_rate'], m['ul_ci'])} | "
                          f"{pct(m['peer_ul_rate'], m['peer_ul_ci'])} | "
                          f"{pct(m['dl_rate'], m['dl_ci'])} | {m['p50']:.0f}/{m['p95']:.0f}/{m['max']:.0f} | "
                          f"{n1[0]:.0f}/{n1[1]:.0f}/{n1[2]:.0f} | {n2[0]:.0f}/{n2[1]:.0f}/{n2[2]:.0f} | "
                          f"{m['uplink_gap'][0]:.0f}/{m['uplink_gap'][1]:.0f}/{m['uplink_gap'][2]:.0f} | "
                          f"{m['late']} | {m['link_per_node_hour']:.3f} | "
                          f"{pct(p8n1[0], p8n1[1])} | {pct(p8n2[0], p8n2[1])}")

    print("\nSUCCESSFULLY RECEIVED UPLINK GAP DISTRIBUTION — normal runs; compare maximum with dashboard 25 s threshold")
    print("schedule | route | channel | capture | pooled p50/p95/max ms | N1 p50/p95/max ms | N2 p50/p95/max ms")
    for schedule in selected_schedules:
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    m = aggregate(configs[(schedule, route, channel, capture, MAIN_HTTP_PROFILE)])
                    n1gap, n2gap = m["node_uplink_gap"]["N1"], m["node_uplink_gap"]["N2"]
                    print(f"{schedule} | {route} | {channel} | {capture:.1f} | "
                          f"{m['uplink_gap'][0]:.0f}/{m['uplink_gap'][1]:.0f}/{m['uplink_gap'][2]:.0f} | "
                          f"{n1gap[0]:.0f}/{n1gap[1]:.0f}/{n1gap[2]:.0f} | "
                          f"{n2gap[0]:.0f}/{n2gap[1]:.0f}/{n2gap[2]:.0f}")

    print(f"\nDASHBOARD-ADJUSTED RECEIVED-GAP THRESHOLDS — add {DASHBOARD_RECEIPT_DELAY_MS} ms to each gap end (ASSUMED)")
    print("schedule | misses-before-backoff | route | channel | capture | N | gap samples | N1 >25% | N2 >25% | pooled >25% | N1 >20% | N2 >20% | pooled >20% | >25 s/node-hour pooled")
    for schedule in selected_schedules:
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    key = (schedule, route, channel, capture, MAIN_HTTP_PROFILE)
                    metrics = dashboard_gap_metrics(configs[key])
                    n1m, n2m, pooledm = metrics["N1"], metrics["N2"], metrics["pooled"]
                    print(f"{schedule} | {args.misses_before_backoff} | {route} | {channel} | {capture:.1f} | "
                          f"{run_counts[key]} | {pooledm['count']} | {100*n1m['over25']:.2f}% | "
                          f"{100*n2m['over25']:.2f}% | {100*pooledm['over25']:.2f}% | "
                          f"{100*n1m['over20']:.2f}% | {100*n2m['over20']:.2f}% | "
                          f"{100*pooledm['over20']:.2f}% | "
                          f"{pooledm['seconds_above25_per_node_hour']:.3f}")

    print("\nOUT-OF-RANGE N1 — direct_only, hidden_terminal, capture=0; outage from 30 to 60 simulated minutes")
    print("schedule | miss backoff threshold | N | avg attempted-uplink gap during outage ms | first-to-third phone miss ms | avg longest successful-uplink gap after outage ms | worst observed gap ms")
    for (schedule, threshold), results in outage_configs.items():
        avg_gap, miss_span, avg_post_max, worst_post_max = outage_summary(results)
        print(f"{schedule} | {threshold} | {len(results)} | {avg_gap:.0f} | {miss_span:.0f} | {avg_post_max:.0f} | {worst_post_max:.0f}")
    print("N2 during N1 outage | schedule | miss backoff threshold | N | P(run with LINK LOST) | LINK LOST/node-hour | received-gap p50/p95/max ms (500 ms delay added)")
    for (schedule, threshold), results in outage_configs.items():
        lost_risk, lost_rate, gap50, gap95, gapmax = outage_peer_summary(results)
        print(f"N2 | {schedule} | {threshold} | {len(results)} | {100*lost_risk:.2f}% | "
              f"{lost_rate:.3f} | {gap50:.0f}/{gap95:.0f}/{gapmax:.0f}")

    if not filtered_run:
        print("\nHTTP SWEEP — current schedule; values are sensitivity runs, all route/channel/capture combinations pooled")
        print("channel | capture | HTTP profile | UL collision% | DL collision% | reply p50/p95/max ms | late | LINK LOST/node-h | >=1/8h risk")
        for channel in selected_channels:
            for capture in CAPTURE_PROBABILITIES:
                for profile in (MAIN_HTTP_PROFILE, "fixed_50ms", "fixed_200ms", "fixed_1000ms", "fixed_1400ms"):
                    rows = [r for (sch, _route, ch, pc, hp), values in configs.items()
                            if sch == "current" and ch == channel and pc == capture and hp == profile for r in values]
                    if not rows:
                        continue
                    m = aggregate(rows)
                    label = "lognormal(100 ms median)" if profile == MAIN_HTTP_PROFILE else profile.removeprefix("fixed_")
                    print(f"{channel} | {capture:.1f} | {label} | {pct(m['ul_rate'])} | {pct(m['dl_rate'])} | "
                          f"{m['p50']:.0f}/{m['p95']:.0f}/{m['max']:.0f} | {m['late']} | "
                          f"{m['link_per_node_hour']:.3f} | {pct(m['p8'])}")

    print("\nMISS STREAKS AND CAUSES — 1/2/3+ streak runs; collision/late/no-reply share of tracker misses")
    print("schedule | route | channel | capture | N | streaks 1/2/3+ | causes collision/late/no-reply %")
    for schedule in selected_schedules:
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    rows = [r for (sch, rt, ch, pc, hp), values in configs.items()
                            if sch == schedule and rt == route and ch == channel and pc == capture
                            and hp == MAIN_HTTP_PROFILE for r in values]
                    m = aggregate(rows)
                    st, causes = m["streaks"], m["cause_share"]
                    key = (schedule, route, channel, capture, MAIN_HTTP_PROFILE)
                    print(f"{schedule} | {route} | {channel} | {capture:.1f} | {run_counts[key]} | "
                          f"{st['1']}/{st['2']}/{st['3+']} | "
                          f"{100*causes['collision']:.1f}/{100*causes['late']:.1f}/{100*causes['no_reply']:.1f}")

    fixed_key = "fixed_9500_random_phase"
    if fixed_key in selected_schedules:
        print("\nFIXED 9500 ms PERIOD — independent random boot phase per board plus 4750 ms N2 offset")
        print("route | channel | capture | start-zone count/N [95% Wilson] | stuck count/N [95% Wilson]")
        for route in selected_routes:
            for channel in selected_channels:
                for capture in CAPTURE_PROBABILITIES:
                    results = configs[(fixed_key, route, channel, capture, MAIN_HTTP_PROFILE)]
                    zone_count = sum(bool(r["fixed_zone"]) for r in results)
                    stuck_count = sum(bool(r["fixed_stuck"]) for r in results)
                    zone_ci = wilson(zone_count, len(results))
                    stuck_ci = wilson(stuck_count, len(results))
                    print(f"{route} | {channel} | {capture:.1f} | {zone_count}/{len(results)} "
                          f"[{100*zone_ci[0]:.2f},{100*zone_ci[1]:.2f}] | {stuck_count}/{len(results)} "
                          f"[{100*stuck_ci[0]:.2f},{100*stuck_ci[1]:.2f}]")

    if not filtered_run and "current" in selected_schedules and {"D2a", "random_initial"}.issubset(selected_schedules):
        print("\nROUGH-MODEL CROSS-CHECK — direct-only, hidden terminal, capture 0, lognormal HTTP")
        print("schedule | all-RF collision/cycle [95% CI] | hiker-peer collision/cycle [95% CI] | "
              "LINK LOST/node-h | user's rough estimate: 7%, 3.4/h")
        for schedule in ("current", "D2a", "random_initial"):
            m = aggregate(configs[(schedule, "direct_only", "hidden_terminal", 0.0, MAIN_HTTP_PROFILE)])
            print(f"{schedule} | {pct(m['ul_rate'], m['ul_ci'])} | {pct(m['peer_ul_rate'], m['peer_ul_ci'])} | "
                  f"{m['link_per_node_hour']:.3f}")
        diagnostic = [run_one("current", "direct_only", "hidden_terminal", 0.0,
                              MAIN_HTTP_PROFILE, BASE_SEED + 10_000 + i,
                              args.toggles, args.misses_before_backoff, True)
                      for i in range(run_counts.get(("current", "direct_only", "hidden_terminal", 0.0, MAIN_HTTP_PROFILE), RUNS_PER_SCENARIO))]
        diag = aggregate(diagnostic)
        print(f"current counterfactual (ACK transmissions excluded from collision interaction) | "
              f"peer={pct(diag['peer_ul_rate'], diag['peer_ul_ci'])} | "
              f"LINK LOST/node-h={diag['link_per_node_hour']:.3f}")
    print(f"\nRESULT: {len(configs)} main configurations x {total_runs} main fixed-seed runs + "
          f"{sum(len(v) for v in outage_configs.values())} out-of-range runs; "
          f"elapsed {time.perf_counter() - started:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
