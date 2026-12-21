"""Small state files shared by several processes: always UTF-8, and safe to replace while someone reads.

On Windows a file that another program has open cannot be replaced or deleted ("Access is denied"), unless
that program opened it with FILE_SHARE_DELETE, which Python does not do. The window, the watchdog and the
phone API all read the same files every few seconds, so reads here allow it, and every call is retried for
a short while in case somebody else's program (an antivirus, an editor) is in the way."""
from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path

WINDOWS = os.name == "nt"


def _retry(fn, seconds: float = 2.0):
    end = time.monotonic() + seconds
    while True:
        try:
            return fn()
        except PermissionError:
            if not WINDOWS or time.monotonic() >= end:
                raise
            time.sleep(0.02)


def _bytes(path: Path) -> bytes:
    if not WINDOWS:
        return Path(path).read_bytes()
    import ctypes
    import msvcrt
    k = _kernel32()
    h = k.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)       # read, share everything, must exist
    if h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    with open(msvcrt.open_osfhandle(h, os.O_RDONLY), "rb") as f:
        return f.read()


@lru_cache
def _kernel32():
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k.SetFileInformationByHandle.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k.CloseHandle.argtypes = [W.HANDLE]
    return k


def read_text(path: Path, errors: str = "strict") -> str:
    """The text without a byte order mark (Windows editors like to add one)."""
    return _retry(lambda: _bytes(path)).decode("utf-8-sig", errors).replace("\r\n", "\n")


def write_text(path: Path, text: str) -> None:
    _retry(lambda: Path(path).write_text(text, encoding="utf-8", newline="\n"))


def append_text(path: Path, text: str) -> None:
    def go():
        with Path(path).open("a", encoding="utf-8", newline="\n") as f:
            f.write(text)
    _retry(go)


def replace(src: Path, dst: Path) -> None:
    _retry(lambda: _posix_replace(Path(src), Path(dst)) if WINDOWS else Path(src).replace(dst))


def _posix_replace(src: Path, dst: Path) -> None:
    """rename() as on Linux: readers that have the old file open keep it, everyone else sees the new one."""
    import ctypes
    from ctypes import wintypes as W
    k = _kernel32()
    name = str(dst.absolute()).encode("utf-16-le")

    class Info(ctypes.Structure):                      # FILE_RENAME_INFO
        _fields_ = [("flags", W.DWORD), ("root", W.HANDLE), ("length", W.DWORD),
                    ("name", ctypes.c_byte * (len(name) + 2))]
    h = k.CreateFileW(str(src), 0x00010000 | 0x00100000, 7, None, 3, 0x80, None)       # DELETE | SYNCHRONIZE
    if h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = Info(flags=0x3, root=None, length=len(name))      # REPLACE_IF_EXISTS | POSIX_SEMANTICS
        ctypes.memmove(info.name, name, len(name))
        done = k.SetFileInformationByHandle(h, 22, ctypes.byref(info), ctypes.sizeof(info))     # FileRenameInfoEx
        error = ctypes.get_last_error()
    finally:
        k.CloseHandle(h)
    if done:
        return
    if error in (1, 50, 87):                           # a disk without it (FAT, network): the ordinary way
        src.replace(dst)
    else:
        raise ctypes.WinError(error)


def unlink(path: Path) -> None:
    _retry(lambda: Path(path).unlink(missing_ok=True))
