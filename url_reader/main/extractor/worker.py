"""One disposable subprocess per read. Only stdin and stdout cross the boundary."""

import asyncio
from contextlib import suppress
import ctypes
import errno
import json
from pathlib import Path
import resource
import sys

from main.access import AccessBlocked


def _sandbox() -> None:
    """Run after importing parsers/codecs but before accepting publisher bytes."""
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_AS, (96 << 20, 96 << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    # A clean environment alone cannot protect a mounted credential. Deny
    # filesystem opens, sockets and process creation even to native parser code.
    sc = ctypes.CDLL("libseccomp.so.2")
    sc.seccomp_init.argtypes = [ctypes.c_uint32]
    sc.seccomp_init.restype = ctypes.c_void_p
    sc.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    sc.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    sc.seccomp_load.argtypes = [ctypes.c_void_p]
    sc.seccomp_release.argtypes = [ctypes.c_void_p]
    sc.seccomp_release.restype = None
    deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO(EPERM)
    allow = 0x7FFF0000               # SCMP_ACT_ALLOW
    ctx = sc.seccomp_init(deny)
    if not ctx:
        raise RuntimeError("sandbox unavailable")
    try:
        names = b"""
            read write close fstat lseek brk mmap munmap mremap madvise mprotect
            clock_gettime getrandom getpid gettid futex rt_sigreturn rt_sigaction
            rt_sigprocmask exit exit_group
        """
        for name in names.split():
            nr = sc.seccomp_syscall_resolve_name(name)
            if nr >= 0 and sc.seccomp_rule_add(ctx, allow, nr, 0) != 0:
                raise RuntimeError("sandbox rule failed")
        if sc.seccomp_load(ctx) != 0:
            raise RuntimeError("sandbox unavailable")
    finally:
        sc.seccomp_release(ctx)


def _child() -> None:
    from .html_extractor import MAX_BYTES, parse_page

    _sandbox()
    try:
        result = parse_page(sys.stdin.buffer.read(MAX_BYTES + 1), sys.argv[1], sys.argv[2])
    except AccessBlocked as exc:
        result = {"error": "access_blocked", "detail": exc.detail}
    except ValueError as exc:
        result = {"error": str(exc)}
    print(json.dumps(result))


async def extract(data: bytes, media_type: str, charset: str | None = None) -> dict:
    """On timeout, cancellation or a parser crash, always reap the worker."""
    if sys.platform != "linux":
        raise ValueError("unavailable")
    if media_type not in ("text/html", "text/plain") or len(charset or "") > 64 or "\0" in (charset or ""):
        raise ValueError("unsupported_type")
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-B", "-m", __name__, media_type, charset or "",
        cwd=Path(__file__).resolve().parents[2], env={}, close_fds=True,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=32 * 1024,
    )
    try:
        async with asyncio.timeout(3):
            process.stdin.write(data)
            process.stdin.close()
            frame = await process.stdout.readline()
            if await process.wait() or not frame:
                raise ValueError("unavailable")
            result = json.loads(frame)
    except TimeoutError:
        raise ValueError("timeout") from None
    except (ValueError, OSError):
        raise ValueError("unavailable") from None
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.stdout.read()  # Drain any remaining pipe buffer before wait().
            await process.wait()
    if not isinstance(result, dict):
        raise ValueError("unavailable")
    if "error" in result:
        reason = result["error"]
        # Only fixed codes from the isolated parser may reach the service log.
        if reason == "access_blocked" and result.get("detail") in (
            "password_form", "login_or_subscription", "browser_challenge", "access_denied",
        ):
            raise AccessBlocked(result["detail"])
        if reason in ("too_large", "unsupported_type", "unsafe_content", "empty_content"):
            raise ValueError(reason)
        raise ValueError("unavailable")
    return result


async def check_worker() -> None:
    """Exercise the same sandbox and parser as a live read without networking."""
    result = await extract(b"<p>Ready</p>", "text/html")
    if result.get("text") != "Ready":
        raise ValueError("unavailable")


if __name__ == "__main__":
    _child()
