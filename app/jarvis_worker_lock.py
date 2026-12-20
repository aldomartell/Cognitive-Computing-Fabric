"""OS-owned exclusive report-worker lock; no PID killing or stale-file deletion."""
from pathlib import Path
import os
class WorkerLock:
    def __init__(self,path):self.path=Path(path);self.file=None
    def acquire(self,create=True):
        if self.file is not None:return True
        if not create and not self.path.exists():return False
        if create:self.path.parent.mkdir(parents=True,exist_ok=True)
        file=self.path.open('a+b' if create else 'r+b')
        if file.seek(0,2)==0:
            if not create:file.close();return False
            file.write(b'0');file.flush()
        file.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:file.close();return False
        self.file=file;return True
    def close(self):
        if self.file is not None:self.file.close();self.file=None
