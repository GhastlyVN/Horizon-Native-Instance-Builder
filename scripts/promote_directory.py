"""Replace an output directory with a staged one without losing the old copy on error."""
from __future__ import annotations

import os
import pathlib
import shutil
import stat
import uuid


def promote_directory(staging: pathlib.Path, output: pathlib.Path) -> None:
    """Move ``staging`` to ``output``, restoring the previous tree if that fails.

    Not crash-atomic: a killed process between the two renames leaves the
    previous tree at ``.<name>.backup-*`` beside ``output``.
    """
    backup = None
    try:
        metadata = output.lstat()
    except FileNotFoundError:
        pass
    else:
        is_reparse_point = getattr(metadata, "st_file_attributes", 0) & 0x400
        if stat.S_ISLNK(metadata.st_mode) or is_reparse_point:
            raise ValueError(f"Output must not be a symlink or reparse point: {output}")
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError(f"Output must be a directory: {output}")
        backup = output.parent / f".{output.name}.backup-{uuid.uuid4().hex}"
        os.replace(output, backup)

    try:
        os.replace(staging, output)
    except BaseException:
        if backup is not None:
            try:
                os.replace(backup, output)
            except OSError as rollback_error:
                raise RuntimeError(
                    f"Previous output could not be restored; it remains at {backup}"
                ) from rollback_error
        raise

    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)
