"""Shared process lock for panel and bot read-modify-write transactions."""
from contextlib import contextmanager
from pathlib import Path
import fcntl,os
@contextmanager
def config_lock(path):
    target=Path(path).resolve().parent/'.config-edit.lock'
    fd=os.open(target,os.O_CREAT|os.O_RDWR,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd,fcntl.LOCK_UN);os.close(fd)
