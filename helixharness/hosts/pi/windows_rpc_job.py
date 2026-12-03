"""Supervise one Pi RPC worker and all its descendants on native Windows."""

from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys


def run_admitted(read_handle: int, command: list[str]) -> int:
    import msvcrt

    # The supervisor releases this gate only after assigning us to its Job
    # Object. If it dies during setup, EOF prevents any work from starting.
    with os.fdopen(msvcrt.open_osfhandle(read_handle, os.O_RDONLY | os.O_BINARY), "rb") as gate:
        if gate.read(1) != b"1":
            return 1
    return subprocess.call(command, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)


def supervise(owner_pid: int, command: list[str]) -> int:
    import _winapi
    import msvcrt

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from process_runtime import kill_group, spawn_group

    # Also watch the immediate launcher when a venv redirects python.exe.
    # Forced termination of that launcher must close the Job just like loss
    # of the Pi host. Handles pin these processes across later PID reuse.
    with ExitStack() as resources:
        owners = []
        for pid in dict.fromkeys((owner_pid, os.getppid())):
            owner = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
            resources.callback(_winapi.CloseHandle, owner)
            owners.append(owner)
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb") as reader, os.fdopen(write_fd, "wb", buffering=0) as gate:
            handle = msvcrt.get_osfhandle(reader.fileno())
            os.set_handle_inheritable(handle, True)
            startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [handle]})
            worker = spawn_group(
                [getattr(sys, "_base_executable", None) or sys.executable,
                 "-IB", __file__, "admit", str(handle), *command],
                startupinfo=startup, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
            )
            try:
                gate.write(b"1")
                # Do not rely on EOF: a stuck worker or a descendant can keep
                # pipes open after either the worker leader or its owner exits.
                index = _winapi.WaitForMultipleObjects([*owners, int(worker._handle)], False, _winapi.INFINITE)
                return worker.wait() if index == _winapi.WAIT_OBJECT_0 + len(owners) else 1
            finally:
                kill_group(worker.pid)
                worker.wait()


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) < 4 or sys.argv[1] not in {"supervise", "admit"}:
        raise SystemExit(2)
    launch = supervise if sys.argv[1] == "supervise" else run_admitted
    raise SystemExit(launch(int(sys.argv[2]), sys.argv[3:]))
