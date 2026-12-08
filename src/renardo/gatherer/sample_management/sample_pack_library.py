import re
from collections import OrderedDict
from pathlib import Path
from pprint import PrettyPrinter
from typing import Optional, List, Iterator

from renardo.logger import get_logger
from renardo.settings_manager import settings
from renardo.gatherer.sample_management.sample_pack import SamplePack
from renardo.gatherer.sample_management.sample_file import SampleFile

logger = get_logger("runtime.sample_library")


def _numbered_dirs(root: Path) -> List[Path]:
    """Return the directories of a pack root named like ``N_name``."""
    return [d for d in root.iterdir() if d.is_dir() and re.match(r'\d+_', d.name)]


def _index_of(pack_dir: Path) -> int:
    return int(re.match(r'(\d+)_', pack_dir.name).group(1))


def _resolve_loop_path() -> Optional[Path]:
    """Return the loop directory to search: the user pack one when installed,
    else the built-in ``_loop_`` directory, else None."""
    user_loop = settings.get_path("LOOP_PATH")
    if user_loop.exists():
        return user_loop
    builtin_loop = (
        settings.get_path("BUILTIN_SAMPLES_DIR")
        / "0_renardo_builtin"
        / settings.get("samples.LOOP_DIR_NAME")
    )
    return builtin_loop if builtin_loop.exists() else None


