"""Tests for the clock timing model (timeline, lookahead, output offsets).

The clock is driven by a fake timeline and by calls to `_timing_tick(now)` /
`_scheduling_tick(now)` with chosen wall times, so nothing depends on Link,
SuperCollider, MIDI hardware or real time elapsing.
"""
import logging
import threading
import time
import types

import pytest

import renardo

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
        self.quantum = quantum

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


# ===== Fixed tempo changes outside the scheduling queue =====

def test_bpm_change_is_not_scheduled_in_the_queue():
    clock = make_clock()
    clock.bpm = 140.0
    assert len(clock.scheduling_queue) == 0


def test_pending_tempo_applies_to_time_at_after_the_target_beat():
    clock = make_clock()
    clock._current_beat = 1.0
    clock.bpm = 140.0
    target = clock.next_bar()  # 4.0

    target_time = clock.time_at(target)
    assert target_time == pytest.approx(2.0)  # old tempo: 4 beats at 120 bpm
    assert clock.time_at(target + 4.0) == pytest.approx(
        target_time + 4.0 * 60.0 / 140.0
    )
    # Before the target Beat the old tempo still applies
    assert clock.time_at(target - 1.0) == pytest.approx(1.5)


def test_pending_tempo_is_applied_once_on_the_target_tick():
    timeline = FakeTimeline(bpm=120.0)
    clock = make_clock(timeline=timeline)
    clock.bpm = 140.0  # target Beat 4.0, pivot at 2.0 with the old tempo

    def set_tempo_calls():
        return [c for c in timeline.calls if c[0] == "set_tempo"]

    clock._timing_tick(clock.time_at(3.5))
    assert set_tempo_calls() == []

    clock._timing_tick(2.0)  # wall time of the target Beat, old tempo
    assert set_tempo_calls() == [("set_tempo", 140.0, 2.0)]

    clock._timing_tick(2.5)
    assert len(set_tempo_calls()) == 1


def test_last_pending_tempo_change_wins():
    timeline = FakeTimeline(bpm=120.0)
    clock = make_clock(timeline=timeline)
    clock.bpm = 130.0
    clock._current_beat = 2.0
    clock.bpm = 160.0

    clock._timing_tick(2.0)  # target Beat 4.0

    set_tempo_calls = [c for c in timeline.calls if c[0] == "set_tempo"]
    assert set_tempo_calls == [("set_tempo", 160.0, 2.0)]


def test_update_tempo_now_cancels_a_pending_change():
    timeline = FakeTimeline(bpm=120.0)
    clock = make_clock(timeline=timeline)
    clock.bpm = 140.0  # pending at Beat 4.0

    before = time.time()
    clock.update_tempo_now(100.0)
    after = time.time()

    set_tempo_calls = [c for c in timeline.calls if c[0] == "set_tempo"]
    assert len(set_tempo_calls) == 1
    assert set_tempo_calls[0][1] == 100.0
    assert before <= set_tempo_calls[0][2] <= after

    # The cancelled change is never applied later
    clock._timing_tick(after + 0.1)
    assert len([c for c in timeline.calls if c[0] == "set_tempo"]) == 1


def test_tempo_change_notifies_backends_when_applied(monkeypatch):
    clock = make_clock()
    notified = []
    monkeypatch.setattr(clock, "_notify_tempo_change", notified.append)
    clock.bpm = 140.0

    clock._timing_tick(clock.time_at(3.0))
    assert notified == []

    clock._timing_tick(clock.time_at(4.0))
    assert notified == [140.0]

    clock._timing_tick(clock.time_at(5.0))
    assert notified == [140.0]


