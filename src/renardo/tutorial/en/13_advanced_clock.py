# Tutorial 13: Advanced Clock (Classic FoxDot Scheduling)

# To see what is scheduled to be played.
print(Clock)

# To see the lookahead (in seconds): how far ahead of a beat its events are
# computed. It is only a safety margin and does not move the notes in time.
# Clock.latency is an alias of Clock.lookahead
print(Clock.lookahead)

# If the notes of a backend are consistently heard a bit late (or early),
# move them with an output offset in seconds (negative = earlier):
Clock.midi_offset = -0.05   # MIDI notes (sent through SuperCollider)
Clock.audio_offset = 0.0    # SuperCollider sounds

# The clock can schedule anything with a __call__ method using
# It takes an absolute time clue to schedule a functions
# Clock.schedule needs to know the beat to call something on
Clock.schedule()   # raises TypeError

# Schedule an event after a certain durations
# Clock.future needs to know how many beats ahead to call something
Clock.future()     # raises TypeError

# These are equivalent
Clock.schedule(lambda: print("hello"), Clock.now() + 4)
Clock.future(4, lambda: print("hello"))

# To schedule something else
Clock.schedule(lambda: print("hello "))

# We can call something every n beats
Clock.every(4, lambda: print("hello"))

# Get the current clock and add 2.  Useful for scheduling.
print(Clock.now() + 2)

# Issue command on the next bar
nextBar(Clock.clear)

# With a decorator
@nextBar
def change():
    Root.default=4
    Scale.default="minor"
    # etc etc

# You can create your own function, and decorate it, to be able
# to use it in an .every on a Player object
@PlayerMethod
def test(self):
    print(self.degree)

p1 >> pluck([0,4]).every(3, "test")

# And cancel it with
p1.never("test")


