from __future__ import absolute_import, division, print_function

import time
from traceback import format_exc as error_stack

import sys
import threading

from .scheduling_queue import SchedulingQueue, SoloPlayer, History, ScheduleError, Wrapper
from .timeline import LocalTimeline, LinkTimeline
from .point_in_time_registry import registry
from .point_in_time import (
    PointInTime, NumericOperation, PointInTimeOperation,
    PersistentPointInTime, RecurringPointInTime, Schedulable
)
from . import osc_trigger
from .osc_trigger import OscTrigger, trig

from renardo.lib.Player import Player
from renardo.lib.TimeVar import TimeVar, linvar
from renardo.sc_backend.Midi import MidiIn, MIDIDeviceNotFound
from renardo.sc_backend import TempoClient, ServerManager
from renardo.settings_manager import settings
from renardo.logger import get_logger

# Ableton Link support (optional dependency)
try:
    import link as ableton_link
    LINK_AVAILABLE = True
except ImportError:
    LINK_AVAILABLE = False

logger = get_logger('lib.TempoClock.clock')

# Tempo differences below this value (bpm) are not worth a push to Link and
# identify the echo of our own push in the Link tempo callback.
TEMPO_EPSILON = 0.01


class TempoDriver(object):
    """State of a tempo TimeVar driving the Link session tempo.

    A continuous TimeVar (`linvar` and its subclasses `expvar`, `sinvar`,
    `xvar`, `yvar`) is sampled every `Clock.link_tempo_period` beats; any
    other TimeVar is stepped: its value is sent as soon as it changes.
    """

    def __init__(self, timevar, start_beat):
        self.timevar = timevar
        # A TimeVar only moves its position forward. Blocks evaluate
        # `Clock.bpm` at their Beat, one Lookahead before the real Beat
        # (players read `float(Clock.bpm)`), which would make the driver see
        # the next step early. The driver evaluates its own copy instead.
        self._evaluated = timevar.independent_copy()
        self.continuous = isinstance(timevar, linvar)
        self.start_beat = float(start_beat)
        self.last_value = None       # last value sent to Link
        self.next_push_beat = None   # continuous only
        # Set by the Link tempo callback (another peer changed the tempo),
        # handled by the next timing tick.
        self.force_push = False

    def value_at(self, beat):
        """Value of the tempo TimeVar at the real `beat`."""
        source = self.timevar
        evaluated = self._evaluated
        if evaluated.values is not source.values or evaluated.dur is not source.dur:
            # Updated in place (e.g. `var.name = var(...)`)
            evaluated = self._evaluated = source.independent_copy()
        return float(evaluated.now(beat))

    @property
    def kind(self):
        return "continuous" if self.continuous else "stepped"