def test_applied_tempo_is_pushed_to_live_but_not_to_link_directly(monkeypatch):
    """With Link on, the tempo reaches Link through the timeline only."""
    clock = make_clock()
    pushed = []

    class UntouchableLink:
        def __getattr__(self, name):
            pushed.append(("link", name))
            raise AssertionError("Link must not be used directly")

    class FakeProject:
        def __init__(self):
            self.done = threading.Event()

        def change_ableton_bpm(self, bpm):
            pushed.append(("live", bpm))
            self.done.set()

    class FakeSettings:
        def get(self, key, default=None):
            if key == "ableton_backend.ABLETON_BACKEND_ENABLED":
                return True
            return default

    project = FakeProject()
    monkeypatch.setattr(clock_module, "settings", FakeSettings())
    monkeypatch.setattr(
        renardo, "runtime",
        types.SimpleNamespace(ableton_project=project),
        raising=False,
    )
    clock.link = UntouchableLink()
    clock.link_enabled = True

    clock._notify_tempo_change(150.0)

    assert project.done.wait(2.0)
    assert pushed == [("live", 150.0)]


# ===== Ableton Link timeline =====

class FakeLink:
    """Stands for a `link.Link` instance in tests."""

    def __init__(self, peers=0):
        self.enabled = False
        self.startStopSyncEnabled = False
        self.peers = peers
        self.callbacks = {}

    def numPeers(self):
        return self.peers

    def setTempoCallback(self, callback):
        self.callbacks["tempo"] = callback

    def setNumPeersCallback(self, callback):
        self.callbacks["peers"] = callback

    def setStartStopCallback(self, callback):
        self.callbacks["start_stop"] = callback


def make_link_clock(bpm=120.0, peers=0, monkeypatch=None):
    """A clock switched on a fake Link timeline through sync_to_link()."""
    link_timelines = []

    def fake_link_timeline(link, quantum):
        timeline = FakeTimeline(beat0=100.0, time0=time.time(), bpm=bpm)
        timeline.quantum = quantum
        link_timelines.append(timeline)
        return timeline

    fake_link = FakeLink(peers=peers)
    monkeypatch.setattr(clock_module, "LINK_AVAILABLE", True)
    monkeypatch.setattr(
        clock_module, "ableton_link",
        types.SimpleNamespace(Link=lambda bpm: fake_link), raising=False,
    )
    monkeypatch.setattr(clock_module, "LinkTimeline", fake_link_timeline)
    clock = make_clock(bpm=bpm, timeline=FakeTimeline(beat0=0.0,
                                                      time0=time.time() - 3.0,
                                                      bpm=bpm))
    assert clock.sync_to_link() is True
    return clock, fake_link, link_timelines[-1]


def test_enabling_link_requests_the_current_beat_on_the_link_timeline(monkeypatch, caplog):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    with caplog.at_level(logging.INFO):
        clock, fake_link, link_timeline = make_link_clock(
            bpm=120.0, monkeypatch=monkeypatch
        )

    assert fake_link.enabled is True
    assert link_timeline.quantum == clock.bar_length()
    requests = [c for c in link_timeline.calls if c[0] == "request_beat"]
    assert len(requests) == 1
    # Local clock started 3 s ago at 120 bpm: about 6 beats
    assert requests[0][1] == pytest.approx(6.0, abs=0.1)
    # The clock now reads its Beat from the Link timeline
    now = time.time()
    clock._timing_tick(now)
    assert clock.now() == pytest.approx(link_timeline.beat_at(now))
    assert any("Link" in r.message and "->" in r.message
               for r in caplog.records if r.levelno == logging.INFO)


def test_disabling_link_keeps_the_beat_continuous(monkeypatch):
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    link_timeline.set_tempo(133.0, time.time())  # tempo set by another peer

    clock.sync_to_link(enabled=False)

    assert fake_link.enabled is False
    for wall_time in (time.time(), time.time() + 2.0):
        clock._timing_tick(wall_time)
        assert clock.now() == pytest.approx(link_timeline.beat_at(wall_time))
    assert clock.get_bpm() == pytest.approx(133.0)


def test_disable_link_is_the_same_as_sync_to_link_false(monkeypatch):
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    clock.disable_link()
    assert fake_link.enabled is False
    wall_time = time.time() + 1.0
    clock._timing_tick(wall_time)
    assert clock.now() == pytest.approx(link_timeline.beat_at(wall_time))


