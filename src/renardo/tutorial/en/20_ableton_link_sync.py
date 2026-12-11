# Tutorial 20: Ableton Link Synchronization

# Ableton Link is a protocol that shares tempo and phase between music
# applications (Ableton Live, other Renardo instances, iOS apps...) on the
# same computer or local network.

# === 1. ENABLE / DISABLE LINK ===

# Enable Ableton Link synchronization
Clock.sync_to_link()

# Check the Link state: tempo, beat, phase / quantum, number of peers, meter,
# lookahead, output offsets and tempo TimeVar driver
Clock.link_status()
# With Live connected you should see "Peers: 1" (or more)

# Disable Ableton Link (the clock keeps running, without any jump)
Clock.sync_to_link(enabled=False)

# If no peer is detected:
# - make sure Link is enabled in the other application
# - check your firewall (Link uses UDP port 20808)
# - make sure all devices are on the same local network

# === 2. HOW SYNCHRONIZATION WORKS ===

# - While Link is on, the Renardo beat IS the Link beat (no offset), and a
#   Renardo bar starts where a Live bar starts.
# - An event scheduled on beat N must be heard when Live plays beat N
#   (Live's metronome clicks on the Link beats).
# - Renardo computes the events of a beat a little ahead of time: this is
#   Clock.lookahead (in seconds, 0.25 by default). It is only a safety margin
#   against processing delays: it does NOT move the notes in time.
# - Increase it if your machine is slow and notes come late
#   (Clock.latency is an alias of Clock.lookahead):
Clock.lookahead = 0.5

Clock.lookahead = 0.25

# === 3. PREREQUISITES FOR BAR ALIGNMENT ===

# Link shares the tempo and the beat, but neither the meter nor the bar.
# For Renardo's bars to start on Live's bars:
# - set the same meter in Live by hand as in Renardo (Clock.meter, 4/4 by
#   default): Link does not transmit it;
# - set Live's Global Quantization (the menu next to the metronome in Live's
#   control bar) to 1 Bar (or more).
# Renardo uses one bar (Clock.bar_length()) as its Link quantum, so the first
# beat of a Renardo bar falls on Live's downbeat.

# === 4. CALIBRATION: ALIGN RENARDO'S MIDI NOTES WITH LIVE'S METRONOME ===

# Live needs a few milliseconds between the moment it receives a MIDI note
# and the moment it is heard. Clock.midi_offset (in seconds, independent of
# the tempo) sends every MIDI note earlier (negative values) or later
# (positive values) to compensate for it. Find the value by ear, once:

# a. In Live: enable Link and the metronome, set 4/4 and Global Quantization
#    to 1 Bar, and create a MIDI track with an instrument that receives the
#    MIDI output of Renardo on channel 1 (monitor "In" or armed track).
#    Renardo's MIDI goes through SuperCollider (Renardo.midi(), started with
#    the SuperCollider backend) to a MIDI port, the IAC bus on macOS.

# b. In Renardo: enable Link and play a high note on every first beat and
#    nothing else (one note per bar)
Clock.sync_to_link()
m1 >> MidiOut(0, oct=7, dur=4, channel=0)

# (With the Ableton backend, use the instrument of the track instead, for
#  example: m1 >> mylead(0, oct=7, dur=4))

# c. Listen to the note and Live's high click (first beat). If the note comes
#    after the click, move the MIDI notes earlier by steps of 0.01 second.
#    Typical values are between -0.01 and -0.10.
Clock.midi_offset = -0.01

Clock.midi_offset = -0.02

Clock.midi_offset = -0.03

# Or execute this line again and again (and += 0.01 if you went too far)
Clock.midi_offset -= 0.01

# d. Stop when the note merges with the high click. Check the value:
print(round(Clock.midi_offset, 3))

# e. Clock.midi_offset only lasts for the session. To keep the value, store it
#    in the settings (key MIDI_OUTPUT_OFFSET of the core group, in the
#    settings.toml file of your Renardo user directory):
settings.set("core.MIDI_OUTPUT_OFFSET", round(Clock.midi_offset, 3))
settings.save_to_file()

m1.stop()

# The same value stays valid at any tempo. Clock.midi_nudge is an alias of
# Clock.midi_offset: older tutorials and sets that use it keep working.

# === 5. AUDIO OFFSET (SUPERCOLLIDER) ===

# Clock.audio_offset (in seconds, setting AUDIO_OUTPUT_OFFSET) does the same
# for SuperCollider sounds; its calibration against Live is not covered yet.
Clock.audio_offset = 0.0

# === 6. CHANGING THE METER WITH LINK ===

# With Link on, a meter change is applied at the start of the next bar: the
# Renardo bars then realign on the new bar grid, with a possible one-time
# beat jump. Also change the meter in Live by hand.
Clock.meter = (3, 4)

Clock.meter = (4, 4)

# === 7. TEMPO WITH LINK ===

# A plain number changes the tempo of every Link application at the next bar
Clock.bpm = 140

# A var changes the tempo by steps: Live follows each step exactly on its beat
Clock.bpm = var([120, 140], 8)

# A linvar changes the tempo continuously: Link receives a new tempo every
# Clock.link_tempo_period beats (1 by default)
Clock.bpm = linvar([100, 140], 16)

Clock.link_tempo_period = 2

# While a tempo TimeVar is active it wins over tempo changes made in Live.
# A plain number stops the TimeVar and goes back to a fixed tempo
Clock.bpm = 120

# === EXAMPLE ===

Clock.sync_to_link()

d1 >> play("x-o-", dur=1)
b1 >> bass([0, 0, 3, 5], dur=0.5)
p1 >> pluck(P[0, 2, 4, 7].amen(), dur=1/4)

Clock.clear()

Clock.sync_to_link(enabled=False)
