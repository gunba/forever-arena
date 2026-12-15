"""Where the arena keeps its state outside the repository: FOREVER_ARENA_STATE, or ~/.cache/forever-arena."""
import os
from pathlib import Path

STATE = Path(os.environ.get('FOREVER_ARENA_STATE') or Path.home() / '.cache/forever-arena')
RUNS = STATE / 'runs'


def run_dir(name):
    """A run given as a path, or as the name of a run directory under RUNS."""
    return Path(name) if '/' in str(name) else RUNS / name
