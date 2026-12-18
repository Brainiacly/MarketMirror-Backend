# /marketmirror/forecasting/artifact_paths.py
"""Resolve Windows and POSIX relative model paths without changing database records."""
from pathlib import Path, PurePosixPath


def model_path(root, stored):
    base=(Path(root)/'runtime'/'models').resolve()
    value=str(stored).replace('\\','/')
    path=PurePosixPath(value)
    if path.is_absolute() or ':' in value or '..' in path.parts or path.parts[:2]!=('runtime','models'):
        raise ValueError('Invalid stored artifact path; expected runtime/models relative path')
    candidate=(Path(root)/Path(*path.parts)).resolve()
    if candidate==base or not candidate.is_relative_to(base):raise ValueError('Invalid stored artifact path')
    return candidate


