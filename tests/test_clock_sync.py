"""Tests for the clock timing model (timeline, lookahead, output offsets).

The clock is driven by a fake timeline and by calls to `_timing_tick(now)` /
`_scheduling_tick(now)` with chosen wall times, so nothing depends on Link,
SuperCollider, MIDI hardware or real time elapsing.
"""
import logging
import time

import pytest

from renardo.lib.TempoClock.clock import TempoClock
import renardo.lib.TempoClock.clock as clock_module
from renardo.lib.TimeVar import TimeVar
from renardo.sc_backend.server_manager import ServerManager


class FakeTimeline:
    """Minimal timeline with a fixed tempo and call recording."""

    def __init__(self, beat0=0.0, time0=0.0, bpm=120.0):
        self.beat0 = float(beat0)
        self.time0 = float(time0)
        self.bpm = float(bpm)
        self.calls = []

    def beat_at(self, wall_time):
        return self.beat0 + (wall_time - self.time0) * self.bpm / 60.0

    def time_at(self, beat):
        return self.time0 + (beat - self.beat0) * 60.0 / self.bpm

    def tempo(self):
        return self.bpm

    def set_tempo(self, bpm, at_wall_time):
        self.calls.append(("set_tempo", bpm, at_wall_time))
        self.beat0 = self.beat_at(at_wall_time)
        self.time0 = at_wall_time
        self.bpm = float(bpm)

    def set_quantum(self, quantum):
        self.calls.append(("set_quantum", quantum))

    def request_beat(self, beat, at_wall_time, bpm=None):
        self.calls.append(("request_beat", beat, at_wall_time))
        self.beat0 = float(beat)
        self.time0 = float(at_wall_time)


class FakeServer:
    def __init__(self):
        self.midi_offset = None
        self.audio_offset = None
        self.sent = []

    def sendOSC(self, message):
        self.sent.append(message)

    def set_midi_offset(self, value):
        self.midi_offset = value

    def set_audio_offset(self, value):
        self.audio_offset = value


def make_clock(meter=(4, 4), bpm=120.0, timeline=None):
    if timeline is None:
        timeline = FakeTimeline(bpm=bpm)
    clock = TempoClock(bpm=bpm, meter=meter, timeline=timeline,
                       run_blocks_inline=True)
    clock.server = FakeServer()
    return clock


def schedule_and_get_block(clock, func, beat):
    clock.schedule(func, beat)
    return clock.scheduling_queue.data[-1]


# ===== Lookahead and block execution =====

def test_block_is_pulled_one_lookahead_before_its_beat():
    clock = make_clock()
    calls = []
    block = schedule_and_get_block(clock, lambda: calls.append("ran"), 4.0)

    beat = 4.0
    sounding_time = clock.time_at(beat)
    clock._timing_tick(0.0)

    clock._scheduling_tick(sounding_time - clock.lookahead - 0.001)
    assert calls == []
    assert block in clock.scheduling_queue.data

    clock._scheduling_tick(sounding_time - clock.lookahead)
    assert calls == ["ran"]


def test_block_time_is_always_the_sounding_time_of_its_beat():
    for execute_ahead, now in ((True, None), (False, None)):
        clock = make_clock()
        block = schedule_and_get_block(clock, lambda: None, 8.0)
        sounding_time = clock.time_at(8.0)
        if execute_ahead:
            now = sounding_time - clock.lookahead
        else:
            now = sounding_time + 1.5  # late execution
        clock._timing_tick(now)
        clock._scheduling_tick(now)
        assert block.time == sounding_time


def test_now_returns_block_beat_while_executing_and_real_beat_outside():
    clock = make_clock()
    clock.lookahead = 0.5  # 1 beat at 120 bpm
    TimeVar.set_clock(clock)
    seen = {}
    # var([0, 10], 1): value 10 on odd beats, 0 on even beats
    tempo_pattern = TimeVar([0, 10], 1)

    def probe():
        seen["now"] = clock.now()
        seen["value"] = tempo_pattern.now()

    schedule_and_get_block(clock, probe, 2.0)

    # The block runs one beat before its beat (lookahead 0.5 s at 120 bpm)
    now = clock.time_at(2.0) - clock.lookahead
    clock._timing_tick(now)
    assert clock.now() < 2.0  # real beat outside a block
    clock._scheduling_tick(now)

    assert seen["now"] == 2.0
    assert seen["value"] == 10.0  # value at beat 2, not at the real beat
    assert TimeVar([0, 10], 1).now(1.0) == 0.0  # what the real beat would give
    assert clock.now() < 2.0     # cleared after the block