def test_external_link_tempo_is_adopted_without_pushing_it_back(monkeypatch):
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    link_timeline.calls.clear()

    # Another peer (e.g. Live) changes the tempo: the Link timeline already
    # follows it, then Link calls the tempo callback from its own thread.
    link_timeline.bpm = 97.0
    fake_link.callbacks["tempo"](97.0)

    assert [c for c in link_timeline.calls if c[0] == "set_tempo"] == []
    assert clock._pending_tempo is None
    assert clock.get_bpm() == pytest.approx(97.0)
    assert clock.bpm == pytest.approx(97.0)


def test_fixed_tempo_change_with_link_goes_through_the_link_timeline(monkeypatch):
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    now = time.time()
    clock._timing_tick(now)
    link_timeline.calls.clear()
    clock.bpm = 140.0
    target = clock.next_bar()
    pivot = link_timeline.time_at(target)

    clock._timing_tick(pivot)

    assert [c for c in link_timeline.calls if c[0] == "set_tempo"] == [
        ("set_tempo", 140.0, pivot)
    ]


@pytest.mark.parametrize("attr", ["link_phase_offset", "link_quantum"])
def test_removed_link_attributes_warn_and_have_no_effect(attr, monkeypatch, caplog):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    wall_time = time.time()
    beat_before = link_timeline.beat_at(wall_time)

    with caplog.at_level(logging.WARNING):
        setattr(clock, attr, 2)

    assert any(attr in r.message for r in caplog.records
               if r.levelno == logging.WARNING)
    assert attr not in clock.__dict__
    assert link_timeline.quantum == clock.bar_length()
    clock._timing_tick(wall_time)
    assert clock.now() == pytest.approx(beat_before)


def test_link_status_shows_the_sync_state(monkeypatch, capsys):
    clock, fake_link, link_timeline = make_link_clock(
        peers=2, monkeypatch=monkeypatch
    )
    clock.link_status()
    out = capsys.readouterr().out
    for field in ("Enabled", "Tempo", "Beat", "Phase", "Peers", "Meter",
                  "Lookahead", "midi_offset", "audio_offset"):
        assert field in out
    assert "Phase offset" not in out
    assert "Sync Interval" not in out


# ===== Meter changes and Quantum =====

def test_meter_change_without_link_is_immediate():
    timeline = FakeTimeline(bpm=120.0)
    clock = make_clock(timeline=timeline)
    clock._current_beat = 1.0

    clock.meter = (3, 4)

    assert clock.meter == (3, 4)
    assert clock.next_bar() == 3.0
    assert timeline.calls == []


def link_clock_at_known_beat(monkeypatch):
    clock, fake_link, link_timeline = make_link_clock(monkeypatch=monkeypatch)
    # Anchor the Link timeline on a known beat in the middle of a 4/4 bar
    link_timeline.beat0, link_timeline.time0 = 5.0, 1000.0
    link_timeline.calls.clear()
    clock._timing_tick(1000.0)
    return clock, link_timeline


def test_meter_change_with_link_waits_for_the_next_bar(monkeypatch, caplog):
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock, link_timeline = link_clock_at_known_beat(monkeypatch)

    clock.meter = (3, 4)

    # Nothing happens yet: the old meter still drives next_bar()
    assert link_timeline.calls == []
    assert clock.meter == (4, 4)
    assert clock.next_bar() == 8.0
    assert len(clock.scheduling_queue) == 0

    clock._timing_tick(link_timeline.time_at(7.9))
    assert link_timeline.calls == []

    target_time = link_timeline.time_at(8.0)
    with caplog.at_level(logging.INFO):
        clock._timing_tick(target_time)

    assert [c[0] for c in link_timeline.calls] == ["set_quantum", "request_beat"]
    assert link_timeline.calls[0] == ("set_quantum", 3.0)
    assert link_timeline.calls[1] == ("request_beat", pytest.approx(8.0),
                                      target_time)
    assert clock.meter == (3, 4)
    assert any("jump" in r.message for r in caplog.records
               if r.levelno == logging.INFO)

    clock._timing_tick(target_time + 0.5)
    assert len(link_timeline.calls) == 2


