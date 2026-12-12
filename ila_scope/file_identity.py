"""Actual file-publication identity; independent of timestamp resolution."""
from pathlib import Path

def file_identity(stat):
    return (stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)

def read_stable_file(path):
    path=Path(path)
    before=path.stat()
    raw=path.read_bytes()
    after=path.stat()
    if file_identity(before)!=file_identity(after) or len(raw)!=after.st_size:
        raise ValueError('CSV changed during read; wait for a complete atomic publication')
    return raw,after
