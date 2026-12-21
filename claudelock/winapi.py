"""The Win32 calls Claude Lock needs, through ctypes: no extra packages, no PowerShell in the hot paths."""
from __future__ import annotations

import ctypes
import socket
import struct
import uuid
from ctypes import wintypes as W
from dataclasses import dataclass

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
iphlpapi = ctypes.WinDLL("iphlpapi")
ole32 = ctypes.WinDLL("ole32")

U8, U16, U32, U64 = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint64
INVALID = ctypes.c_void_p(-1).value


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, list(args)
    return fn


OpenProcess = _sig(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
CloseHandle = _sig(kernel32.CloseHandle, W.BOOL, W.HANDLE)
WaitForSingleObject = _sig(kernel32.WaitForSingleObject, W.DWORD, W.HANDLE, W.DWORD)
GetExitCodeProcess = _sig(kernel32.GetExitCodeProcess, W.BOOL, W.HANDLE, ctypes.POINTER(W.DWORD))
CreateEventW = _sig(kernel32.CreateEventW, W.HANDLE, ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR)
OpenEventW = _sig(kernel32.OpenEventW, W.HANDLE, W.DWORD, W.BOOL, W.LPCWSTR)
SetEvent = _sig(kernel32.SetEvent, W.BOOL, W.HANDLE)
_OpenProcessToken = _sig(advapi32.OpenProcessToken, W.BOOL, W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE))
_GetTokenInformation = _sig(advapi32.GetTokenInformation, W.BOOL, W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                            ctypes.POINTER(W.DWORD))


# ---------- processes ----------
def elevated(pid: int | None = None) -> bool:
    """Does the process (default: ours) run with administrator rights? A process that hides from us does."""
    h = OpenProcess(0x1000, False, pid) if pid else W.HANDLE(-1)      # QUERY_LIMITED · the current process
    if not h:
        return ctypes.get_last_error() == 5
    tok = W.HANDLE()
    try:
        if not _OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
            return ctypes.get_last_error() == 5
        v, n = W.DWORD(), W.DWORD()
        ok = _GetTokenInformation(tok, 20, ctypes.byref(v), 4, ctypes.byref(n))          # TokenElevation
        return bool(ok and v.value)
    finally:
        if tok:
            CloseHandle(tok)
        if pid:
            CloseHandle(h)