# ===== next_bar =====

@pytest.mark.parametrize("meter,beat,expected", [
    ((4, 4), 1.0, 4.0),
    ((3, 4), 1.0, 3.0),
    ((6, 8), 1.0, 3.0),  # bar_length() == 3, not meter[0] == 6
])
def test_next_bar_uses_bar_length(meter, beat, expected):
    clock = make_clock(meter=meter)
    clock._current_beat = beat
    assert clock.next_bar() == expected


# ===== Lookahead / latency aliases =====

def test_lookahead_and_latency_are_aliases():
    clock = make_clock()
    assert clock.lookahead == 0.25
    clock.latency = 0.4
    assert clock.lookahead == 0.4
    assert clock.latency == 0.4
    clock.set_latency(1)
    assert clock.lookahead == 0.5


# ===== Output offsets =====

def test_midi_bundles_use_midi_offset_and_zero_nudge():
    server = ServerManager("127.0.0.1", 57110, 57120)
    server.set_midi_offset(-0.12)
    timestamp = 100.0
    packet = {"midinote": 60, "amp": 0.5, "sus": 1.0, "channel": 0}
    for synthdef in ("MidiInstrumentProxy", "ReaperInstrumentProxy",
                     "AbletonInstrument"):
        bundle = server.get_bundle(synthdef, packet, timestamp)
        assert bundle.timetag == pytest.approx(timestamp - 0.12)
        inner = bundle.values()[0]
        assert inner.values()[-1] == 0  # nudge field sent to sclang


class FakeFxList:
    order = [[], [], []]


class FakeSynthDef:
    name = "fake"
    bus_name = "bus"


def test_audio_bundles_use_audio_offset():
    server = ServerManager("127.0.0.1", 57110, 57120)
    server.set_audio_offset(0.08)
    server.synthdefs = {"fake": FakeSynthDef()}
    server.fxlist = FakeFxList()
    server.node = 1000
    server.bus = 4
    server.max_busses = 100
    server.num_input_busses = 2
    server.num_output_busses = 2
    packet = {"sus": 1.0, "amp": 0.5, "freq": 440.0}
    bundle = server.get_bundle("fake", packet, 200.0)
    assert bundle.timetag == pytest.approx(200.08)


def test_midi_nudge_is_an_alias_of_midi_offset():
    clock = make_clock()
    clock.midi_nudge = 0.05
    assert clock.midi_offset == 0.05
    assert clock.midi_nudge == 0.05
    assert clock.server.midi_offset == 0.05

    clock.midi_offset = -0.02
    assert clock.midi_nudge == -0.02


def test_scheduling_nudge_is_deprecated_and_sets_both_offsets(caplog, monkeypatch):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock = make_clock()
    with caplog.at_level(logging.WARNING):
        clock.scheduling_nudge = 0.1
    assert clock.midi_offset == -0.1
    assert clock.audio_offset == -0.1
    assert clock.scheduling_nudge == 0.1
    assert any("scheduling_nudge" in record.message for record in caplog.records)


def test_warning_when_offset_exceeds_lookahead(caplog, monkeypatch):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock = make_clock()
    assert clock.lookahead == 0.25
    with caplog.at_level(logging.WARNING):
        clock.midi_offset = -0.3
    assert any("lookahead" in record.message for record in caplog.records)


def test_dropped_message_warning_is_rate_limited(caplog, monkeypatch):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock = make_clock()
    with caplog.at_level(logging.WARNING):
        clock._last_dropped_warning = time.time()
        clock._report_dropped_osc_message()
        clock._report_dropped_osc_message()
        assert not caplog.records

        clock._last_dropped_warning = time.time() - 6
        clock._report_dropped_osc_message()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "dropped" in warnings[0].message
