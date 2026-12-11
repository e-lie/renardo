"""Beat <-> wall time mapping for the TempoClock.

The clock never converts a Beat to seconds (or the reverse) by itself: it
delegates every conversion to its current timeline.

`LocalTimeline` is the implementation used when Ableton Link is off.
`LinkTimeline` exposes the same interface on top of an Ableton Link session.

All times are wall-clock times (`time.time()`, seconds since the epoch).
`time_at(beat)` returns the **Sounding time** of that Beat, i.e. the moment
where the Beat is heard, before any Output offset is applied.
"""
from __future__ import absolute_import, division, print_function

import time


class LocalTimeline(object):
    """Beat <-> wall time mapping for a local clock (Ableton Link off).

    The mapping is stored as a list of tempo segments
    `(start_time, start_beat, bpm)`. Changing the tempo at a future time only
    appends a segment, so the Beat stays continuous and events scheduled in
    the lookahead window are already timestamped with the new tempo.
    """

    def __init__(self, beat0=0.0, time0=None, bpm=120.0):
        if time0 is None:
            time0 = time.time()
        # (wall_time, beat, bpm) anchors, sorted by wall time
        self._segments = [(float(time0), float(beat0), float(bpm))]

    # ===== Internal helpers =====

    def _segment_at_time(self, wall_time):
        """Returns the tempo segment in effect at `wall_time`."""
        segment = self._segments[0]
        for candidate in self._segments:
            if candidate[0] <= wall_time:
                segment = candidate
            else:
                break
        return segment

    # ===== Timeline interface =====

    def beat_at(self, wall_time):
        """Returns the Beat reached at `wall_time`."""
        time0, beat0, bpm = self._segment_at_time(wall_time)
        return beat0 + (wall_time - time0) * bpm / 60.0

    def time_at(self, beat):
        """Returns the wall time (Sounding time) at which `beat` is reached."""
        segments = self._segments
        for index, (time0, beat0, bpm) in enumerate(segments):
            if index + 1 < len(segments):
                next_beat = segments[index + 1][1]
                if beat < next_beat:
                    return time0 + (beat - beat0) * 60.0 / bpm
            else:
                return time0 + (beat - beat0) * 60.0 / bpm
        # Unreachable with a non-empty segment list
        time0, beat0, bpm = segments[-1]
        return time0 + (beat - beat0) * 60.0 / bpm

    def tempo(self):
        """Returns the tempo in beats per minute in effect now."""
        return self._segment_at_time(time.time())[2]

    def set_tempo(self, bpm, at_wall_time):
        """Changes the tempo at `at_wall_time`, keeping the Beat continuous."""
        pivot_beat = self.beat_at(at_wall_time)
        # Drop any segment that starts at or after the pivot: they are
        # replaced by the new one.
        self._segments = [
            segment for segment in self._segments if segment[0] < at_wall_time
        ]
        self._segments.append((float(at_wall_time), pivot_beat, float(bpm)))

    def set_quantum(self, quantum):
        """Changes the quantum in beats. No effect without Link."""
        return

    def request_beat(self, beat, at_wall_time, bpm=None):
        """Anchors `beat` to `at_wall_time`.

        The anchor replaces the whole mapping, which is what makes it possible
        to jump to a new Beat value (Link alignment, `Clock.set_time`, ...).
        If `bpm` is omitted the tempo in effect at `at_wall_time` is kept.
        """
        if bpm is None:
            bpm = self._segment_at_time(at_wall_time)[2]
        self._segments = [(float(at_wall_time), float(beat), float(bpm))]


class LinkTimeline(object):
    """Beat <-> wall time mapping read from an Ableton Link session.

    The Renardo Beat is the Link beat, with no offset, and a bar starts where
    the Link phase is 0 for the current Quantum.

    Link works in host time (`link.clock().micros()`, a monotonic clock in
    microseconds) while Renardo works in wall time (`time.time()`, seconds).
    This class is the only place where both are converted: a wall time is
    never passed to Link directly.
    """

    # Re-measure the wall/host clock offset at most this often (seconds):
    # the wall clock can be adjusted by NTP.
    CLOCK_OFFSET_REFRESH = 1.0

    def __init__(self, link, quantum=4.0):
        self.link = link
        self.quantum = float(quantum)
        # (wall_minus_host seconds, wall time of the measure), replaced as a
        # whole so concurrent readers always see a consistent pair.
        self._clock_offset = None
        self._resync_clock_offset()

    # ===== Clock conversion =====

    def _resync_clock_offset(self):
        """Measures `wall time - host time` by sampling both clocks."""
        t1 = time.time()
        host_micros = self.link.clock().micros()
        t2 = time.time()
        wall_minus_host = (t1 + t2) / 2.0 - host_micros / 1e6
        self._clock_offset = (wall_minus_host, t2)

    def _wall_minus_host(self):
        wall_minus_host, measured_at = self._clock_offset
        if time.time() - measured_at > self.CLOCK_OFFSET_REFRESH:
            self._resync_clock_offset()
            wall_minus_host = self._clock_offset[0]
        return wall_minus_host

    def _host(self, wall_time):
        """Wall time (seconds) -> Link host time (integer microseconds)."""
        return int(round((wall_time - self._wall_minus_host()) * 1e6))

    def _wall(self, host_micros):
        """Link host time (microseconds) -> wall time (seconds)."""
        return host_micros / 1e6 + self._wall_minus_host()

    def _session(self):
        # Application thread version (never the audio thread one)
        return self.link.captureSessionState()

    # ===== Timeline interface =====

    def beat_at(self, wall_time):
        """Returns the Link beat reached at `wall_time`."""
        return self._session().beatAtTime(self._host(wall_time), self.quantum)

    def time_at(self, beat):
        """Returns the wall time (Sounding time) at which `beat` is reached."""
        return self._wall(self._session().timeAtBeat(beat, self.quantum))

    def tempo(self):
        """Returns the tempo of the Link session in beats per minute."""
        return self._session().tempo()

    def set_tempo(self, bpm, at_wall_time):
        """Changes the session tempo, keeping the Beat continuous at the pivot."""
        session = self._session()
        session.setTempo(float(bpm), self._host(at_wall_time))
        self.link.commitSessionState(session)

    def set_quantum(self, quantum):
        """Changes the Quantum (beats) used to read the session."""
        self.quantum = float(quantum)

    def request_beat(self, beat, at_wall_time, bpm=None):
        """Asks Link to map `beat` to `at_wall_time`.

        Without peers the mapping is exact; with peers Link keeps the phase
        for the Quantum and moves the Beat by less than one Quantum. `bpm` is
        accepted for interface compatibility and ignored: the tempo belongs to
        the Link session.
        """
        session = self._session()
        session.requestBeatAtTime(
            float(beat), self._host(at_wall_time), self.quantum
        )
        self.link.commitSessionState(session)
