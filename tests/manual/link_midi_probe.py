#!/usr/bin/env python3
"""Measure Renardo MIDI note arrival against the Ableton Link beat grid.

The probe joins the Link session as a peer, listens to a MIDI input bus, and
for every note-on compares its arrival time to the nearest position of the
Link beat grid.  It reports the mean offset, the jitter (population standard
deviation) and the min/max offset in milliseconds, optionally checks that a
given MIDI pitch lands on the downbeat, and exits with a success/failure code.

What is measured
----------------
The probe measures the time at which notes *arrive* on the MIDI bus, not the
time at which they are heard.  With ``Clock.midi_offset`` set to 0, a
correctly aligned Renardo should therefore give an offset close to 0 ms; the
internal latency of Ableton Live (MIDI input -> speaker) is not included and
is compensated separately by the ``Clock.midi_offset`` value.  Pass the
configured offset with ``--expected-offset-ms`` so that a non-zero calibration
is not counted as an error.

Timestamping happens in the ``rtmidi`` callback thread and calls
``link.clock().micros()`` as early as possible, so the measurement uncertainty
is on the order of a millisecond.

The probe never modifies the Link session: it creates a Link instance at an
arbitrary tempo, enables it, and only reads session state.  It never calls
``setTempo`` or ``commitSessionState``.

End-to-end procedure (no Ableton Live required)
-----------------------------------------------
1. Start Renardo with SuperCollider.  The web client (code execution
   endpoint) runs the SuperCollider startup patch for you.  In pipe mode the
   CLI can start sclang::

       uv run renardo --sclang --pipe

   Code is executed when a paragraph is followed by a blank line (the
   pipe-mode double newline).  The pipe CLI starts sclang but does not
   evaluate the Renardo SC class, so the runtime waits for SuperCollider; in
   that case start sclang yourself, evaluate the startup patch below, then run
   ``uv run renardo --pipe`` (without ``--sclang``) against it.

2. Make SuperCollider send its MIDI output to the IAC bus.  The SuperCollider
   startup patch is ``Renardo.start(); Renardo.midi();`` (it listens on
   ``/foxdot_midi``); the web client backend runs it automatically.  Evaluate
   it once in sclang, then check the ``Sending Renardo MIDI messages to ...``
   line and make sure the destination is the IAC bus.  To choose the
   destination explicitly::

       MIDIClient.init;
       MIDIClient.destinations.postln;
       Renardo.midi(1);  // index of the IAC bus in MIDIClient.destinations

   The probe itself never changes the system MIDI configuration; on macOS an
   IAC bus is created in Audio MIDI Setup (Window > MIDI Studio > IAC Driver).

3. With SuperCollider's MIDI output routed to IAC as in step 2, execute a
   paragraph that enables Link and plays a reference MIDI player.  The player
   uses the chromatic scale so that the MIDI pitches are exact:
   degree 0 at octave 6 is MIDI 72 and degree 0 at octave 5 is MIDI 60.  With
   ``dur=1`` it plays four notes per bar, the first one higher::

       Clock.sync_to_link()
       d1 >> midi(
           degree=[0, 0, 0, 0],
           oct=[6, 5, 5, 5],
           scale=Scale.chromatic,
           root=0,
           dur=1,
       )

   This produces the MIDI pitches ``[72, 60, 60, 60]``.  (Renardo derives the
   ``midinote`` sent by the SuperCollider MIDI output patch from
   degree/octave/root/scale, so choose degree and octave rather than setting
   ``midinote`` directly.)

4. Run the probe::

       uv run python tests/manual/link_midi_probe.py --port IAC --downbeat-note 72

   Check the exit code: 0 means the mean offset, jitter and downbeat checks
   are all within tolerance, 1 means the measurement failed, and 2 means an
   environment problem (no Link peer or no matching MIDI port).

5. Repeat at several tempos (for example 90, 120 and 160 bpm), including a
   tempo change while playing with ``Clock.bpm = x``, and with a configured
   negative offset::

       Clock.midi_offset = -0.05

   then run the probe with ``--expected-offset-ms -50``.  The offset should
   still be close to 0 ms because the expected calibration is subtracted.

Capture stops after ``--duration`` seconds or on Ctrl-C; in both cases the
partial result is printed and the usual 0/1 exit code is used.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time


PEER_TIMEOUT_S = 10.0
PEER_POLL_INTERVAL_S = 0.1
CAPTURE_POLL_INTERVAL_S = 0.05


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Measure the arrival time of MIDI notes against the Ableton Link "
            "beat grid and exit 0 when the timing is within tolerance."
        ),
    )
    parser.add_argument(
        "--port",
        required=True,
        help=(
            "Case-insensitive substring of the MIDI input port name to listen "
            "to (for example 'IAC')."
        ),
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=30.0,
        metavar="SECONDS",
        help="Measurement duration in seconds (default: 30).",
    )
    parser.add_argument(
        "--quantum",
        type=float,
        default=4.0,
        metavar="BEATS",
        help="Link quantum in beats, normally one bar (default: 4).",
    )
    parser.add_argument(
        "--grid",
        type=float,
        default=1.0,
        metavar="BEATS",
        help=(
            "Grid step in beats; each note is compared to the nearest "
            "multiple of this value (default: 1)."
        ),
    )
    parser.add_argument(
        "--downbeat-note",
        type=int,
        default=None,
        metavar="MIDI_NOTE",
        help=(
            "Optional MIDI pitch expected on the first beat of the bar; other "
            "pitches are expected not to fall on a downbeat."
        ),
    )
    parser.add_argument(
        "--expected-offset-ms",
        type=float,
        default=0.0,
        metavar="MS",
        help=(
            "Configured Clock.midi_offset in milliseconds, subtracted from "
            "every measurement (default: 0)."
        ),
    )
    parser.add_argument(
        "--tolerance-ms",
        type=float,
        default=3.0,
        metavar="MS",
        help="Tolerance on the mean offset in milliseconds (default: 3).",
    )
    parser.add_argument(
        "--jitter-ms",
        type=float,
        default=2.0,
        metavar="MS",
        help="Tolerance on the standard deviation in milliseconds (default: 2).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print only the JSON summary.",
    )
    return parser


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if not args.port.strip():
        parser.error("--port must not be empty")
    if args.duration <= 0:
        parser.error("--duration must be greater than 0")
    if args.quantum <= 0:
        parser.error("--quantum must be greater than 0")
    if args.grid <= 0:
        parser.error("--grid must be greater than 0")
    if args.tolerance_ms < 0:
        parser.error("--tolerance-ms must not be negative")
    if args.jitter_ms < 0:
        parser.error("--jitter-ms must not be negative")


def wait_for_peer(link_api, timeout: float = PEER_TIMEOUT_S) -> bool:
    """Wait until at least one other Link peer is visible."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if link_api.numPeers() > 0:
            return True
        time.sleep(PEER_POLL_INTERVAL_S)
    return link_api.numPeers() > 0


