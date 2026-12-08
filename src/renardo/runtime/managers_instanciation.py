
import time

from renardo.logger import get_logger
from renardo.settings_manager import settings

from renardo.gatherer import SamplePackLibrary, ensure_renardo_samples_directory

from renardo.gatherer import SCResourceLibrary, ensure_sccode_directories

from renardo.sc_backend import BufferManager, ServerManager, EffectManager, SCEffect, FileEffect

# DefaultServer = SCLangServerManager(settings.get("sc_backend.ADDRESS"), PORT, settings.get("sc_backend.PORT2"))
Server = ServerManager(settings.get("sc_backend.ADDRESS"), settings.get("sc_backend.PORT"), settings.get("sc_backend.PORT2"))

_SC_POLL_INTERVAL = 5   # seconds between retries
_SC_MAX_WAIT      = 120  # total seconds before giving up

_sc_ready = Server.test_connection()
if not _sc_ready:
    print(f"SuperCollider not ready. Retrying every {_SC_POLL_INTERVAL}s (up to {_SC_MAX_WAIT}s)...")
    _deadline = time.monotonic() + _SC_MAX_WAIT
    _attempt = 0
    while not _sc_ready and time.monotonic() < _deadline:
        time.sleep(_SC_POLL_INTERVAL)
        _attempt += 1
        _sc_ready = Server.test_connection()
        if _sc_ready:
            print(f"SuperCollider connected after {_attempt} attempt(s).")
        else:
            print(f"SuperCollider not ready (attempt {_attempt}), retrying in {_SC_POLL_INTERVAL}s...")
    if not _sc_ready:
        print(f"Warning: SuperCollider did not respond after {_SC_MAX_WAIT}s, continuing anyway...")

Server.init_connection()

if settings.get("sc_backend.FORWARD_PORT") and settings.get("sc_backend.FORWARD_ADDRESS"):
    Server.add_forward(settings.get("sc_backend.FORWARD_ADDRESS"), settings.get("sc_backend.FORWARD_PORT"))

ensure_renardo_samples_directory()
sample_pack_library = SamplePackLibrary(
    [settings.get_path("SAMPLES_DIR"), settings.get_path("BUILTIN_SAMPLES_DIR")]
)
sample_packs = sample_pack_library

# Samples and DefaultSamples just display default samples list (compat with FoxDot print(Samples))
DefaultSamples = Samples = "\n".join(["%r: %s" % (k, v) for k, v in sorted(settings.get("samples.SYMBOLS_DESCRIPTION").items())])
buffer_manager =  BufferManager(server=Server, sample_library=sample_pack_library)


ensure_sccode_directories()
builtin_scresource_library = SCResourceLibrary(
    settings.get_path("BUILTIN_SCCODE_LIBRARY")
)
scresource_library = SCResourceLibrary(settings.get_path("SCCODE_LIBRARY"))

## reaper_backend_fresh — pas de resource library serveur, les ressources viennent du DAW

SynthDefs = {}

effect_manager = EffectManager()
Effects = effect_manager  # Alias - to become default
SCEffect.set_server(Server)
FileEffect.set_server(Server)


def _log_missing_foxdot_packs():
    from renardo.gatherer.sample_management.default_samples import (
        is_default_spack_initialized,
    )
    from renardo.gatherer.sccode_management.default_sccode_pack import (
        is_default_sccode_pack_initialized,
    )

    missing = [
        name
        for name, ok in (
            ("FoxDot default sample pack", is_default_spack_initialized()),
            ("FoxDot core synthdefs", is_default_sccode_pack_initialized()),
        )
        if not ok
    ]
    if missing:
        get_logger("runtime").info(
            "Only built-in resources are loaded (missing: %s). "
            "Download them from the web client suggestion or with the resources gatherer.",
            ", ".join(missing),
        )


_log_missing_foxdot_packs()