def test_last_meter_change_before_the_bar_wins(monkeypatch):
    clock, link_timeline = link_clock_at_known_beat(monkeypatch)

    clock.meter = (3, 4)
    clock.meter = (7, 8)
    clock._timing_tick(link_timeline.time_at(8.0))

    assert [c for c in link_timeline.calls if c[0] == "set_quantum"] == [
        ("set_quantum", 3.5)
    ]
    assert clock.meter == (7, 8)


def test_disabling_link_applies_a_pending_meter_at_once(monkeypatch):
    clock, link_timeline = link_clock_at_known_beat(monkeypatch)
    clock.meter = (3, 4)

    clock.sync_to_link(enabled=False)

    assert clock.meter == (3, 4)
    clock._timing_tick(link_timeline.time_at(8.0))
    assert [c for c in link_timeline.calls if c[0] == "set_quantum"] == []


# ===== Tempo TimeVar driven through Link =====

def link_clock_with_tempo(monkeypatch, bpm=100.0):
    """A Link clock at a known Beat (5.0 at wall time 1000.0) and tempo."""
    clock, link_timeline = link_clock_at_known_beat(monkeypatch)
    link_timeline.bpm = float(bpm)
    TimeVar.set_clock(clock)
    return clock, link_timeline


def set_tempo_calls(timeline):
    return [c for c in timeline.calls if c[0] == "set_tempo"]


def tick_time(timeline, beat):
    """Wall time of a timing tick just after `beat` (ticks land after it)."""
    return timeline.time_at(beat) + 1e-6


def tick_at_beats(clock, timeline, beats):
    for beat in beats:
        clock._timing_tick(tick_time(timeline, beat))


def test_stepped_tempo_timevar_pushes_exactly_when_the_value_changes(monkeypatch):
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)

    clock.bpm = var([120, 140], 4)  # driver starts at the next bar: Beat 8

    assert len(clock.scheduling_queue) == 0  # never through the queue
    tick_at_beats(clock, link_timeline, [5.5, 6.0, 7.0, 7.999])
    assert set_tempo_calls(link_timeline) == []

    pushes = []
    beat = 8.0
    while beat < 20.0:
        wall_time = tick_time(link_timeline, beat)
        before = len(set_tempo_calls(link_timeline))
        clock._timing_tick(wall_time)
        if len(set_tempo_calls(link_timeline)) > before:
            call = set_tempo_calls(link_timeline)[-1]
            assert call[2] == wall_time  # pivot on the tick of the step
            pushes.append((round(beat, 3), call[1]))
        beat += 0.125

    # One push per step, on the first tick of the step, never in between
    assert pushes == [(8.0, 120.0), (12.0, 140.0), (16.0, 120.0)]
    assert clock.get_bpm() == pytest.approx(120.0)
    assert len(clock.scheduling_queue) == 0


def test_stepped_tempo_is_not_pushed_early_when_blocks_read_it_ahead(monkeypatch):
    """Blocks read Clock.bpm at their Beat, one Lookahead before the real
    Beat (players do `float(Clock.bpm)`); the driver must still push the
    step exactly on its Beat."""
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    tempo = var([120, 140], 4)
    clock.bpm = tempo

    pushes = []
    beat = 8.0
    while beat < 17.0:
        float(tempo.now(beat + 0.5))  # a block computed half a beat ahead
        before = len(set_tempo_calls(link_timeline))
        clock._timing_tick(tick_time(link_timeline, beat))
        if len(set_tempo_calls(link_timeline)) > before:
            pushes.append((beat, set_tempo_calls(link_timeline)[-1][1]))
        beat += 0.125

    assert pushes == [(8.0, 120.0), (12.0, 140.0), (16.0, 120.0)]


