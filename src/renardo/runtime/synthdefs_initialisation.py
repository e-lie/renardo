from pathlib import Path

from renardo.gatherer import SCResourceFile
from renardo.lib.Code import WarningMsg
from renardo.lib.music_resource import ResourceType
from renardo.logger import get_logger
from renardo.runtime.managers_instanciation import (
    Server,
    builtin_scresource_library,
    effect_manager,
    scresource_library,
)
from renardo.sc_backend import (
    FileEffect,
    MakeSoundEffect,
    SCEffect,
    SCInstrument,
    StartSoundEffect,
)
from renardo.settings_manager import settings

logger = get_logger("runtime.synthdefs")


def _banks_to_load():
    """Yield the built-in bank first, then every activated user bank."""
    yield from builtin_scresource_library
    activated_banks = settings.get("sc_backend.ACTIVATED_SCCODE_BANKS")
    for bank in scresource_library:
        if bank.name in activated_banks:
            yield bank


def _load_instruments(namespace):
    for bank in _banks_to_load():
        for instrument_category in bank.instruments:
            for scresource_file in instrument_category:
                try:
                    # load the SCInstrument instance declared in every python resource file found in library
                    scinstrument: SCInstrument = (
                        scresource_file.load_resource_from_python()
                    )
                    scinstrument.bank = bank.name
                    scinstrument.category = instrument_category.category
                    scinstrument.load_in_server_from_tempfile()
                    # define a variable for each scinstrument (callable in the context of a player and returns a InstrumentProxy)
                    if scinstrument.shortname in namespace:
                        logger.debug(
                            f"{scinstrument.shortname} from {bank.name} overrides previous definition"
                        )
                    namespace[scinstrument.shortname] = scinstrument
                except Exception as e:
                    logger.warning(
                        f"Resource from {scresource_file.path} could not be loaded : {e}"
                    )


def _load_play(namespace):
    # The 1 or 2 channels buffer strategy of play (which is currently sending a channel error in SC so broken strategry) implies a specific setup with two players
    _special = settings.get_path("BUILTIN_SPECIAL_SCCODE_DIR")
    for filename in ("play1.py", "play2.py"):
        try:
            resource_file = SCResourceFile(
                path=_special / filename,
                resource_type=ResourceType.INSTRUMENT,
                category="sampler",
            )
            instrument = resource_file.load_resource_from_python()
            if instrument is None:
                logger.warning(f"Resource {_special / filename} could not be loaded")
                continue
            namespace["play"] = instrument
        except Exception as e:
            logger.warning(f"Resource {_special / filename} could not be loaded : {e}")


def _load_effects():
    for bank in _banks_to_load():
        for effect_category in bank.effects:
            for scresource_file in effect_category:
                try:
                    # load the SCEffect instance declared in every python resource file found in library
                    sceffect = scresource_file.load_resource_from_python()
                    sceffect.bank = bank.name
                    sceffect.category = effect_category.category
                    if sceffect.shortname in effect_manager:
                        logger.debug(
                            f"{sceffect.shortname} from {bank.name} overrides previous definition"
                        )
                    effect_manager.new(sceffect)
                except Exception as e:
                    logger.warning(
                        f"Resource from {scresource_file.path} could not be loaded : {e}"
                    )


def _load_output_effect():
    _special = settings.get_path("BUILTIN_SPECIAL_SCCODE_DIR")
    # Load output effect last — must come after all other effects
    output_resource_file = SCResourceFile(
        path=_special / "output.py",
        resource_type=ResourceType.EFFECT,
        category="routing",
    )
    try:
        output_effect = output_resource_file.load_resource_from_python()
        output_effect.bank = "special"
        output_effect.category = "routing"
        effect_manager.new(output_effect)
    except Exception as e:
        logger.warning(f"output effect could not be loaded: {e}")


_load_instruments(globals())
_load_play(globals())
_load_effects()
_load_output_effect()
