from renardo.sc_backend.sc_music_resource import SCEffect
from renardo.sc_backend.SimpleEffectSynthDefs import StartSoundEffect, MakeSoundEffect

class EffectManager(dict):
    def __init__(self):

        dict.__init__(self)
        self.kw = []
        self.all_kw = []
        self.defaults = {}
        self.order = {N: [] for N in range(3)}

    def __repr__(self):
        return "\n".join([repr(value) for value in self.values()])

    def values(self):
        return [self[key] for key in self.sort_by("fullname")]

    def sort_by(self, attr):
        """ Returns the keys sorted by attribute name"""
        return sorted(self.keys(), key=lambda effect: getattr(self[effect], attr))

    def new(self, sceffect:SCEffect):
        previous = self.get(sceffect.shortname)
        if previous is not None:
            # Replace the previous effect without duplicating its keywords.
            if previous.shortname in self.kw:
                self.kw.remove(previous.shortname)
            previous_order = self.order.get(previous.order)
            if previous_order and previous.shortname in previous_order:
                previous_order.remove(previous.shortname)

        self[sceffect.shortname] = sceffect
        sceffect.load_in_server_from_tempfile()
        order = sceffect.order
        if order in self.order:
            self.order[order].append(sceffect.shortname)
        else:
            self.order[order] = [sceffect.shortname]
        # Store the main keywords together
        self.kw.append(sceffect.shortname)
        self._rebuild_argument_index()
        return self[sceffect.shortname]

    def _rebuild_argument_index(self):
        """Recompute the sub-keywords and their defaults from the current effects."""
        self.all_kw = []
        self.defaults = {}
        for shortname in self.keys():
            for arg in self[shortname].arguments:
                if arg not in self.all_kw:
                    self.all_kw.append(arg)
                self.defaults[arg] = self[shortname].arguments[arg]


    def kwargs(self):
        """ Returns the title keywords for each effect """
        return tuple(self.kw)

    def all_kwargs(self):
        """ Returns *all* keywords for all effects """
        return tuple(self.all_kw)

    def __iter__(self):
        for key in self.kw:
            yield key, self[key]

    def reload(self):
        """ Re-sends each effect to SC """
        for kw, effect in self:
            effect.load_in_server_from_tempfile()
        StartSoundEffect()
        MakeSoundEffect()
        return


