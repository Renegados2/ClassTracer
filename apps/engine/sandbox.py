"""Run the interpreter in an isolated child process.

Layers of protection (see CLAUDE.md, "Engine sandbox"):

1. The interpreter only walks a JSON tree. It never calls exec/eval, so a
   program cannot express file or network access in the first place.
2. Step limit and value-size caps inside the interpreter (deterministic).
3. A separate process with:
   - a wall-clock timeout (the parent kills the child),
   - an OS memory cap (Windows Job Object / POSIX RLIMIT_AS + RLIMIT_CPU),
   - an audit hook that refuses file opens, sockets, subprocesses and
     similar events once the interpreter is loaded.

Pure Python: no Django imports (the child process does not set up Django).
"""

from __future__ import annotations

import multiprocessing
import sys

DEFAULT_TIMEOUT_SECONDS = 2.0
DEFAULT_MEMORY_LIMIT_MB = 128
STARTUP_TIMEOUT_SECONDS = 15.0

# Audit events refused inside the sandbox (prefix match).
BLOCKED_AUDIT_EVENTS = (
    "open",
    "os.",
    "shutil.",
    "socket.",
    "subprocess.",
    "ctypes.",
    "urllib.",
    "http.",
    "ftplib.",
    "smtplib.",
    "webbrowser.",
    "import",
    "compile",
    "exec",
)
# Events the worker itself needs after the hook is installed.
ALLOWED_AUDIT_EVENTS = frozenset({"os.getpid"})


def _audit_hook(event: str, _args) -> None:
    if event in ALLOWED_AUDIT_EVENTS:
        return
    if event.startswith(BLOCKED_AUDIT_EVENTS):
        raise PermissionError(f"sandbox: '{event}' is not allowed")


def _limit_memory_windows(limit_bytes: int) -> None:
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectExtendedLimitInformation = 9

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    info.BasicLimitInformation.ActiveProcessLimit = 1  # no child processes
    info.ProcessMemoryLimit = limit_bytes
    if not kernel32.SetInformationJobObject(
        wintypes.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    if not kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(kernel32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
    # The job handle is intentionally leaked: closing it would kill this process.


def _limit_resources(memory_mb: int, timeout_seconds: float) -> None:
    limit_bytes = memory_mb * 1024 * 1024
    if sys.platform == "win32":
        _limit_memory_windows(limit_bytes)
    else:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
        cpu = max(1, int(timeout_seconds) + 1)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def _worker(conn, payload: dict, memory_mb: int, timeout_seconds: float, probe: str | None = None) -> None:
    """Child-process entry point."""
    # Import everything the worker needs *before* locking the process down.
    from . import interpreter  # noqa: F401
    import pickle  # noqa: F401  (used by conn.send)

    try:
        _limit_resources(memory_mb, timeout_seconds)
        sys.addaudithook(_audit_hook)
    except Exception as exc:  # refuse to run unconfined
        conn.send({"sandbox_error": f"could not confine sandbox: {exc!r}"})
        conn.close()
        return
    conn.send("ready")

    if probe is not None:  # used by the tests to prove the lockdown works
        conn.send(_run_probe(probe))
        conn.close()
        return

    try:
        result = interpreter.run(
            payload["program"],
            payload["inputs"],
            payload["expected_outputs"],
            allowed=payload.get("allowed"),
            limits=payload.get("limits"),
        )
    except MemoryError:
        result = {"sandbox_error": "MemoryError"}
    conn.send(result)
    conn.close()


def _run_probe(probe: str) -> dict:
    """Try a forbidden operation inside the sandbox and report what happened."""
    try:
        if probe == "open":
            open(__file__).close()
        elif probe == "socket":
            import socket

            socket.socket()
        elif probe == "subprocess":
            import subprocess

            subprocess.run(["python", "--version"])
        elif probe == "memory":
            _ = bytearray(1024 * 1024 * 1024)  # 1 GiB
        else:
            return {"probe": probe, "blocked": False, "error": "unknown probe"}
    except (PermissionError, MemoryError, ImportError) as exc:
        return {"probe": probe, "blocked": True, "error": type(exc).__name__}
    return {"probe": probe, "blocked": False, "error": None}


def _failure(payload: dict, error_type: str, message: str, status: str) -> dict:
    from .interpreter import Limits, Machine, _build_result

    machine = Machine(payload["inputs"], len(payload["expected_outputs"]), Limits.from_dict(payload.get("limits")))
    error = {"type": error_type, "message": message, "block": None}
    return _build_result(status, machine, payload["inputs"], payload["expected_outputs"], error)


def _spawn(payload: dict, timeout: float, memory_mb: int, probe: str | None = None):
    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    process = ctx.Process(
        target=_worker, args=(child_conn, payload, memory_mb, timeout, probe), daemon=True
    )
    process.start()
    child_conn.close()
    try:
        # Process start-up is not charged to the program: the clock starts at "ready".
        if not parent_conn.poll(STARTUP_TIMEOUT_SECONDS):
            raise RuntimeError("sandbox process did not start")
        first = parent_conn.recv()
        if first != "ready":
            return first, False  # confinement failed: {"sandbox_error": ...}
        if parent_conn.poll(timeout):
            try:
                return parent_conn.recv(), False
            except EOFError:
                return None, False  # child died (e.g. killed for exceeding memory)
        return None, True
    finally:
        parent_conn.close()
        process.join(0.2)
        if process.is_alive():
            process.kill()
            process.join()


def run_sandboxed(
    payload: dict,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    memory_mb: int = DEFAULT_MEMORY_LIMIT_MB,
) -> dict:
    """Run `interpreter.run(**payload)` in a confined child process.

    payload: {"program", "inputs", "expected_outputs", "allowed"?, "limits"?}
    Always returns a result dict with the same shape as `interpreter.run`.
    """
    from .interpreter import Status

    result, timed_out = _spawn(payload, timeout, memory_mb)
    if timed_out:
        return _failure(payload, "TimeoutError", f"the program took longer than {timeout:g} seconds", Status.TIMEOUT)
    if result is None:
        return _failure(payload, "MemoryError", "the program used too much memory", Status.ERROR)
    if "sandbox_error" in result:
        if result["sandbox_error"] == "MemoryError":
            return _failure(payload, "MemoryError", "the program used too much memory", Status.ERROR)
        raise RuntimeError(result["sandbox_error"])
    return result


def probe_sandbox(probe: str, *, memory_mb: int = DEFAULT_MEMORY_LIMIT_MB) -> dict:
    """Test helper: attempt a forbidden operation inside the sandbox."""
    result, timed_out = _spawn({}, 2.0, memory_mb, probe=probe)
    if timed_out:
        raise RuntimeError("sandbox probe timed out")
    return result or {"probe": probe, "blocked": True, "error": "process killed"}
