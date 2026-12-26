"""OS-backed locks: a file's existence never means that its lock is held."""
import os
from pathlib import Path


class LocalLockBusy(RuntimeError):
    pass


class LocalProcessLock:
    def __init__(self,path):
        self.path=Path(path)
        self._handle=None

    def acquire(self):
        if self._handle is not None:
            return self
        self.path.parent.mkdir(parents=True,exist_ok=True)
        handle=self.path.open('a+b')
        try:
            # Initialize just once. Do not append/write while another process
            # owns the byte; Windows locks also protect overlapping IO.
            if self.path.stat().st_size==0:
                handle.write(b'\0');handle.flush()
            handle.seek(0)
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as exc:
                raise LocalLockBusy('Ресурс уже используется другим процессом.') from exc
        except Exception:
            handle.close();raise
        self._handle=handle
        return self

    def release(self):
        handle,self._handle=self._handle,None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
        finally:
            handle.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self,*args):
        self.release()
