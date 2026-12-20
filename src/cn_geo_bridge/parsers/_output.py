"""Safe publication for single-file exports."""

import errno
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def check_target(target: Path, overwrite: bool, *inputs: Path) -> None:
    """Protect source files and their aliases, even during replacement."""
    if type(overwrite) is not bool:
        raise ValueError("overwrite must be a strict boolean (true or false)")
    for source in inputs:
        if target.resolve() == source.resolve() or (
            target.exists() and source.exists() and target.samefile(source)
        ):
            raise ValueError("Input and output must be different files")
    if target.exists() and not overwrite:
        raise FileExistsError(target)


def _publish_exclusive(staged: Path, target: Path) -> None:
    """Fall back to an exclusive rename on volumes without hard links."""
    try:
        os.link(staged, target)
        return
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.ENOTSUP, errno.ENOSYS}:
            raise
        # A plain POSIX rename would replace a concurrently created target.
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        src, dst = os.fsencode(staged), os.fsencode(target)
        if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
            status = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
        elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
            status = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
        else:
            raise
        if status:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), target) from exc


@contextmanager
def staged_output(target: Path, overwrite: bool) -> Iterator[Path]:
    """Publish a finished file atomically on the destination filesystem."""
    if type(overwrite) is not bool:
        raise ValueError("overwrite must be a strict boolean (true or false)")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / ("result" + target.suffix.lower())
        yield staged
        if overwrite:
            os.replace(staged, target)
        elif os.name == "nt":
            os.rename(staged, target)
        else:
            _publish_exclusive(staged, target)
