from datetime import datetime
from pathlib import Path

from renardo.settings_manager import settings
from renardo.gatherer.collection_download import (
    download_files_from_json_index_concurrent,
    get_file_paths_from_json_index,
)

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


def verify_sccode_pack(pack_name) -> bool:
    """Verify all files from the sccode pack collection index exist on disk.

    Returns True if complete, False if any file is missing or the index is unreachable.
    """
    sccode_library = settings.get_path("SCCODE_LIBRARY")
    if sccode_library is None:
        return False
    json_url = '{}/{}/{}/collection_index.json'.format(
        settings.get("core.COLLECTIONS_DOWNLOAD_SERVER"),
        settings.get("sc_backend.SCCODE_LIBRARY_DIR_NAME"),
        pack_name,
    )
    expected = get_file_paths_from_json_index(json_url, sccode_library)
    if expected is None:
        return False
    return all(p.exists() for p in expected)


def backfill_sccode_markers() -> None:
    """Create missing downloaded_at.txt markers for complete sccode packs on disk."""
    sccode_library = settings.get_path("SCCODE_LIBRARY")
    if sccode_library is not None:
        pack_name = settings.get("sc_backend.DEFAULT_SCCODE_PACK_NAME")
        pack_dir = sccode_library / pack_name
        if not (pack_dir / 'downloaded_at.txt').exists() and verify_sccode_pack(pack_name):
            _write_marker(pack_dir)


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
        download_files_from_json_index_concurrent(
            json_url=json_url,
            download_dir=download_dir,
            logger=logger
        )
        
        # Create a downloaded_at file to mark this pack as initialized
        download_path = settings.get_path("SCCODE_LIBRARY") / pack_name
        download_path.mkdir(exist_ok=True)
        
        with open(download_path / 'downloaded_at.txt', mode="w") as file:
            file.write(str(datetime.now()))
            
        if logger:
            logger.info(f"SuperCollider code pack {pack_name} downloaded successfully!")
            
        return True
    except Exception as e:
        error_msg = f"Error downloading SuperCollider code pack {pack_name}: {str(e)}"
        print(error_msg)
        if logger:
            logger.error(error_msg)
        return False

