"""Safe publication for single-file exports."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def check_target(target: Path, overwrite: bool, *inputs: Path) -> None:
    """Protect source files and their aliases, even during replacement."""
    for source in inputs:
        if target.resolve() == source.resolve() or (
            target.exists() and source.exists() and target.samefile(source)
        ):
            raise ValueError("Input and output must be different files")
    if target.exists() and not overwrite:
        raise FileExistsError(target)


@contextmanager
def staged_output(target: Path, overwrite: bool) -> Iterator[Path]:
    """Publish a finished file atomically on the destination filesystem."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / ("result" + target.suffix.lower())
        yield staged
        if overwrite:
            os.replace(staged, target)
        elif os.name == "nt":
            os.rename(staged, target)
        else:
            os.link(staged, target)