def find_port(midi_in, port_substring: str):
    """Return (index, name) of the first matching input port, or (None, ports)."""
    ports = midi_in.get_ports()
    needle = port_substring.lower()
    for index, name in enumerate(ports):
        if needle in name.lower():
            return index, name
    return None, ports


def make_callback(samples, link_api, quantum: float):
    """Build the minimal rtmidi callback that records note-on timings."""

    def on_midi(event, _data):
        # Read the Link clock as early as possible: this is the measurement.
        t = link_api.clock().micros()
        message = event[0]
        if len(message) < 2:
            return
        status = message[0] & 0xF0
        if status != 0x90:
            return
        note = message[1]
        velocity = message[2] if len(message) > 2 else 0
        if velocity <= 0:
            return
        state = link_api.captureSessionState()
        samples.append(
            (
                note,
                state.beatAtTime(t, quantum),
                state.phaseAtTime(t, quantum),
                state.tempo(),
            )
        )

    return on_midi


def compute_result(samples, args, final_tempo: float) -> dict:
    errors = []
    downbeat_violations = 0

    for note, beat, phase, tempo in samples:
        err_beats = beat - round(beat / args.grid) * args.grid
        if tempo <= 0:
            continue
        errors.append(
            err_beats * 60000.0 / tempo - args.expected_offset_ms
        )

        if args.downbeat_note is not None:
            pos = (round(phase / args.grid) * args.grid) % args.quantum
            on_downbeat = abs(pos) < 1e-9 or abs(pos - args.quantum) < 1e-9
            if (note == args.downbeat_note) != on_downbeat:
                downbeat_violations += 1

    count = len(errors)
    if count:
        mean_ms = statistics.fmean(errors)
        std_ms = statistics.pstdev(errors)
        min_ms = min(errors)
        max_ms = max(errors)
    else:
        mean_ms = None
        std_ms = None
        min_ms = None
        max_ms = None

    passed = (
        count > 0
        and abs(mean_ms) <= args.tolerance_ms
        and std_ms <= args.jitter_ms
        and downbeat_violations == 0
    )

    return {
        "count": count,
        "mean_ms": mean_ms,
        "std_ms": std_ms,
        "min_ms": min_ms,
        "max_ms": max_ms,
        "tempo": final_tempo,
        "quantum": args.quantum,
        "grid": args.grid,
        "expected_offset_ms": args.expected_offset_ms,
        "downbeat_violations": downbeat_violations,
        "passed": passed,
    }


