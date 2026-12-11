## Tempo Clock design

Clock management for scheduling notes and functions. Anything 'callable', such as a function
or instance with a `__call__` method, can be scheduled. An instance of `TempoClock` called
`Clock` is created when Renardo starts; `Player` instances use it to schedule musical events.

The clock holds a queue of event blocks (`QueueBlock`), each containing queue items (`QueueObj`)
that wrap the object or function to call. A block has a Beat: the musical position, counted in
quarter notes, for which its contents are computed.

### Timeline

The clock never converts a Beat to seconds (or the reverse) by itself: it delegates every
conversion to its current timeline (`timeline.py`). A timeline exposes:

- `beat_at(wall_time)`: the Beat reached at that moment;
- `time_at(beat)`: the moment that Beat is reached, i.e. its **Sounding time** (when it is heard);
- `tempo()`, `set_tempo(bpm, at_wall_time)` (the Beat stays continuous at the pivot);
- `set_quantum(quantum)` and `request_beat(beat, at_wall_time)`.

All times are wall-clock times (`time.time()`, seconds since the epoch), the base of the OSC
timestamps sent to SuperCollider. `LocalTimeline` is used when Ableton Link is off, `LinkTimeline`
when it is on. The clock exposes `Clock.time_at(beat)` (alias `Clock.get_time_at_beat(beat)`),
`Clock.now()`, `Clock.get_bpm()` and `Clock.bar_length()`.

Two threads drive the clock. The timing thread reads the current Beat from the timeline every
millisecond (`_timing_tick(now)`) and applies pending tempo and meter changes. The scheduling
thread (`_scheduling_tick(now)`) runs the blocks that are due, each in a worker thread. Tests call
both tick methods directly with a fake time.

### Lookahead

`Clock.lookahead` (seconds, 0.25 by default) is how far ahead of its Beat a block is computed:
a block of Beat `B` runs as soon as `time.time() >= Clock.time_at(B) - Clock.lookahead`. It is only
a safety margin against processing delays and does not move the events in time. Increase it if
events are computed too late (a rate-limited warning reports the OSC messages dropped because
their timestamp was already past):

    Clock.lookahead = 0.5

`Clock.latency` is an alias of `Clock.lookahead`; `Clock.set_latency(0|1|2)` selects the presets
0.25 / 0.5 / 0.75 s, and `Clock.get_latency()` returns the lookahead converted to beats.

While a block runs, `Clock.now()` returns the Beat of the block, not the real Beat, so that
`TimeVar`s, player counters and other code evaluated for Beat `B` see `B`. Outside a block it
returns the real Beat. A non-player callable scheduled with `Clock.schedule` therefore runs one
lookahead before its Beat; tempo and meter changes do not go through the queue.

### Event timestamps

Events are timestamped from the Beat grid, not from the moment Python processes them: the time
of a block is `Clock.time_at(block.beat)`, and `Player.get_timestamp(beat)` returns
`Clock.time_at(beat)`. Immediate events (outside a block) use `Clock.osc_message_time()`, that is
`time.time() + Clock.lookahead`. Delays inside an event (`delay`, PGroup durations) are added in
seconds to this base timestamp.

### Output offsets

The physical latency of each backend is compensated by an **Output offset** in seconds, positive
(later) or negative (earlier), independent of the tempo. The clock and the players only handle
Sounding times; the SuperCollider backend adds the offset when it builds a bundle:

- `Clock.midi_offset`: MIDI events sent through sclang (`MidiInstrumentProxy` / `MidiOut`,
  `ReaperInstrumentProxy`, `AbletonInstrument`). `Clock.midi_nudge` is an alias.
- `Clock.audio_offset`: audio bundles sent to scsynth.

Default values come from the settings of the machine, group `core`, keys `MIDI_OUTPUT_OFFSET` and
`AUDIO_OUTPUT_OFFSET`. Writing `Clock.midi_offset = x` only changes the current session. A warning
is logged when an offset is more negative than `-(Clock.lookahead - 0.02)`, because events of
that backend may then be sent late. The sclang template sets `midiout.latency = 0`, so a MIDI
note leaves SuperCollider at its bundle time.

`Clock.scheduling_nudge` is deprecated: writing it logs a warning and sets both offsets to its
opposite.

### Ableton Link

`Clock.sync_to_link()` enables Link and `Clock.sync_to_link(enabled=False)` disables it without
any Beat jump. `Clock.link_status()` prints tempo, Beat, phase / quantum, peers, meter, lookahead,
output offsets and the tempo TimeVar driver.

- The Renardo Beat is the Link beat, with no offset. The Link **Quantum** is `Clock.bar_length()`,
  so a Renardo bar starts where the Link phase is 0: on Live's downbeat when Live's Global
  Quantization is one bar and its meter is the same (Link transmits neither the meter nor the
  quantum).
- Link works in host time (`link.clock().micros()`, a monotonic clock in microseconds).
  `LinkTimeline` is the only place where wall time and host time are converted; it measures the
  difference between both clocks and refreshes it at most once per second.
- Enabling Link pushes the Renardo tempo to the session and requests the current Beat, so the
  numbering stays close to what it was (bounded jump).
- A Link tempo set by a peer (e.g. Live) is followed directly by the timeline.

### Tempo and meter

To change the tempo, set `Clock.bpm = val`. The change happens at the start of the next bar;
until then `Clock.time_at` already uses the new tempo for beats after the change, so events
computed during the lookahead are timestamped correctly. `Clock.update_tempo_now(bpm)` changes
the tempo at once.

A `TimeVar` can be used as a tempo. With Link, a stepped TimeVar (`var`) sends each new value to
Link on its beat; a continuous one (`linvar` and its subclasses) is sampled every
`Clock.link_tempo_period` beats (1 by default). While it is active it wins over tempo changes made
by other peers. Writing a number in `Clock.bpm` stops it.

To change the time signature, set `Clock.meter` to a tuple, for 3/4 time:

    Clock.meter = (3,4)

Without Link the change is immediate. With Link it is applied at the start of the next bar: the
quantum becomes the new `bar_length()` and the Beat is requested again, with a possible one-time
jump. `Clock.next_bar()` uses `bar_length()`, so it is correct for meters such as 6/8.

### Scheduling

To stop the clock from scheduling further events, use `Clock.clear()` (shortcut `Ctrl+.`). Non-player
objects are scheduled with `Clock.schedule(func, beat, args, kwargs)`. By default `beat` is the next
bar, but `Clock.now() + n` or `Clock.next_bar() + n` schedules a function at a specific Beat;
`Clock.future(n, func)` schedules it `n` beats from now.

### Measurement probe

`tests/manual/link_midi_probe.py` joins the Link session as a peer, listens to a MIDI input port
(the IAC bus on macOS) and measures, for each received note-on, its offset to the Link beat grid:
mean, jitter, min and max in milliseconds, plus an optional downbeat check. It measures the arrival
time of the notes on the MIDI bus (without the internal latency of the receiving application) and
exits with 0 when the timing is within tolerance. Its docstring describes the end-to-end procedure:

    uv run python tests/manual/link_midi_probe.py --port IAC --downbeat-note 72
