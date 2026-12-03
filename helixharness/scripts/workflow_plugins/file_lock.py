"""Exclusive file locks. Closing the stream releases the lock on both platforms."""
import errno
import os


def acquire(stream, *, blocking=True):
    if os.name == 'nt':
        import msvcrt
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if not blocking and exc.errno in (errno.EACCES, errno.EAGAIN):
                raise BlockingIOError('lock already held') from exc
            raise
    else:
        import fcntl
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(stream, flags)