def test_tempo_timevar_updated_in_place_is_followed(monkeypatch):
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    tempo = var([120, 140], 4)
    clock.bpm = tempo
    tick_at_beats(clock, link_timeline, [8.0, 9.0])

    tempo.update([90, 95], 4)  # what `var.name = var(...)` does
    tick_at_beats(clock, link_timeline, [9.5])

    assert set_tempo_calls(link_timeline)[-1][1] == 90.0


def test_continuous_tempo_timevar_is_sampled_every_link_tempo_period(monkeypatch):
    from renardo.lib.TimeVar import linvar
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=90.0)
    clock.link_tempo_period = 2

    clock.bpm = linvar([100, 140], 16)  # driver starts at Beat 8

    pushed_beats = []
    beat = 7.0
    while beat < 20.0:
        before = len(set_tempo_calls(link_timeline))
        clock._timing_tick(tick_time(link_timeline, beat))
        if len(set_tempo_calls(link_timeline)) > before:
            pushed_beats.append(round(beat, 3))
        beat += 0.0625

    assert pushed_beats == [8.0, 10.0, 12.0, 14.0, 16.0, 18.0]
    # Each push is the TimeVar value at the Beat of the push
    values = [c[1] for c in set_tempo_calls(link_timeline)]
    assert values == pytest.approx([120.0, 125.0, 130.0, 135.0, 140.0, 135.0])
    assert len(clock.scheduling_queue) == 0


def test_link_tempo_period_is_read_live_and_rejects_non_positive_values(
        monkeypatch, caplog):
    from renardo.lib.TimeVar import linvar
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=90.0)
    assert clock.link_tempo_period == 1

    with caplog.at_level(logging.WARNING):
        clock.link_tempo_period = 0
    assert clock.link_tempo_period == 1
    assert any("link_tempo_period" in r.message for r in caplog.records
               if r.levelno == logging.WARNING)

    def pushed_beats(beats):
        result = []
        for beat in beats:
            before = len(set_tempo_calls(link_timeline))
            clock._timing_tick(tick_time(link_timeline, beat))
            if len(set_tempo_calls(link_timeline)) > before:
                result.append(beat)
        return result

    clock.bpm = linvar([100, 140], 16)
    assert pushed_beats([8.0, 8.5, 9.0]) == [8.0, 9.0]  # every beat

    clock.link_tempo_period = 4
    # Beat 10 was already due with the old period, then every 4 beats
    assert pushed_beats([10.0, 11.0, 12.0, 13.0, 14.0, 15.0]) == [10.0, 14.0]


def test_external_tempo_is_overwritten_while_a_tempo_timevar_is_active(
        monkeypatch, caplog):
    from renardo.lib.TimeVar import var
    monkeypatch.setattr(clock_module.logger, "propagate", True)
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    fake_link = clock.link
    clock.bpm = var([120, 140], 4)
    tick_at_beats(clock, link_timeline, [8.0, 9.0])
    link_timeline.calls.clear()

    # Live changes the tempo: Link already follows it, then calls back from
    # its own thread. Nothing is sent from the callback itself.
    wall_time = link_timeline.time_at(9.5)
    link_timeline.set_tempo(97.0, wall_time)
    link_timeline.calls.clear()
    with caplog.at_level(logging.INFO):
        fake_link.callbacks["tempo"](97.0)
    assert set_tempo_calls(link_timeline) == []
    assert any("overwrit" in r.message for r in caplog.records
               if r.levelno == logging.INFO)

    # The next tick sends the TimeVar value back
    next_tick = wall_time + 0.001
    clock._timing_tick(next_tick)
    assert set_tempo_calls(link_timeline) == [("set_tempo", 120.0, next_tick)]
    assert clock.get_bpm() == pytest.approx(120.0)

    clock._timing_tick(next_tick + 0.001)
    assert len(set_tempo_calls(link_timeline)) == 1