class TempoClock(object):

    @property
    def osc_trig_addr(self):
        """Bind address of the OSC server used by `trig()` / OscTrigger."""
        return osc_trigger.get_addr()

    @osc_trig_addr.setter
    def osc_trig_addr(self, value):
        osc_trigger.configure(addr=value)

    @property
    def osc_trig_port(self):
        """Bind port of the OSC server used by `trig()` / OscTrigger."""
        return osc_trigger.get_port()

    @osc_trig_port.setter
    def osc_trig_port(self, value):
        osc_trigger.configure(port=value)

    def __init__(self, bpm=120.0, meter=(4,4), timeline=None, run_blocks_inline=False):

        # Flag this when done init
        self.__setup   = False

        # Evaluation Beat local to the thread executing a block (see now())
        self._eval = threading.local()

        # When True, blocks are executed in the thread calling
        # _scheduling_tick (used by tests).
        self.run_blocks_inline = run_blocks_inline

        # debug information

        self.largest_sleep_time = 0
        self.last_block_dur = 0.0

        self.beat = float(0)  # Beats elapsed (kept for legacy compatibility)
        self.last_now_call = float(0)
        self.ticking = True

        # Player Objects stored here
        self.playing = []

        # Store history of osc messages and functions in here
        self.history = History()

        # All other scheduled items go here
        self.items   = []

        # Collection for deferred scheduling when using PointInTime
        self.to_be_scheduled = []

        # General set up
        self.bpm   = bpm
        self.meter = meter

        # Beat <-> wall time mapping. The clock never converts beats to
        # seconds itself: it always delegates to its timeline.
        if timeline is None:
            self._timeline = LocalTimeline(0.0, time.time(), bpm)
        else:
            self._timeline = timeline

        # Create the queue
        self.scheduling_queue = SchedulingQueue(clock=self)
        self.current_block = None

        # Flag for next_bar wrapper
        self.now_flag  = False

        # Can be configured
        self.latency_values = [0.25, 0.5, 0.75]
        # Safety margin (seconds) used to process a block before its Beat.
        # It never shifts the Sounding time of the events.
        self.lookahead  = 0.25
        self.nudge      = 0.0  # If you want to synchronise with something external, adjust the nudge
        self.hard_nudge = 0.0

        # Output offsets per backend (seconds), independent of the tempo.
        # They are applied by the SuperCollider server manager when building
        # the bundles.
        self.midi_offset = float(settings.get("core.MIDI_OUTPUT_OFFSET", 0.0))
        self.audio_offset = float(settings.get("core.AUDIO_OUTPUT_OFFSET", 0.0))

        self.bpm_start_time = time.time()
        self.bpm_start_beat = 0

        # A fixed tempo change waiting for the timing thread to apply it.
        # Stored as (target_beat, bpm); it never goes through the scheduling
        # queue because blocks run one Lookahead before their Beat.
        self._pending_tempo = None

        # A meter change waiting for the timing thread to apply it while Link
        # is on. Stored as (target_beat, meter), same reason as above.
        self._pending_meter = None

        # Tempo TimeVar driver (Link on only), run by the timing thread, see
        # `_run_tempo_driver`. `link_tempo_period` is the sampling period in
        # beats of a continuous tempo TimeVar.
        self._tempo_driver = None
        self.link_tempo_period = 1

        # The duration to sleep while continually looping
        self.sleep_values = [0.01, 0.001, 0.0001]
        self.sleep_time = 0.0001  # Default to high precision

        # Rate-limited warning for OSC messages dropped because their
        # timestamp is already in the past.
        self._dropped_messages = 0
        self._last_dropped_warning = 0.0

        # Debug
        self.debugging = False
        self.__setup   = True

        # If one object is going to be played
        self.solo = SoloPlayer()
        self.thread = threading.Thread(target=self.run)

        # Ableton Link integration: while enabled, the clock's timeline is a
        # LinkTimeline and the Beat is read from the Link session.
        self.link = None
        self.link_enabled = False

        # Legacy tempo server/client slots (unused, kept so stop() is safe)
        self.tempo_server = None
        self.tempo_client = None

        # Deprecated network sync attributes (kept for backward compatibility)
        self.waiting_for_sync = False  # Legacy: was used for network sync

        # === 2-THREAD ARCHITECTURE STATE ===
        # Thread-safe beat tracking for 2-thread model
        self._beat_lock = threading.RLock()
        self._current_beat = 0.0  # Shared beat state (protected by _beat_lock)
        self._last_update_time = time.time()  # Last time we updated beat

        # BPM state management (protected by _bpm_lock)
        self._bpm_lock = threading.RLock()

        # Thread references
        self._timing_thread = None
        self._scheduling_thread = None
        self._timing_thread_active = False
        self._scheduling_thread_active = False

        # Beat callback system for external observers (e.g., WebSocket)
        self._beat_callbacks = []
        self._beat_callbacks_lock = threading.Lock()
        self._last_callback_beat = -1  # Track last beat we notified for

    @classmethod
    def set_server(cls, server):
        """ Sets the destination for OSC messages being compiled (the server is also the class
            that compiles them) via objects in the clock. Should be an instance of ServerManager -
            see ServerManager.py for more. """
        assert isinstance(server, ServerManager)
        cls.server = server
        return

    @classmethod
    def add_method(cls, func):
        """Add a custom method to the TempoClock class dynamically"""
        setattr(cls, func.__name__, func)

    # ===== Beat Callback System =====

    def register_beat_callback(self, callback):
        """Register a callback to be called at each integer beat.

        Callback signature: callback(beat: int, bpm: float, meter: tuple, ticking: bool)
        Thread-safe - callback is called from SchedulingThread.

        Args:
            callback: Callable that receives beat state updates

        Returns:
            The callback (for potential decorator usage)
        """
        with self._beat_callbacks_lock:
            if callback not in self._beat_callbacks:
                self._beat_callbacks.append(callback)
                if self.debugging:
                    print(f"[TempoClock] Registered beat callback: {callback}")
        return callback

    def unregister_beat_callback(self, callback):
        """Unregister a previously registered beat callback.

        Args:
            callback: The callback to remove
        """
        with self._beat_callbacks_lock:
            if callback in self._beat_callbacks:
                self._beat_callbacks.remove(callback)
                if self.debugging:
                    print(f"[TempoClock] Unregistered beat callback: {callback}")

    def _notify_beat_callbacks(self, beat_int):
        """Call all registered beat callbacks (called from SchedulingThread).

        Thread-safe: creates a copy of callbacks list before iteration.
        Each callback is wrapped in try/except to prevent one failure from affecting others.

        Args:
            beat_int: Current integer beat number
        """
        # Thread-safe copy of callbacks
        with self._beat_callbacks_lock:
            callbacks_copy = list(self._beat_callbacks)

        # Call each callback with current state
        for callback in callbacks_copy:
            try:
                callback(
                    beat=beat_int,
                    bpm=self.get_bpm(),
                    meter=self.meter,
                    ticking=self.ticking
                )
            except Exception as e:
                if self.debugging:
                    print(f"[TempoClock] Error in beat callback {callback}: {e}")

    # ===== Ableton Link Integration =====

    def sync_to_link(self, enabled=True, sync_interval=1):
        """Enables (or disables) synchronization with Ableton Link.

        While Link is on, the Renardo Beat is the Link beat with no offset and
        a bar starts where the Link phase is 0 for a Quantum of `bar_length()`
        (fixed when Link is enabled).

        Args:
            enabled (bool): Enable/disable the Link session.
            sync_interval: Ignored, kept for backward compatibility (the Beat
                is read from Link on every tick of the timing thread).

        Example:
            Clock.sync_to_link()               # Enable Link at the current tempo
            Clock.sync_to_link(enabled=False)  # Leave the Link session
        """
        if not enabled:
            self.disable_link()
            return True

        if not LINK_AVAILABLE:
            logger.error(
                "Ableton Link is not available: install LinkPython-extern"
            )
            return False

        try:
            # 1. Create the Link instance and register its callbacks
            if self.link is None:
                self.link = ableton_link.Link(self.get_bpm())
                self.link.setTempoCallback(self._on_link_tempo)
                self.link.setNumPeersCallback(self._on_link_num_peers)
                self.link.setStartStopCallback(self._on_link_start_stop)

            # 2. Enable the session (start/stop sync kept as before, it has no
            # effect on Renardo)
            self.link.enabled = True
            self.link.startStopSyncEnabled = True

            # 3-5. Push Renardo's tempo, set the Quantum to one bar and keep
            # the Beat numbering close to the current one.
            bpm = self.get_bpm()
            quantum = self.bar_length()
            now = time.time()
            beat_before = self._timeline.beat_at(now)
            timeline = LinkTimeline(self.link, quantum)
            timeline.set_tempo(bpm, now)
            timeline.request_beat(beat_before, now)

            # 6. Switch the clock to the Link timeline (thread-safe with
            # respect to the timing thread)
            with self._beat_lock:
                now = time.time()
                self._timeline = timeline
                self.link_enabled = True
                self._current_beat = self.beat = timeline.beat_at(now)
                self._last_update_time = now
                beat_after = self._current_beat

            # A tempo TimeVar already in Clock.bpm drives the Link tempo from
            # the next bar, as if it had been written with Link on.
            if isinstance(self.bpm, TimeVar):
                self._install_tempo_driver(self.bpm)

            # 7. Report
            logger.info(
                "Ableton Link enabled: tempo=%.2f bpm, peers=%d, quantum=%g, "
                "beat %.3f -> %.3f",
                timeline.tempo(), self.link.numPeers(), quantum,
                beat_before, beat_after,
            )
            return True

        except Exception as e:
            logger.error("Error enabling Ableton Link: %s", e)
            return False

    def disable_link(self):
        """Disables Ableton Link synchronization without any Beat jump.

        A pending meter change is applied at once (without Link a meter change
        is immediate).
        """
        with self._beat_lock:
            # Without Link, a tempo TimeVar left in Clock.bpm goes back to the
            # local behaviour.
            self._stop_tempo_driver("Link disabled")
            pending_meter = self._pending_meter
            self._pending_meter = None
            if pending_meter is not None:
                object.__setattr__(self, "meter", pending_meter[1])
                logger.info(
                    "Pending meter %s applied at once (Link disabled)",
                    pending_meter[1],
                )
            if self.link_enabled:
                now = time.time()
                beat = self._timeline.beat_at(now)
                bpm = self._timeline.tempo()
                self._timeline = LocalTimeline(beat, now, bpm)
                self.link_enabled = False
                self._current_beat = self.beat = beat
                self._last_update_time = now
                if not isinstance(self.bpm, TimeVar):
                    object.__setattr__(self, "bpm", bpm)
                logger.info(
                    "Ableton Link disabled at beat %.3f (tempo %.2f bpm)",
                    beat, bpm,
                )
            self.link_enabled = False
        if self.link is not None:
            self.link.enabled = False
        return

    def _on_link_tempo(self, bpm):
        """Link tempo callback (tempo changed by a peer, e.g. Ableton Live).

        Called from a Link thread: keep it light. The Link timeline already
        follows the new tempo, so only the stored tempo value is updated. It
        never goes through the `bpm` setter, which would schedule a change and
        push it back to Link.
        """
        if not self.link_enabled:
            return
        driver = self._tempo_driver
        if driver is not None and self._current_beat >= driver.start_beat:
            if (driver.last_value is not None
                    and abs(float(bpm) - driver.last_value) <= TEMPO_EPSILON):
                # Echo of our own push
                return
            # The tempo TimeVar wins over the external change. The value is
            # sent back by the next timing tick, not from this Link thread.
            logger.info(
                "[Link] External tempo %.2f bpm overwritten by the tempo "
                "TimeVar", bpm,
            )
            driver.force_push = True
            return
        if not isinstance(self.bpm, TimeVar):
            object.__setattr__(self, "bpm", float(bpm))
        logger.debug("[Link] Tempo changed by a peer: %.2f bpm", bpm)

    def _on_link_num_peers(self, num_peers):
        """Link peers callback (called from a Link thread)."""
        logger.info("[Link] Peers: %d", num_peers)

    def _on_link_start_stop(self, is_playing):
        """Link start/stop callback (called from a Link thread)."""
        logger.debug(
            "[Link] Playback: %s", "playing" if is_playing else "stopped"
        )

    def link_status(self):
        """Displays the current Ableton Link synchronization state.

        The clock fields (meter, lookahead, output offsets, tempo driver) are
        shown even when LinkPython is not installed, only the Link-specific
        fields then read as unavailable.
        """
        try:
            enabled = bool(
                LINK_AVAILABLE and self.link_enabled and self.link is not None
            )
            timeline = self._timeline
            now = time.time()
            beat = timeline.beat_at(now)
            quantum = getattr(timeline, "quantum", None) if enabled else None
            if quantum is None:
                quantum = self.bar_length()
            peers = self.link.numPeers() if enabled else 0

            print("=== Ableton Link Status ===")
            if not LINK_AVAILABLE:
                print("Available: no (LinkPython-extern not installed)")
            print(f"Enabled: {enabled}")
            print(f"Tempo: {timeline.tempo():.2f} BPM")
            print(f"Beat: {beat:.2f}")
            print(f"Phase: {beat % quantum:.2f} / {quantum:g}")
            print(f"Peers: {peers}")
            print(f"Meter: {self.meter[0]}/{self.meter[1]} (bar_length={self.bar_length():g})")
            print(f"Lookahead: {self.lookahead:.3f} s")
            print(f"midi_offset: {self.midi_offset:+.3f} s")
            print(f"audio_offset: {self.audio_offset:+.3f} s")
            driver = self._tempo_driver
            if driver is not None:
                print(
                    f"TimeVar tempo driver: active ({driver.kind}, "
                    f"link_tempo_period={self.link_tempo_period:g})"
                )
            else:
                print(
                    "TimeVar tempo driver: inactive "
                    f"(link_tempo_period={self.link_tempo_period:g})"
                )

        except Exception as e:
            logger.error("Error getting Ableton Link status: %s", e)

    # ===== End Ableton Link Integration =====

    def __str__(self):
        return str(self.scheduling_queue)

    def __iter__(self):
        for x in self.scheduling_queue:
            yield x

    def __len__(self):
        return len(self.scheduling_queue)

    def __contains__(self, item):
        return item in self.items

    def update_tempo_now(self, bpm):
        """Emergency override for updating tempo immediately (not at next bar).

        Cancels any pending fixed tempo change before pivoting the timeline
        on the current time.
        """
        self._pending_tempo = None
        self._stop_tempo_driver("immediate tempo change")
        now = time.time()
        current_beat = self.now()
        self._timeline.set_tempo(float(bpm), now)
        self.last_now_call = self.bpm_start_time = now
        self.bpm_start_beat = current_beat
        object.__setattr__(self, "bpm", bpm)
        return

    def set_tempo(self, bpm, override=False):
        """Short-hand for update_tempo and update_tempo_now

        Args:
            bpm: New tempo in beats per minute
            override: If True, change immediately; if False, change at next bar
        """
        return self.update_tempo_now(bpm) if override else self.update_tempo(bpm)

    def update_tempo(self, bpm):
        """Schedules the BPM change at the next bar

        A fixed tempo change is stored as pending and applied by the timing
        thread as soon as the real Beat reaches the target (see
        `_apply_pending_tempo`); it stops a tempo TimeVar driver.

        A tempo TimeVar with Link on installs a tempo driver run by the timing
        thread from the next bar (see `_run_tempo_driver`). Without Link it
        keeps its historical path and is scheduled in the queue at the next
        bar.

        Returns the beat and start time of the next change.
        This ensures tempo changes happen at musically sensible moments.
        """
        try:
            assert bpm > 0, "Tempo must be a positive number"
        except AssertionError as err:
            raise ValueError(err)

        if isinstance(bpm, TimeVar):
            # A tempo TimeVar is not a fixed change: it replaces any pending
            # one.
            self._pending_tempo = None
            if self.link_enabled:
                object.__setattr__(self, "bpm", bpm)
                driver = self._install_tempo_driver(bpm)
                return driver.start_beat, self.time_at(driver.start_beat)
            return self._schedule_timevar_tempo(bpm)

        self._stop_tempo_driver("fixed tempo written")
        target_beat = self.next_bar()
        old_bpm = self.get_bpm()
        # Time of the target Beat with the old tempo (the pending change is
        # not in the timeline yet).
        target_time = self._timeline.time_at(target_beat)
        # Only one pending change at a time: the latest write replaces the
        # previous one.
        self._pending_tempo = (target_beat, float(bpm))
        logger.debug(
            "Tempo change recorded: beat=%.3f old_bpm=%.2f new_bpm=%.2f",
            target_beat, old_bpm, float(bpm),
        )
        return target_beat, target_time

    def _schedule_timevar_tempo(self, bpm):
        """Schedules a tempo TimeVar at the next bar (historical path)."""
        next_bar = self.next_bar()
        bpm_start_time = self.time_at(next_bar)
        bpm_start_beat = next_bar

        def func():
            """Inner function to update tempo at scheduled time"""
            object.__setattr__(self, "bpm", bpm)
            self.last_now_call = self.bpm_start_time = bpm_start_time
            self.bpm_start_beat = bpm_start_beat
            self._notify_tempo_change(bpm)

        # Schedule tempo change for next bar
        self.schedule(func, next_bar, is_priority=True)

        return bpm_start_beat, bpm_start_time

    def _apply_pending_tempo(self, beat):
        """Applies the pending fixed tempo change once `beat` reaches it.

        The pivot is the time of the target Beat computed with the old tempo,
        so the Beat stays continuous and the change lands exactly on the
        target Beat even though blocks are computed one Lookahead earlier.
        """
        pending = self._pending_tempo
        if pending is None:
            return

        target_beat, bpm = pending
        if beat < target_beat:
            return

        old_bpm = self.get_bpm()
        pivot = self._timeline.time_at(target_beat)
        self._timeline.set_tempo(float(bpm), pivot)
        self._pending_tempo = None
        object.__setattr__(self, "bpm", bpm)
        self.last_now_call = self.bpm_start_time = pivot
        self.bpm_start_beat = target_beat
        logger.debug(
            "Tempo change applied: beat=%.3f old_bpm=%.2f new_bpm=%.2f",
            target_beat, old_bpm, float(bpm),
        )
        self._notify_tempo_change(bpm)

    def update_meter(self, meter):
        """Changes the meter (called by `Clock.meter = (a, b)`).

        Without Link the change is immediate. With Link it is recorded as
        pending and applied by the timing thread at the start of the next bar
        (computed with the old meter), never through the scheduling queue:
        the Link Quantum becomes the new `bar_length()` and the current Beat
        is requested again so Renardo's bars realign on the Link bar grid.
        Until then `meter`, `bar_length()` and `next_bar()` keep the old
        meter. A new write before the change is applied replaces it.

        The resulting one-time Beat jump is accepted and logged; the
        scheduling queue is not shifted. After a forward jump, the blocks
        whose Beat was skipped run at once and messages already late are
        dropped by the late message filter; after a backward jump, the blocks
        wait.
        """
        if not self.link_enabled:
            self._pending_meter = None
            object.__setattr__(self, "meter", meter)
            return

        target_beat = self.next_bar()
        self._pending_meter = (target_beat, meter)
        logger.debug(
            "Meter change recorded: beat=%.3f meter=%s", target_beat, meter
        )

    def _apply_pending_meter(self, beat, now):
        """Applies the pending meter change once `beat` reaches it (Link on)."""
        pending = self._pending_meter
        if pending is None or not self.link_enabled:
            return

        target_beat, meter = pending
        if beat < target_beat:
            return

        with self._beat_lock:
            timeline = self._timeline
            beat_before = timeline.beat_at(now)
            object.__setattr__(self, "meter", meter)
            quantum = self.bar_length()
            timeline.set_quantum(quantum)
            timeline.request_beat(beat_before, now)
            beat_after = timeline.beat_at(now)
            self._current_beat = self.beat = beat_after
            self._pending_meter = None
        logger.info(
            "Meter %s -> quantum %g, beat jump %+.3f (%.3f -> %.3f)",
            meter, quantum, beat_after - beat_before, beat_before, beat_after,
        )

    def _install_tempo_driver(self, timevar):
        """Makes `timevar` drive the Link tempo from the next bar."""
        driver = TempoDriver(timevar, self.next_bar())
        self._tempo_driver = driver
        logger.info(
            "Tempo TimeVar driver installed: %s, start beat %.3f, "
            "link_tempo_period=%g",
            driver.kind, driver.start_beat, self.link_tempo_period,
        )
        return driver

    def _stop_tempo_driver(self, reason):
        if self._tempo_driver is not None:
            self._tempo_driver = None
            logger.info("Tempo TimeVar driver stopped (%s)", reason)

    def _run_tempo_driver(self, beat, now):
        """Sends the tempo TimeVar value to the Link timeline (timing thread).

        Never runs through the scheduling queue: blocks are computed one
        Lookahead before their Beat, a tempo pushed from there would pivot the
        Link timeline in the future.

        The TimeVar is evaluated at the real Beat passed explicitly. A stepped
        TimeVar is evaluated on every tick (1 ms): `TimeVar.now(beat)` costs
        about 1 µs (incremental index lookup), so no throttling is needed.
        Renardo keeps reading its Beat from Link, so it follows the staircase
        actually sent, not the ideal curve. Accepted error: an event computed
        in the Lookahead window just before a step is timestamped with the
        old tempo.
        """
        driver = self._tempo_driver
        if driver is None or not self.link_enabled or beat < driver.start_beat:
            return

        timeline = self._timeline
        if driver.force_push:
            driver.force_push = False
            value = driver.value_at(beat)
            timeline.set_tempo(value, now)
            driver.last_value = value
            if driver.continuous:
                driver.next_push_beat = beat + self.link_tempo_period
            logger.debug("Tempo TimeVar pushed back: %.2f bpm", value)
            return

        if driver.continuous:
            if driver.next_push_beat is not None and beat < driver.next_push_beat:
                return
            value = driver.value_at(beat)
            if abs(value - timeline.tempo()) > TEMPO_EPSILON:
                timeline.set_tempo(value, now)
                driver.last_value = value
                logger.debug(
                    "Tempo TimeVar sample pushed: beat=%.3f bpm=%.2f",
                    beat, value,
                )
            # Keep the samples on the grid of the period (no drift from the
            # tick resolution), unless the Beat jumped past it.
            base = driver.next_push_beat
            if base is None:
                base = driver.start_beat
            next_push = base + self.link_tempo_period
            if next_push <= beat:
                next_push = beat + self.link_tempo_period
            driver.next_push_beat = next_push
        else:
            value = driver.value_at(beat)
            if driver.last_value is None or value != driver.last_value:
                timeline.set_tempo(value, now)
                driver.last_value = value
                logger.debug(
                    "Tempo TimeVar step pushed: beat=%.3f bpm=%.2f",
                    beat, value,
                )

    def _notify_tempo_change(self, bpm):
        """Pushes a newly applied tempo to Ableton Live.

        With Link on, the tempo reaches the Link session through
        `timeline.set_tempo`; this only adds the direct push to Live.
        """
        # Push tempo to Ableton Live directly if the ableton backend is
        # enabled. The push goes through OSC and could block, so keep it off
        # the timing thread.
        if settings.get("ableton_backend.ABLETON_BACKEND_ENABLED"):
            threading.Thread(
                target=self._push_tempo_to_live,
                args=(bpm,),
                name="TempoClock-PushTempoToLive",
                daemon=True,
            ).start()

    def _push_tempo_to_live(self, bpm):
        """Pushes a tempo to the Ableton Live backend, if available."""
        try:
            from renardo import runtime
            project = getattr(runtime, "ableton_project", None)
            if project is not None:
                project.change_ableton_bpm(bpm)
                logger.debug("[Ableton] Pushed tempo to Ableton Live: %s", bpm)
        except Exception as e:
            logger.debug("[Ableton] Error pushing tempo: %s", e)


    def swing(self, amount=0.1):
        """ Sets the nudge attribute to var([0, amount * (self.bpm / 120)],1/2)"""
        self.nudge = TimeVar([0, amount * (self.bpm / 120)], 1/2) if amount != 0 else 0
        return

    def set_cpu_usage(self, value):
        """ Sets the `sleep_time` attribute to values based on desired high/low/medium cpu usage """
        assert 0 <= value <= 2
        self.sleep_time = self.sleep_values[value]
        return

    def set_latency(self, value):
        """ Sets `lookahead` from the high/low/medium presets. """
        assert 0 <= value <= 2
        self.lookahead = self.latency_values[value]
        return

    def _server(self):
        """Returns the ServerManager in use, if any."""
        server = self.__dict__.get("server")
        if server is None:
            server = getattr(type(self), "server", None)
        return server

    def _check_offsets(self):
        """Warns when an Output offset leaves no room before the lookahead."""
        lookahead = self.__dict__.get("lookahead", 0.25)
        midi_offset = self.__dict__.get("midi_offset", 0.0)
        audio_offset = self.__dict__.get("audio_offset", 0.0)
        if min(midi_offset, audio_offset) < -(lookahead - 0.02):
            logger.warning(
                "Output offset (midi=%.3fs, audio=%.3fs) is larger than the "
                "lookahead (%.3fs): events of that backend may be sent late. "
                "Consider increasing Clock.lookahead.",
                midi_offset, audio_offset, lookahead,
            )

    def _set_output_offset(self, attr, value):
        value = float(value)
        object.__setattr__(self, attr, value)
        server = self._server()
        if server is not None:
            if attr == "midi_offset":
                server.set_midi_offset(value)
            else:
                server.set_audio_offset(value)
        self._check_offsets()

    def __setattr__(self, attr, value):
        if attr == "bpm" and self.__setup:
            # Schedule for next bar

            start_beat, start_time = self.update_tempo(value)
        elif attr == "meter" and self.__setup:
            self.update_meter(value)
        elif attr == "lookahead" and self.__setup:
            object.__setattr__(self, "lookahead", float(value))
            self._check_offsets()
        elif attr == "latency" and self.__setup:
            # `latency` is a compatibility alias of `lookahead`
            self.lookahead = value
        elif attr in ("midi_offset", "audio_offset") and self.__setup:
            self._set_output_offset(attr, value)
        elif attr == "midi_nudge" and self.__setup:
            # `midi_nudge` is an exact alias of `midi_offset`
            self.midi_offset = value
        elif attr == "scheduling_nudge" and self.__setup:
            logger.warning(
                "Clock.scheduling_nudge is deprecated: use Clock.midi_offset / "
                "Clock.audio_offset (seconds)"
            )
            self.midi_offset = -float(value)
            self.audio_offset = -float(value)
        elif attr == "link_tempo_period" and self.__setup:
            try:
                period = float(value)
            except (TypeError, ValueError):
                period = 0.0
            if period <= 0:
                logger.warning(
                    "Clock.link_tempo_period must be a positive number of "
                    "beats, %r ignored", value,
                )
            else:
                object.__setattr__(self, "link_tempo_period", period)
        elif attr in ("link_phase_offset", "link_quantum") and self.__setup:
            logger.warning(
                "Clock.%s is deprecated and has no effect", attr
            )
        elif attr == "osc_trig_addr":

            osc_trigger.configure(addr=value)

        elif attr == "osc_trig_port":

            osc_trigger.configure(port=value)

        else:

            self.__dict__[attr] = value

        return

    def __getattr__(self, attr):
        # Compatibility aliases for attributes that no longer exist
        if attr == "latency":
            return self.__dict__.get("lookahead", 0.25)
        if attr == "midi_nudge":
            return self.__dict__.get("midi_offset", 0.0)
        if attr == "scheduling_nudge":
            return -self.__dict__.get("audio_offset", 0.0)
        raise AttributeError(
            "'{}' object has no attribute '{}'".format(
                type(self).__name__, attr
            )
        )

    def bar_length(self):
        """ Returns the length of a bar in terms of beats """
        return (float(self.meter[0]) / self.meter[1]) * 4

    def bars(self, n=1):
        """ Returns the number of beats in 'n' bars """
        return self.bar_length() * n

    def beat_dur(self, n=1):
        """ Returns the length of n beats in seconds """

        return 0 if n == 0 else (60.0 / self.get_bpm()) * n

    def beats_to_seconds(self, beats):
        return self.beat_dur(beats)

    def seconds_to_beats(self, seconds):
        """ Returns the number of beats that occur in a time period  """
        return (self.get_bpm() / 60.0) * seconds

    def get_bpm(self):
        """ Returns the current beats per minute as a floating point number """
        if self.link_enabled:
            # The Link session holds the tempo actually in effect
            bpm_val = self._timeline.tempo()
        elif isinstance(self.bpm, TimeVar):
            bpm_val = self.bpm.now(self.beat)
        else:
            bpm_val = self._timeline.tempo()
        return float(bpm_val)

    def get_latency(self):
        """ Returns the lookahead (which is in seconds) as a fraction of a beat """
        return self.seconds_to_beats(self.lookahead)

    def get_elapsed_beats_from_last_bpm_change(self):
        """ Returns the number of beats that *should* have elapsed since the last tempo change """
        return float(self.get_elapsed_seconds_from_last_bpm_change() * (self.get_bpm() / 60))

    def get_elapsed_seconds_from_last_bpm_change(self):
        """ Returns the time since the last change in bpm """
        return self.get_time() - self.bpm_start_time

    def get_time(self):
        """ Returns current machine clock time with nudges values added """
        return time.time() + float(self.nudge) + float(self.hard_nudge)

    def time_at(self, beat):
        """ Returns the wall time (Sounding time) at which `beat` is reached

        While a fixed tempo change is pending, Beats after its target already
        use the new tempo. This keeps events computed in the Lookahead window
        just before the change timestamped correctly.
        """
        pending = self._pending_tempo
        if pending is not None and beat > pending[0]:
            target_beat, bpm = pending
            target_time = self._timeline.time_at(target_beat)
            return target_time + (beat - target_beat) * 60.0 / bpm
        return self._timeline.time_at(beat)

    def get_time_at_beat(self, beat):
        """ Alias of `time_at` kept for backward compatibility """
        return self.time_at(beat)

    def sync_to_midi(self, port=0, sync=True):
        """ If there is an available midi-in device sending MIDI Clock messages,
            this attempts to follow the tempo of the device. Requies rtmidi """
        try:
            if sync:
                self.midi_clock = MidiIn(port)
            elif self.midi_clock:
                self.midi_clock.close()
                self.midi_clock = None
        except MIDIDeviceNotFound as e:
            print("{}: No MIDI devices found".format(e))
        return

    def debug(self, on=True):
        """ Toggles debugging information printing to console """
        self.debugging = bool(on)
        return

    def set_time(self, beat):
        """ Set the clock time to 'beat' and update players in the clock """
        self.start_time = time.time()
        self.scheduling_queue.clear()
        self.beat = beat
        self.bpm_start_beat = beat
        self.bpm_start_time = self.start_time
        self._timeline.request_beat(float(beat), self.start_time)
        # self.time = time() - self.start_time
        for player in self.playing:
            player(count=True)
        return

    # ===== 2-THREAD ARCHITECTURE METHODS =====

    def get_beat(self):
        """Thread-safe getter for current beat. Called by SchedulingThread and external code."""
        with self._beat_lock:
            return self._current_beat

    def _update_beat(self, now):
        """
        Update current beat based on elapsed time. Called from _timing_tick.

        Fixed tempo always delegates the beat <-> time mapping to the clock's
        timeline. A tempo TimeVar keeps the historical incremental integration
        (the timeline is re-anchored on the current beat so time_at() of a
        future beat approximates with the current tempo).

        With Ableton Link on, the Beat is read directly from the Link
        timeline (no cache, no interpolation, no resync).

        Args:
            now: Current time from time.time()

        Returns:
            Updated beat value
        """
        with self._beat_lock:
            bpm_attribute = self.bpm

            if self.link_enabled:
                self._current_beat = self._timeline.beat_at(now)
            elif isinstance(bpm_attribute, TimeVar):
                # TimeVar mode: incremental update
                bpm = self.get_bpm()
                delta = now - self._last_update_time
                self._current_beat += delta * (bpm / 60.0)
                self._last_update_time = now
                # Approximate future times with the current tempo
                self._timeline.request_beat(self._current_beat, now, bpm=bpm)
            else:
                # Fixed BPM mode: absolute calculation from the timeline
                self._current_beat = self._timeline.beat_at(now)

            # Keep legacy self.beat in sync for backward compatibility
            self.beat = self._current_beat
            self._last_update_time = now

            return self._current_beat

    def _timing_tick(self, now):
        """Single iteration of the timing loop, driven by `now` (wall time)."""
        beat = self._update_beat(now)

        # Apply a pending fixed tempo change on the real Beat, exactly on its
        # target Beat (never through the scheduling queue).
        self._apply_pending_tempo(beat)

        # Apply a pending meter change (Link only) at the start of its bar.
        self._apply_pending_meter(beat, now)

        # Drive the Link tempo from a tempo TimeVar (Link only).
        self._run_tempo_driver(self._current_beat, now)

        return self._current_beat

    def _timing_thread_loop(self):
        """
        Timing thread: updates the shared beat and applies pending tempo changes.

        The loop only calls `_timing_tick(now)` so the same logic can be driven
        with a fake time in tests. The timestamping precision no longer depends
        on this thread's frequency (see `_scheduling_tick`), 1 ms is enough.
        """
        self._timing_thread_active = True

        try:
            while self.ticking:
                self._timing_tick(time.time())
                time.sleep(0.001)  # 1 ms
        finally:
            self._timing_thread_active = False

    def _scheduling_tick(self, now):
        """Single iteration of the scheduling loop, driven by `now` (wall time)."""
        # Get current beat from shared state (thread-safe read)
        beat = self.get_beat()

        # Notify beat callbacks at each integer beat (based on the real beat,
        # not on the lookahead)
        current_beat_int = int(beat)
        if current_beat_int != self._last_callback_beat:
            self._last_callback_beat = current_beat_int
            if self._beat_callbacks:
                self._notify_beat_callbacks(current_beat_int)

        # Check if an event should trigger. The block is processed one
        # Lookahead before its Beat, the comparison is made in time so it stays
        # correct across tempo changes.
        next_beat = self.scheduling_queue.next()
        if next_beat < sys.maxsize and now >= self.time_at(next_beat) - self.lookahead:
            self.current_block = self.scheduling_queue.pop()

            if len(self.current_block):
                self._execute_block(self.current_block, beat)

    def _execute_block(self, block, beat):
        """Executes a queue block inline (tests) or in a worker thread."""
        if self.run_blocks_inline:
            self.__run_block(block, beat)
        else:
            threading.Thread(
                target=self.__run_block,
                args=(block, beat)
            ).start()

    def _scheduling_thread_loop(self):
        """
        Scheduling thread: checks the queue and executes the ready blocks.

        The loop only calls `_scheduling_tick(now)` so the same logic can be
        driven with a fake time in tests.
        """
        self._scheduling_thread_active = True

        try:
            while self.ticking:
                self._scheduling_tick(time.time())

                # Normal polling frequency (configurable via CPU_USAGE)
                if self.sleep_time > 0:
                    time.sleep(self.sleep_time)

        finally:
            self._scheduling_thread_active = False

    # ===== Core Clock Methods =====

    def _now(self):
        """
        LEGACY METHOD - Kept for backward compatibility.

        In the 2-thread architecture, beat counting is handled by TimingThread.
        This method now redirects to get_beat() which reads from the shared _current_beat.

        If the clock is not ticking, it falls back to the timeline.
        """
        if self.ticking:
            # Clock is running - get beat from TimingThread
            return self.get_beat()
        else:
            # Clock is stopped - get the beat from the timeline (offline use)
            return float(self._timeline.beat_at(time.time()))

    def now(self):
        """
        Returns the total elapsed time in beats.

        While a block is being executed, this returns the Beat of the block
        (the beat the events are computed for), even though the block runs one
        Lookahead before that Beat. Outside a block it returns the real Beat.
        """
        eval_beat = getattr(self._eval, "beat", None)
        if eval_beat is not None:
            return float(eval_beat)
        if self.ticking:
            # Clock is running - get beat from thread-safe getter
            return float(self.get_beat())
        else:
            # Clock is stopped - calculate manually
            return float(self._now())

    def mod(self, beat, t=0):
        """ Returns the next time at which `Clock.now() % beat` will equal `t` """
        n = self.now() // beat
        return (n + 1) * beat + t 

    def osc_message_time(self):
        """ Returns the time an immediate OSC message should be run (now + lookahead) """
        return time.time() + self.lookahead

    def _report_dropped_osc_message(self):
        """Accounts for an OSC message dropped because its timestamp is past.

        The warning is rate-limited (at most once every 5 seconds) so a slow
        machine does not flood the log.
        """
        with self._beat_lock:
            self._dropped_messages += 1
            now = time.time()
            if now - self._last_dropped_warning < 5.0:
                return
            dropped = self._dropped_messages
            self._dropped_messages = 0
            self._last_dropped_warning = now
        logger.warning(
            "%d OSC message(s) dropped because their timestamp was in the past. "
            "Consider increasing Clock.lookahead or reducing a negative output "
            "offset (Clock.midi_offset / Clock.audio_offset).",
            dropped,
        )
        
    def start(self):
        """
        Starts the 2-thread architecture: TimingThread and SchedulingThread.

        TimingThread (high-frequency ~10kHz):
        - Counts beats with maximum precision
        - Reads the Beat from the timeline (Ableton Link when enabled)
        - Completely independent from event scheduling

        SchedulingThread (normal-frequency ~1kHz):
        - Polls current beat from TimingThread
        - Checks queue for events to trigger
        - Spawns worker threads for event blocks

        This replaces the old single-thread run() loop.
        """
        if self._timing_thread is not None:
            # Threads already started
            return

        self.ticking = True
        self._last_update_time = time.time()

        # Start timing thread (high priority for precision)
        self._timing_thread = threading.Thread(
            target=self._timing_thread_loop,
            name="TempoClock-Timing",
            daemon=True
        )
        self._timing_thread.start()

        # Start scheduling thread
        self._scheduling_thread = threading.Thread(
            target=self._scheduling_thread_loop,
            name="TempoClock-Scheduling",
            daemon=True
        )
        self._scheduling_thread.start()

        if self.debugging:
            print(f"TempoClock started with 2-thread architecture")
            print(f"  - TimingThread: {self._timing_thread.name}")
            print(f"  - SchedulingThread: {self._scheduling_thread.name}")

        return

    def _adjust_hard_nudge(self):
        """ Checks for any drift between the current beat value and the value
            expected based on time elapsed and adjusts the hard_nudge value accordingly """
        
        beats_elapsed = int(self.now()) - self.bpm_start_beat
        expected_beat = self.get_elapsed_beats_from_last_bpm_change()

        # Dont adjust nudge on first bar of tempo change

        if beats_elapsed > 0:

            # Account for nudge in the drift

            self.drift  = self.beat_dur(expected_beat - beats_elapsed) - self.nudge

            if abs(self.drift) > 0.001: # value could be reworked / not hard coded

                self.hard_nudge -= self.drift

        return self._schedule_adjust_hard_nudge()

    def _schedule_adjust_hard_nudge(self):
        """ Start recursive call to adjust hard-nudge values """
        return self.schedule(self._adjust_hard_nudge)

    def __run_block(self, block, beat):
        """ Private method for calling all the items in the queue block.
            This means the clock can still 'tick' while a large number of
            events are activated  """

        # The Sounding time of the block comes from the beat grid, never from
        # the moment Python happens to process it. Output offsets are applied
        # later by the SuperCollider server manager.
        block.time = self.time_at(block.beat)

        if self.debugging:
            logger.debug(
                "[Block] beat=%.3f real_beat=%.3f sounding_time=%.6f now=%.6f",
                block.beat, beat, block.time, time.time()
            )

        # While the block runs, TimeVars, player counters, ... must see the
        # Beat the block is computed for (not the real, slightly advanced beat)
        self._eval.beat = block.beat
        try:
            for item in block:
                # The item might get called by another item in the queue block
                output = None
                if item.called is False:
                    try:
                        output = item.__call__()
                    except SystemExit:
                        sys.exit()
                    except:
                        print(error_stack())
                    # TODO: Get OSC message from the call, and add to list?
            # Send all the message to supercollider together
            block.send_osc_messages()
            # Store the osc messages -- future idea
            # self.history.add(block.beat, block.osc_messages)
        finally:
            self._eval.beat = None

        return

    def run(self):
        """
        DEPRECATED: This method is kept for backward compatibility.
        The clock now uses a 2-thread architecture (TimingThread + SchedulingThread).

        The threads are automatically started via the self.thread from __init__().
        This method is only called if the old threading mechanism is used.

        For manual clock control, use:
        - start()  : Start both threads
        - stop()   : Stop both threads
        """
        # The 2-thread loops are now run by separate threads started in start()
        # This method is called by the daemon thread created in __init__(),
        # so we just call start() which will set up both threads
        self.start()

        # Keep this loop for any legacy code that might expect run() to block
        # It will exit when ticking becomes False
        while self.ticking:
            time.sleep(0.1)

        return

    def schedule(self, obj, beat=None, args=(), kwargs={}, is_priority=False):
        """ TempoClock.schedule(callable, beat=None)
            Add a player / event to the queue """

        # Make sure the object can actually be called

        try:

            assert callable(obj)

        except AssertionError:

            raise ScheduleError(obj)

        # Start the clock ticking if not already

        if self.ticking == False:

            self.start()

        # Handle PointInTime instances (and OscTrigger, a PointInTime
        # subclass): defer scheduling until the point is defined, and for
        # persistent/recurring/OSC-triggered points, re-schedule every time
        # they get (re-)defined.

        if isinstance(beat, PointInTime):

            schedulable = Schedulable(self, obj, args, kwargs, is_priority)

            beat.add_schedulable(schedulable)

            # Track undefined points so they can be cleared later

            if not beat.is_defined:

                self.to_be_scheduled.append(schedulable)

            return

        # Default is next bar

        if beat is None:

            beat = self.next_bar()

        # Keep track of objects in the Clock

        if obj not in self.playing and isinstance(obj, Player):

            self.playing.append(obj)

        if obj not in self.items:

            self.items.append(obj)

        # Add to the queue

        self.scheduling_queue.add(obj, beat, args, kwargs, is_priority)

        # block.time = self.osc_message_accum

        return

    def future(self, dur, obj, args=(), kwargs={}):
        """ Add a player / event to the queue `dur` beats in the future """
        self.schedule(obj, self.now() + dur, args, kwargs)
        return

    def next_bar(self):
        """ Returns the beat value for the start of the next bar """
        beat = self.now()
        bar_length = self.bar_length()
        return beat + (bar_length - (beat % bar_length))

    def next_event(self):
        """ Returns the beat index for the next event to be called """
        return self.queue[-1][1]

    def call(self, obj, dur, args=()):
        """ Returns a 'schedulable' wrapper for any callable object """
        return Wrapper(self, obj, dur, args)

    def players(self, ex=[]):
        return [p for p in self.playing if p not in ex]

    # Every n beats, do...

    def every(self, n, cmd, args=()):
        def event(f, n, args):
            f(*args)
            self.schedule(event, self.now() + n, (f, n, args))
            return
        self.schedule(event, self.now() + n, args=(cmd, n, args))
        return


    def kill_tempo_server(self):
        """ Stop the tempo server if running """
        if self.tempo_server is not None:
            self.tempo_server.kill()
            self.tempo_server = None
        return
    
    def kill_tempo_client(self):
        """ Stop the tempo client if running """
        if self.tempo_client is not None:
            self.tempo_client.kill()
            self.tempo_client = None
        return
    
    def stop(self):
        """
        Stops both TimingThread and SchedulingThread gracefully.

        This method:
        1. Sets ticking=False to signal threads to stop
        2. Waits for both threads to finish (with timeout)
        3. Clears the queue and stops all players
        """
        self.ticking = False

        # Wait for timing thread to stop
        if self._timing_thread is not None and self._timing_thread.is_alive():
            self._timing_thread.join(timeout=1.0)
            self._timing_thread = None

        # Wait for scheduling thread to stop
        if self._scheduling_thread is not None and self._scheduling_thread.is_alive():
            self._scheduling_thread.join(timeout=1.0)
            self._scheduling_thread = None

        # Clean up
        self.kill_tempo_server()
        self.kill_tempo_client()
        self.clear()

        if self.debugging:
            print("TempoClock stopped (both threads terminated)")

        return

    def shift(self, n):
        """ Offset the clock time """
        self.beat += n
        self._timeline.request_beat(self.now() + n, time.time())
        return

    def _kill_all_playing(self):
        for player in list(self.playing):
            player.kill()
        self.playing = []

    def clear(self):
        """ Remove players from clock, keeping sticky players playing """
        # Capture sticky players before wiping the queue: their next event
        # is already scheduled in it and must be re-added after the clear
        sticky_players = [p for p in self.playing if getattr(p, "sticky", False)]

        self.items = []
        self.scheduling_queue.clear()
        self.solo.reset()

        # Stop all Ableton clips before killing players
        try:
            from renardo import runtime
            # Use the global ableton_project instance if available
            if getattr(runtime, "ableton_project", None) is not None and hasattr(getattr(runtime, "ableton_project", None), 'stop_all_clips'):
                getattr(runtime, "ableton_project", None).stop_all_clips()
        except:
            pass  # Silently ignore if Ableton integration is not available

        for player in list(self.playing):
            if getattr(player, "sticky", False):
                continue
            player.kill()

        # Re-schedule sticky players at their next event beat, the same way
        # Player.__call__ does (player.py: `schedule(self, self.event_index)`)
        for player in sticky_players:
            self.schedule(player, player.event_index, kwargs={})

        return

    def clear_sticky(self):
        """ Remove all players from clock, including sticky players """
        self.items = []
        self.scheduling_queue.clear()
        self.solo.reset()

        self._kill_all_playing()

        return