# ---------- windows ----------
_ENUM = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_sig(user32.EnumWindows, W.BOOL, _ENUM, W.LPARAM)
_sig(user32.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
_sig(user32.IsWindowVisible, W.BOOL, W.HWND)
_sig(user32.GetForegroundWindow, W.HWND)
_sig(user32.SendMessageTimeoutW, W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, ctypes.POINTER(W.WPARAM))
_sig(user32.AllowSetForegroundWindow, W.BOOL, W.DWORD)


def windows_of(pids: set[int]) -> list[tuple[int, int, bool]]:
    """Top-level windows of these processes: [(hwnd, pid, visible)]."""
    res = []

    def cb(hwnd, _):
        pid = W.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            res.append((hwnd, pid.value, bool(user32.IsWindowVisible(hwnd))))
        return True
    user32.EnumWindows(_ENUM(cb), 0)
    return res


def end_session(hwnd: int) -> None:
    """What Windows itself sends at sign-out: Qt apps save their state and quit, whatever their close button does."""
    r = W.WPARAM()
    for msg, w in ((0x0011, 0), (0x0016, 1)):         # WM_QUERYENDSESSION, WM_ENDSESSION
        user32.SendMessageTimeoutW(hwnd, msg, w, 0x1, 0x0002, 5000, ctypes.byref(r))      # CLOSEAPP, ABORTIFHUNG


# ---------- elevation ----------
class _SEI(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("fMask", W.ULONG), ("hwnd", W.HWND), ("lpVerb", W.LPCWSTR),
                ("lpFile", W.LPCWSTR), ("lpParameters", W.LPCWSTR), ("lpDirectory", W.LPCWSTR), ("nShow", ctypes.c_int),
                ("hInstApp", W.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", W.LPCWSTR), ("hkeyClass", W.HKEY),
                ("dwHotKey", W.DWORD), ("hIcon", W.HANDLE), ("hProcess", W.HANDLE)]


_sig(shell32.ShellExecuteExW, W.BOOL, ctypes.POINTER(_SEI))


def run_as_admin(exe: str, params: str, hwnd: int = 0) -> int:
    """Start exe elevated (Windows asks the user). Returns 0, or the Win32 error (1223: the user said no)."""
    ole32.CoInitializeEx(None, 0x2 | 0x4)
    try:
        sei = _SEI(cbSize=ctypes.sizeof(_SEI), fMask=0x40 | 0x100 | 0x400, hwnd=hwnd or None, lpVerb="runas",
                   lpFile=exe, lpParameters=params, nShow=0)
        if not shell32.ShellExecuteExW(ctypes.byref(sei)):
            return ctypes.get_last_error() or 1
        if sei.hProcess:
            CloseHandle(sei.hProcess)
        return 0
    finally:
        ole32.CoUninitialize()


# ---------- network adapters ----------
class _IfRow(ctypes.Structure):                         # MIB_IF_ROW2
    _fields_ = [("luid", U64), ("index", U32), ("guid", U8 * 16), ("alias", ctypes.c_wchar * 257),
                ("descr", ctypes.c_wchar * 257), ("addr_len", U32), ("addr", U8 * 32), ("perm", U8 * 32),
                ("mtu", U32), ("type", U32), ("tunnel", U32), ("media", U32), ("phys", U32), ("access", U32),
                ("direction", U32), ("flags", U8), ("oper", U32), ("admin", U32), ("connect", U32),
                ("net_guid", U8 * 16), ("conn_type", U32), ("tx", U64), ("rx", U64), ("counters", U64 * 18)]


@dataclass
class Adapter:
    index: int
    luid: int
    alias: str
    descr: str
    type: int                # 6 Ethernet · 71 Wi-Fi
    phys: int
    hardware: bool
    connector: bool
    up: bool
    guid: str


def adapters() -> list[Adapter]:
    tab = ctypes.c_void_p()
    if iphlpapi.GetIfTable2(ctypes.byref(tab)):
        return []
    try:
        n = U32.from_address(tab.value).value
        rows = (_IfRow * n).from_address(tab.value + 8)
        return [Adapter(r.index, r.luid, r.alias, r.descr, r.type, r.phys, bool(r.flags & 1), bool(r.flags & 4),
                        r.oper == 1, "{%s}" % str(uuid.UUID(bytes_le=bytes(r.guid))).upper())
                for r in rows if not r.flags & 2]                 # 2: filter drivers stacked on the real card
    finally:
        iphlpapi.FreeMibTable(tab)


class _IpIf(ctypes.Structure):                          # MIB_IPINTERFACE_ROW
    _fields_ = [("family", U16), ("luid", U64), ("index", U32), ("max_reasm", U32), ("identifier", U64),
                ("min_ra", U32), ("max_ra", U32), ("advertising", U8), ("forwarding", U8), ("weak_send", U8),
                ("weak_recv", U8), ("auto_metric", U8), ("nud", U8), ("managed", U8), ("other", U8),
                ("adv_default", U8), ("router_disc", U32), ("dad", U32), ("reachable", U32), ("retrans", U32),
                ("pmtu", U32), ("ll_behavior", U32), ("ll_timeout", U32), ("zones", U32 * 16), ("site_prefix", U32),
                ("metric", U32), ("mtu", U32), ("connected", U8), ("wake", U8), ("nd", U8), ("rd", U8),
                ("reach_time", U32), ("tx_off", U8), ("rx_off", U8), ("no_default", U8)]


def ip_metric(index: int, v6: bool = False) -> tuple[bool, int] | None:
    """(automatic, metric) of an adapter, or None when it has no IPv4 (IPv6)."""
    row = _IpIf()
    iphlpapi.InitializeIpInterfaceEntry(ctypes.byref(row))
    row.family, row.index = (23 if v6 else 2), index
    if iphlpapi.GetIpInterfaceEntry(ctypes.byref(row)):
        return None
    return bool(row.auto_metric), row.metric


def default_routes() -> list[tuple[int, int]]:
    """IPv4 default routes as [(total metric, adapter index)], best first."""
    size = W.ULONG(0)
    iphlpapi.GetIpForwardTable(None, ctypes.byref(size), False)
    buf = ctypes.create_string_buffer(size.value + 4096)
    size = W.ULONG(len(buf))
    if iphlpapi.GetIpForwardTable(buf, ctypes.byref(size), False):
        return []
    n = struct.unpack_from("<I", buf, 0)[0]
    res = []
    for i in range(n):                                  # MIB_IPFORWARDROW: 14 DWORDs; metric1 includes the adapter's
        r = struct.unpack_from("<14I", buf, 4 + 56 * i)
        if r[0] == 0 and r[1] == 0:
            res.append((r[9], r[4]))
    return sorted(res)


# ---------- Wi-Fi ----------
try:
    wlanapi = ctypes.WinDLL("wlanapi")
except OSError:                                         # Windows Server without the wireless service
    wlanapi = None


class _GUID(ctypes.Structure):
    _fields_ = [("b", U8 * 16)]


def _guid(text: str) -> _GUID:
    return _GUID((U8 * 16)(*uuid.UUID(text).bytes_le))


class _Wlan:
    def __enter__(self):
        self.h = W.HANDLE()
        v = W.DWORD()
        if not wlanapi or wlanapi.WlanOpenHandle(2, None, ctypes.byref(v), ctypes.byref(self.h)):
            raise OSError("no wireless service")
        return self.h

    def __exit__(self, *_a):
        wlanapi.WlanCloseHandle(self.h, None)


def wifi_now(guid: str) -> tuple[str, int | None]:
    """(network name, signal %). Windows hides both while location access is off: ("", None) then."""
    try:
        with _Wlan() as h:
            size, data, kind = W.DWORD(), ctypes.c_void_p(), W.DWORD()
            if wlanapi.WlanQueryInterface(h, ctypes.byref(_guid(guid)), 7, None, ctypes.byref(size),
                                          ctypes.byref(data), ctypes.byref(kind)):
                return "", None
            try:                                         # WLAN_CONNECTION_ATTRIBUTES
                raw = ctypes.string_at(data, size.value)
                n = struct.unpack_from("<I", raw, 520)[0]
                ssid = raw[524:524 + min(n, 32)].decode("utf-8", "replace")
                sig = struct.unpack_from("<I", raw, 576)[0]
                return ssid, sig if 0 < sig <= 100 else None
            finally:
                wlanapi.WlanFreeMemory(data)
    except OSError:
        return "", None


def wifi_profiles(guid: str) -> list[str]:
    """Saved networks of this card, the preferred one first."""
    try:
        with _Wlan() as h:
            p = ctypes.c_void_p()
            if wlanapi.WlanGetProfileList(h, ctypes.byref(_guid(guid)), None, ctypes.byref(p)):
                return []
            try:
                n = U32.from_address(p.value).value
                return [ctypes.wstring_at(p.value + 8 + i * 516) for i in range(n)]
            finally:
                wlanapi.WlanFreeMemory(p)
    except OSError:
        return []


def port_owner(port: int) -> int | None:
    """PID that listens on 127.0.0.1:port (or on every address)."""
    size = W.DWORD(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, socket.AF_INET, 3, 0)
    buf = ctypes.create_string_buffer(size.value + 1024)
    size = W.DWORD(len(buf))
    if iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0):
        return None
    n = struct.unpack_from("<I", buf, 0)[0]
    for i in range(n):
        _st, _la, lp, _ra, _rp, pid = struct.unpack_from("<6I", buf, 4 + 24 * i)
        if socket.ntohs(lp & 0xFFFF) == port:
            return pid
    return None
