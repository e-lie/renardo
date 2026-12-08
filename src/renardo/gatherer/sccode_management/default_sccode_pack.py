from datetime import datetime
from pathlib import Path

from renardo.logger import get_logger
from renardo.settings_manager import settings
from renardo.gatherer.collection_download import (
    download_files_from_json_index_concurrent,
)

_logger = get_logger("gatherer.sccode")

def _write_marker(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with open(path / 'downloaded_at.txt', mode='w') as f:
        f.write(str(datetime.now()))


def is_default_sccode_pack_initialized():
    """Check if the default SuperCollider code pack has been downloaded."""
    return (settings.get_path("SCCODE_LIBRARY") / settings.get("sc_backend.DEFAULT_SCCODE_PACK_NAME") / 'downloaded_at.txt').exists()


def is_sccode_pack_initialized(pack_name):
    """Check if a specific SuperCollider code pack has been downloaded."""
    return (settings.get_path("SCCODE_LIBRARY") / pack_name / 'downloaded_at.txt').exists()


def download_sccode_pack(pack_name, logger=None):
    """Download a specific SuperCollider code pack.

    Args:
        pack_name (str): The name of the SuperCollider code pack to download
        logger: Logger instance for output messages

    Returns:
        bool: True if the download was successful, False otherwise
    """
    if logger:
        logger.info(
            f"Downloading Instruments and Effects Pack {pack_name} from {settings.get('core.COLLECTIONS_DOWNLOAD_SERVER')}\n"
        )

    # Construct SC code pack URL
    json_url = '{}/{}/{}/collection_index.json'.format(
        settings.get("core.COLLECTIONS_DOWNLOAD_SERVER"),
        settings.get("sc_backend.SCCODE_LIBRARY_DIR_NAME"),
        pack_name
    )

    try:
        # Create the directory if it doesn't exist
        download_dir = settings.get_path("SCCODE_LIBRARY")
        download_dir.mkdir(exist_ok=True)

        # Download the SC code pack
        ok = download_files_from_json_index_concurrent(
            json_url=json_url,
            download_dir=download_dir,
            logger=logger
        )

        if not ok:
            error_msg = f"SuperCollider code pack {pack_name}: some files failed, pack not marked as installed"
            if logger:
                logger.error(error_msg)
            else:
                _logger.error(error_msg)
            return False

        # Create a downloaded_at file to mark this pack as initialized
        _write_marker(download_dir / pack_name)

        if logger:
            logger.info(f"SuperCollider code pack {pack_name} downloaded successfully!")

        return True
    except Exception as e:
        error_msg = f"Error downloading SuperCollider code pack {pack_name}: {str(e)}"
        if logger:
            logger.error(error_msg)
        else:
            _logger.error(error_msg)
        return False