class SamplePackLibrary:
    """Manages multiple sample packs loaded from ordered root directories.

    The first root holds the user packs, addressed by their index. Later roots
    hold fallback packs (the built-in pack), presented as a clearly labelled
    extra entry and never keyed by index, so a user pack keeps its index.
    """

    def __init__(self, root_directories: List[Path], extra_paths: Optional[List[Path]] = None):
        self.root_directories = [Path(p) for p in root_directories]
        self._packs: OrderedDict[int, SamplePack] = OrderedDict()
        self._builtin_packs: List[SamplePack] = []
        self._load_packs()
        self._extra_paths = [Path(p) for p in (extra_paths or [])]
        loop_path = _resolve_loop_path()
        if loop_path is not None:
            self._extra_paths.append(loop_path)

    def _load_packs(self):
        """Load all sample packs from the root directories, in root order."""
        for position, root in enumerate(self.root_directories):
            if not root.exists():
                logger.debug(f"Sample root {root} missing, skipped")
                continue

            for pack_dir in sorted(_numbered_dirs(root), key=_index_of):
                try:
                    pack = SamplePack(pack_dir)
                except ValueError as e:
                    logger.warning(f"Skipping invalid pack directory {pack_dir}: {e}")
                    continue
                if position == 0:
                    self._packs[pack.index] = pack
                else:
                    self._builtin_packs.append(pack)

    def _iter_search_packs(self) -> Iterator[SamplePack]:
        """Yield packs in lookup order: user packs first, then built-in packs."""
        yield from self._packs.values()
        yield from self._builtin_packs

    def get_pack(self, index: int) -> Optional[SamplePack]:
        """Get a user sample pack by its index."""
        return self._packs.get(index)

    def get_pack_by_name(self, name: str) -> Optional[SamplePack]:
        """Get a sample pack by its name, user packs first."""
        for pack in self._iter_search_packs():
            if pack.name == name:
                return pack
        return None

    def list_packs(self) -> List[str]:
        """List all pack names with their indices, and the built-in pack."""
        packs = [f"{pack.index}: {pack.name}" for pack in self._packs.values()]
        packs.extend(f"builtin: {pack.name}" for pack in self._builtin_packs)
        return packs

    def sample_category_path_from_symbol(self, symbol: str, spack=0):
        category = settings.get("samples.NON_ALPHA")[symbol] if symbol in settings.get("samples.NON_ALPHA").keys() else symbol
        return self.get_pack(spack).get_category(category).directory

    def _find_sample(self, sample_glob: str, index: int = 0) -> Optional[SampleFile]:
        """
        Find a sample file by name, category/symbol, or pattern.
        If multiple matches are found (e.g., in a directory), returns the nth match
        based on the index parameter.

        Search order:
        1. Try as absolute path (file or directory)
        2. Search in user packs, then the built-in pack, by category/symbol
        3. Try as relative path in extra paths (file or directory)
        4. Look for directory with matching name and get nth sample
        5. Try pattern matching in extra paths

        Args:
            sample_glob: Sample identifier (can be path, category, or pattern)
            index: Index of the sample to return when multiple matches found (default: 0)

        Returns:
            SampleFile object if found, None otherwise
        """
        # First try to interpret as an absolute path
        path = Path(sample_glob)
        if path.is_absolute():
            if path.is_dir():
                samples = self._find_samples_in_directory(path)
                if samples:
                    chosen_path = samples[index % len(samples)]
                    return SampleFile(chosen_path, path.name, index)
            else:
                result = self._find_exact_file(path)
                if result:
                    return SampleFile(result, result.parent.name, 0)
            return None

        # Try to find in sample packs by category/symbol
        for pack in self._iter_search_packs():
            # Check if it's a category name
            category = pack.get_category(sample_glob)
            if category:
                samples = list(category)
                if samples:
                    return samples[index % len(samples)]

        # Try as relative path in extra paths (first try exact file match)
        for base_path in self._extra_paths:
            if not base_path.is_dir():
                continue

            # Try exact file match first (with or without extension)
            full_path = base_path / sample_glob
            result = self._find_exact_file(full_path)
            if result:
                return SampleFile(result, result.parent.name, 0)

            # Then try recursive search for the filename
            matches = [
                p for p in base_path.rglob(f"{sample_glob}.*")
                if self._is_valid_audio_file(p)
            ]
            if matches:
                chosen_path = sorted(matches)[index % len(matches)]
                return SampleFile(chosen_path, chosen_path.parent.name, index)

        # Look for directory with matching name in extra paths
        for base_path in self._extra_paths:
            if not base_path.is_dir():
                continue
            for dir_path in base_path.iterdir():
                if dir_path.is_dir() and dir_path.name == sample_glob:
                    # Found matching directory, get nth sample
                    samples = self._find_samples_in_directory(dir_path)
                    if samples:
                        chosen_path = samples[index % len(samples)]
                        return SampleFile(chosen_path, dir_path.name, index)

        # Try pattern matching in extra paths
        all_matches = []
        for base_path in self._extra_paths:
            if not base_path.is_dir():
                continue
            matches = self._find_pattern_matches(base_path, sample_glob)
            all_matches.extend(matches)

        if all_matches:
            chosen_path = sorted(all_matches)[index % len(all_matches)]
            return SampleFile(chosen_path, chosen_path.parent.name, index)

        return None

    def _find_samples_in_directory(self, directory: Path) -> List[Path]:
        """Find all sample files in a directory, sorted alphabetically."""
        return sorted([
            path for path in directory.iterdir()
            if path.is_file() and self._is_valid_audio_file(path)
        ])

    def _find_exact_file(self, path: Path) -> Optional[Path]:
        """Find an exact file match, trying different extensions if needed."""
        # If path has extension, try exact match
        if path.suffix:
            if path.is_file() and self._is_valid_audio_file(path):
                return path
            return None

        # Try all possible extensions
        for ext in self._get_audio_extensions():
            with_ext = path.with_suffix(f".{ext}")
            if with_ext.is_file():
                return with_ext

        return None

    def _find_pattern_matches(self, base_path: Path, pattern: str) -> List[Path]:
        """Find all files matching a glob pattern."""
        matches = []

        # Handle **/ pattern specially
        if "**" in pattern:
            # Replace **/ with recursive glob
            pattern = pattern.replace("**/", "")
            glob_pattern = f"**/{pattern}"
        else:
            glob_pattern = pattern

        # Find all matching files
        for path in sorted(base_path.rglob(glob_pattern)):
            if path.is_file() and self._is_valid_audio_file(path):
                matches.append(path)

        return matches

    @staticmethod
    def _get_audio_extensions() -> List[str]:
        """Get list of supported audio file extensions."""
        extentions =  ['wav', 'wave', 'aif', 'aiff', 'flac', 'ogg']
        return extentions + [extention.upper() for extention in extentions]

    @staticmethod
    def _is_valid_audio_file(path: Path) -> bool:
        """Check if file has a supported audio extension."""
        return path.suffix.lower()[1:] in SamplePackLibrary._get_audio_extensions()


    def __len__(self) -> int:
        return len(self._packs) + len(self._builtin_packs)

    def __iter__(self) -> Iterator[SamplePack]:
        return self._iter_search_packs()

    def __getitem__(self, index: int) -> SamplePack:
        if index not in self._packs:
            raise KeyError(f"No sample pack with index {index}")
        return self._packs[index]

    def __str__(self):
        pp = PrettyPrinter(indent=2)
        packs = [f"{pack.index}: {pack.name} ({pack.sample_count()} samples in {len(pack)} categories)" for pack in self._packs.values()]
        packs.extend(
            f"builtin: {pack.name} ({pack.sample_count()} samples in {len(pack)} categories)"
            for pack in self._builtin_packs
        )
        return f"The sample pack library contains {len(self)} pack(s) :\n{pp.pformat(packs)}\n Display content of a pack with : print(sample_packs[<pack_number>])."


def ensure_renardo_samples_directory():
    sample_dir_path = settings.get_path("SAMPLES_DIR")
    if not sample_dir_path.exists():
        sample_dir_path.mkdir(parents=True, exist_ok=True)