def test_own_tempo_push_echoed_by_link_is_not_treated_as_external(monkeypatch):
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    clock.bpm = var([120, 140], 4)
    tick_at_beats(clock, link_timeline, [8.0])
    link_timeline.calls.clear()

    clock.link.callbacks["tempo"](120.0)  # Link reports our own push
    tick_at_beats(clock, link_timeline, [8.5])
    assert set_tempo_calls(link_timeline) == []


def test_external_tempo_is_adopted_without_a_tempo_timevar(monkeypatch):
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)

    link_timeline.bpm = 97.0
    clock.link.callbacks["tempo"](97.0)
    tick_at_beats(clock, link_timeline, [6.0, 7.0])

    assert set_tempo_calls(link_timeline) == []
    assert clock.get_bpm() == pytest.approx(97.0)


def test_writing_a_number_stops_the_tempo_timevar(monkeypatch):
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    clock.bpm = var([120, 140], 4)
    tick_at_beats(clock, link_timeline, [8.0, 9.0])
    assert set_tempo_calls(link_timeline)[-1][1] == 120.0

    clock.bpm = 120  # fixed change at the next bar (Beat 12)
    link_timeline.calls.clear()
    tick_at_beats(clock, link_timeline, [12.0, 13.0, 16.0, 17.0, 20.0])

    # Only the fixed change, the TimeVar step at Beat 12 is never sent
    assert [c[1] for c in set_tempo_calls(link_timeline)] == [120.0]
    assert clock.bpm == 120

    # An external tempo is adopted again
    link_timeline.bpm = 97.0
    clock.link.callbacks["tempo"](97.0)
    tick_at_beats(clock, link_timeline, [21.0])
    assert [c[1] for c in set_tempo_calls(link_timeline)] == [120.0]


def test_disabling_link_stops_the_driver_and_keeps_the_timevar(monkeypatch):
    from renardo.lib.TimeVar import var
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)
    # disable_link() reads the real wall time: anchor on it
    link_timeline.time0 = time.time()
    tempo = var([120, 140], 4)
    clock.bpm = tempo
    tick_at_beats(clock, link_timeline, [8.0])

    clock.sync_to_link(enabled=False)
    link_timeline.calls.clear()
    tick_at_beats(clock, link_timeline, [12.0, 16.0])

    assert set_tempo_calls(link_timeline) == []
    assert clock.bpm is tempo


def test_link_status_shows_the_tempo_driver(monkeypatch, capsys):
    from renardo.lib.TimeVar import linvar
    clock, link_timeline = link_clock_with_tempo(monkeypatch, bpm=100.0)

    clock.link_status()
    assert "TimeVar tempo driver: inactive" in capsys.readouterr().out

    clock.link_tempo_period = 2
    clock.bpm = linvar([100, 140], 16)
    clock.link_status()
    out = capsys.readouterr().out
    assert "TimeVar tempo driver: active" in out
    assert "continuous" in out
    assert "link_tempo_period=2" in out


@pytest.mark.link
def test_real_link_timeline_round_trip_and_tempo():
    link = pytest.importorskip("link")
    from renardo.lib.TempoClock.timeline import LinkTimeline

    instance = link.Link(120.0)
    instance.enabled = True
    try:
        timeline = LinkTimeline(instance, quantum=4.0)
        timeline.set_tempo(120.0, time.time())

        t = time.time()
        assert abs(timeline.time_at(timeline.beat_at(t)) - t) < 1e-4

        t1 = time.time()
        b1 = timeline.beat_at(t1)
        time.sleep(0.2)
        t2 = time.time()
        b2 = timeline.beat_at(t2)
        rate = (b2 - b1) / (t2 - t1)
        assert rate == pytest.approx(timeline.tempo() / 60.0, rel=0.05)
        # The beat follows the wall clock, not an unrelated time base
        assert timeline.beat_at(time.time()) == pytest.approx(
            b2 + (time.time() - t2) * 2.0, abs=0.01
        )
    finally:
        instance.enabled = False