def print_summary(result: dict, args: argparse.Namespace) -> None:
    def fmt(value):
        return "n/a" if value is None else f"{value:+.3f} ms"

    print(
        f"Link probe: {result['tempo']:.3f} bpm, "
        f"quantum={result['quantum']:g}, grid={result['grid']:g}"
    )
    print(f"Notes measured: {result['count']}")
    print(
        f"Mean offset: {fmt(result['mean_ms'])} "
        f"(tolerance {args.tolerance_ms:g} ms)"
    )
    print(
        f"Jitter (population std): {fmt(result['std_ms'])} "
        f"(tolerance {args.jitter_ms:g} ms)"
    )
    print(f"Min offset: {fmt(result['min_ms'])}")
    print(f"Max offset: {fmt(result['max_ms'])}")
    if args.downbeat_note is not None:
        print(
            f"Downbeat note: {args.downbeat_note}, "
            f"violations: {result['downbeat_violations']}"
        )
    print(f"Result: {'PASS' if result['passed'] else 'FAIL'}")
    print(json.dumps(result))


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_args(parser, args)

    try:
        import link as link_api
        import rtmidi
    except ImportError as exc:
        print(
            f"Missing dependency: {exc}. Run `uv sync` in the Renardo "
            "repository first.",
            file=sys.stderr,
        )
        return 2

    status_stream = sys.stderr if args.json else sys.stdout

    link_instance = link_api.Link(120.0)
    link_instance.enabled = True

    midi_in = None
    try:
        try:
            peer_found = wait_for_peer(link_instance)
        except KeyboardInterrupt:
            print(
                "Interrupted while waiting for a Link peer; no measurement "
                "was taken.",
                file=sys.stderr,
            )
            return 2

        if not peer_found:
            print(
                f"No Link peer found after {PEER_TIMEOUT_S:g} s. Start Renardo "
                "with `Clock.sync_to_link()` (or another Link application) "
                "and run the probe again.",
                file=sys.stderr,
            )
            return 2

        midi_in = rtmidi.MidiIn()
        port_index, port_name_or_ports = find_port(midi_in, args.port)
        if port_index is None:
            print(
                f"No MIDI input port matching {args.port!r} was found.",
                file=sys.stderr,
            )
            ports = port_name_or_ports
            if ports:
                print("Available MIDI input ports:", file=sys.stderr)
                for index, name in enumerate(ports):
                    print(f"  [{index}] {name}", file=sys.stderr)
            else:
                print("No MIDI input ports are available.", file=sys.stderr)
            return 2

        samples = []
        midi_in.set_callback(
            make_callback(samples, link_instance, args.quantum)
        )
        midi_in.open_port(port_index)
        print(
            f"Listening on MIDI input port [{port_index}] "
            f"{port_name_or_ports}",
            file=status_stream,
        )

        interrupted = False
        deadline = time.monotonic() + args.duration
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(CAPTURE_POLL_INTERVAL_S, remaining))
        except KeyboardInterrupt:
            interrupted = True

        if interrupted:
            print(
                "Interrupted; showing the partial result.",
                file=sys.stderr,
            )

        state = link_instance.captureSessionState()
        result = compute_result(samples, args, state.tempo())

        if args.json:
            print(json.dumps(result))
        else:
            print_summary(result, args)

        return 0 if result["passed"] else 1
    finally:
        if midi_in is not None:
            try:
                midi_in.close_port()
            except Exception:
                pass
        link_instance.enabled = False


if __name__ == "__main__":
    sys.exit(main())
