"""Herdr 聚合提醒的可视化「震动」提醒（Windows）。

Herdr 本身没有闪烁/震动能力（`herdr notification show` 只有 --sound/--position），
所以对承载 Herdr TUI 的宿主窗口（本机为 Windows Terminal）做持续提醒：

- 后台线程按间隔重复「闪烁 + 小幅横向抖动」，**直到该窗口获得焦点为止**
  （`GetForegroundWindow() == hwnd`）；默认不超时，窗口关闭或被新提醒替换时停止；
- 闪烁使用 `FLASHW_ALL | FLASHW_TIMERNOFG`，即一直闪到窗口进入前台，停止时发 `FLASHW_STOP`；
- 抖动只改位置不改尺寸（不触发终端 reflow/SIGWINCH），每步校验 `SetWindowPos`，
  并在 finally 里精确还原；若窗口在动画期间被用户/其它程序移动，立即中止且不复位；
- 窗口匹配失败即不动任何窗口（宁可不震，也不能震错窗口）。

任何失败都只返回错误信息，不影响通知与声音流程。
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from ctypes import wintypes
from typing import Any

if os.name != "nt":  # pragma: no cover - 非 Windows 直接不可用，由调用方 except ImportError 兜底
    raise ImportError("window_alert requires Windows")

USER32 = ctypes.WinDLL("user32", use_last_error=True)
KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)

SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
FLASHW_STOP = 0x00000000
FLASHW_CAPTION = 0x00000001
FLASHW_TRAY = 0x00000002
FLASHW_ALL = FLASHW_CAPTION | FLASHW_TRAY
FLASHW_TIMERNOFG = 0x0000000C
GW_OWNER = 4
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

DEFAULT_ATTENTION_INTERVAL_SECONDS = 4.0
DEFAULT_ATTENTION_MAX_SECONDS = 0.0
DEFAULT_AMPLITUDE = 14
DEFAULT_CYCLES = 3
DEFAULT_SHAKE_DELAY_SECONDS = 0.035

HERDR_HOST_CLASSES = {"CASCADIA_HOSTING_WINDOW_CLASS"}
HERDR_HOST_PROCESSES = {
    "windowsterminal.exe",
    "windowsterminalpreview.exe",
    "conemu64.exe",
    "conemu.exe",
    "mintty.exe",
    "wezterm-gui.exe",
}
HERDR_TITLE_RE = re.compile(r"^(?P<host>[^\s:]{2,64}):\s*\S")
HERDR_COMPAT_TITLE = "Herdr \u00b7 \u8f93\u5165\u6cd5\u517c\u5bb9"


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class FLASHWINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND),
                ("dwFlags", wintypes.UINT), ("uCount", wintypes.UINT),
                ("dwTimeout", wintypes.UINT)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

USER32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
USER32.EnumWindows.restype = wintypes.BOOL
USER32.IsWindowVisible.argtypes = [wintypes.HWND]
USER32.IsWindowVisible.restype = wintypes.BOOL
USER32.IsWindow.argtypes = [wintypes.HWND]
USER32.IsWindow.restype = wintypes.BOOL
USER32.GetForegroundWindow.argtypes = []
USER32.GetForegroundWindow.restype = wintypes.HWND
USER32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
USER32.GetWindow.restype = wintypes.HWND
USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
USER32.GetWindowTextLengthW.restype = ctypes.c_int
USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER32.GetWindowTextW.restype = ctypes.c_int
USER32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER32.GetClassNameW.restype = ctypes.c_int
USER32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
USER32.GetWindowThreadProcessId.restype = wintypes.DWORD
USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
USER32.GetWindowRect.restype = wintypes.BOOL
USER32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
USER32.SetWindowPos.restype = wintypes.BOOL
USER32.IsIconic.argtypes = [wintypes.HWND]
USER32.IsIconic.restype = wintypes.BOOL
USER32.IsZoomed.argtypes = [wintypes.HWND]
USER32.IsZoomed.restype = wintypes.BOOL
USER32.FlashWindowEx.argtypes = [ctypes.POINTER(FLASHWINFO)]
USER32.FlashWindowEx.restype = wintypes.BOOL

KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
KERNEL32.OpenProcess.restype = wintypes.HANDLE
KERNEL32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
KERNEL32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
KERNEL32.CreateEventW.restype = wintypes.HANDLE
KERNEL32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
KERNEL32.WaitForSingleObject.restype = wintypes.DWORD
KERNEL32.GetTickCount.restype = wintypes.DWORD
USER32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
USER32.RegisterWindowMessageW.restype = wintypes.UINT
USER32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
KERNEL32.CloseHandle.restype = wintypes.BOOL


def _window_text(hwnd: int) -> str:
    length = USER32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 2)
    USER32.GetWindowTextW(hwnd, buffer, length + 2)
    return buffer.value


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    USER32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _process_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.basename(buffer.value)
        return ""
    finally:
        KERNEL32.CloseHandle(handle)


def _top_level_windows() -> list[dict[str, Any]]:
    """可见、无属主、且属于已知终端宿主进程的顶层窗口。"""
    windows: list[dict[str, Any]] = []

    def collect(hwnd: int, _param: int) -> bool:
        if not USER32.IsWindowVisible(hwnd) or USER32.GetWindow(hwnd, GW_OWNER):
            return True
        class_name = _class_name(hwnd)
        process = _process_name(hwnd)
        if class_name in HERDR_HOST_CLASSES or process.lower() in HERDR_HOST_PROCESSES:
            title = _window_text(hwnd)
            windows.append({
                "hwnd": int(hwnd),
                "title": title,
                "class": class_name,
                "process": process,
                "herdr_title": bool(HERDR_TITLE_RE.match(title)),
            })
        return True

    USER32.EnumWindows(WNDENUMPROC(collect), 0)
    return windows


def find_herdr_window(title_contains: str = "") -> tuple[dict[str, Any] | None, str]:
    """唯一匹配才返回窗口；返回 (窗口|None, 失败原因)。

    匹配顺序：显式配置的标题子串（rule.ui_alert_window）→ 形如 "<主机名>: <工作区>" 的宿主标题。
    0 个或多个匹配都视为失败，不移动任何窗口。
    """
    windows = _top_level_windows()
    if title_contains:
        needle = str(title_contains).casefold()
        matches = [window for window in windows if needle in window["title"].casefold()]
        if len(matches) == 1:
            return matches[0], ""
        if not matches:
            return None, f"no window title contains {title_contains!r}"
        return None, f"ambiguous match for {title_contains!r}: {[w['title'] for w in matches]}"

    host = os.environ.get("COMPUTERNAME", "").strip().casefold()
    matches = []
    for window in windows:
        if window["title"] == HERDR_COMPAT_TITLE:
            matches.append(window)
            continue
        match = HERDR_TITLE_RE.match(window["title"])
        if not match:
            continue
        if host and match.group("host").casefold() != host:
            continue
        matches.append(window)
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, "no herdr host window found"
    return None, f"ambiguous herdr host windows: {[w['title'] for w in matches]}"


def is_foreground(hwnd: int) -> bool:
    return int(USER32.GetForegroundWindow() or 0) == int(hwnd)


def flash(hwnd: int, count: int = 5) -> bool:
    """固定次数闪烁；返回值是调用前窗口是否处于活动状态（Win32 语义），不代表成功。"""
    info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), wintypes.HWND(hwnd), FLASHW_ALL, int(count), 0)
    return bool(USER32.FlashWindowEx(ctypes.byref(info)))


def flash_until_focus(hwnd: int) -> bool:
    """闪烁直到窗口进入前台（FLASHW_TIMERNOFG）或调用 stop_flash。"""
    info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), wintypes.HWND(hwnd),
                      FLASHW_ALL | FLASHW_TIMERNOFG, 0, 0)
    return bool(USER32.FlashWindowEx(ctypes.byref(info)))


def stop_flash(hwnd: int) -> bool:
    info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), wintypes.HWND(hwnd), FLASHW_STOP, 0, 0)
    return bool(USER32.FlashWindowEx(ctypes.byref(info)))


def shake(hwnd: int, amplitude: int = DEFAULT_AMPLITUDE, cycles: int = DEFAULT_CYCLES,
          delay: float = DEFAULT_SHAKE_DELAY_SECONDS) -> tuple[bool, bool, str]:
    """横向抖动一次；返回 (是否真的移动过, 是否已还原到原位, 错误说明)。"""
    flags = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
    if USER32.IsIconic(hwnd):
        return False, False, "window minimized"

    rect = RECT()
    if not USER32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False, False, "GetWindowRect failed"
    origin = (rect.left, rect.top)

    offsets: list[int] = []
    for index in range(max(1, cycles)):
        offsets.extend((-amplitude, amplitude) if index % 2 == 0 else (amplitude, -amplitude))
    offsets.append(0)

    expected = origin
    moved = False
    try:
        for offset in offsets:
            current = RECT()
            if not USER32.GetWindowRect(hwnd, ctypes.byref(current)):
                return moved, False, "GetWindowRect failed during alert"
            if (current.left, current.top) != expected:
                return moved, False, "window position changed during alert; shake aborted"
            target = (origin[0] + offset, origin[1])
            if not USER32.SetWindowPos(hwnd, None, target[0], target[1], 0, 0, flags):
                return moved, False, "SetWindowPos failed"
            expected = target
            if offset:
                moved = True
            time.sleep(delay)
        return moved, expected == origin, ""
    finally:
        if expected != origin:
            # 只在窗口仍停在我们最后放置的位置时复位，避免覆盖用户移动。
            current = RECT()
            if (USER32.GetWindowRect(hwnd, ctypes.byref(current))
                    and (current.left, current.top) == expected):
                USER32.SetWindowPos(hwnd, None, origin[0], origin[1], 0, 0, flags)


class _AttentionState:
    """当前持续提醒的状态（线程安全）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.stop_event: threading.Event | None = None
        self.thread: threading.Thread | None = None
        self.window: dict[str, Any] | None = None
        self.interval_seconds = 0.0
        self.max_seconds = 0.0
        self.started_at = 0.0
        self.stopped_at = 0.0
        self.flashes = 0
        self.shakes = 0
        self.reason = ""
        self.error = ""

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": bool(self.thread and self.thread.is_alive()),
                "window": int((self.window or {}).get("hwnd", 0)),
                "title": str((self.window or {}).get("title", "")),
                "interval_seconds": self.interval_seconds,
                "max_seconds": self.max_seconds,
                "default_max_seconds": DEFAULT_ATTENTION_MAX_SECONDS,
                "started_at": self.started_at,
                "stopped_at": self.stopped_at,
                "flashes": self.flashes,
                "shakes": self.shakes,
                "reason": self.reason,
                "error": self.error,
            }

    def cancel(self, reason: str) -> None:
        with self._lock:
            if self.stop_event is not None and not self.stop_event.is_set():
                self.reason = reason
                self.stop_event.set()


_ATTENTION = _AttentionState()


def attention_state() -> dict[str, Any]:
    return _ATTENTION.state()


def stop_attention(reason: str = "stopped") -> None:
    _ATTENTION.cancel(reason)


CUE_MESSAGE = USER32.RegisterWindowMessageW("FocusFlowHerdrCue")
ACK_EVENT = "Local\\HerdrReminderAck"
LATE_SECONDS = 180          # 人在电脑前又拖了这么久：晃得更厉害，小卡变橙换一句话
LATE_AMPLITUDE, LATE_CYCLES = 26, 5


def send_cue(hwnd: int, late: bool = False) -> None:
    """让侧键脚本（mouse-next-pending）在晃着的窗口上贴「按住后退侧键」；hwnd=0 = 收起来。脚本没开就没人理，不影响提醒。"""
    USER32.PostMessageW(wintypes.HWND(0xFFFF), CUE_MESSAGE, hwnd, int(late))


def user_idle_seconds() -> float:
    class LastInput(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not USER32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((KERNEL32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000


def listen_for_ack() -> None:
    """他按住后退侧键跳走了：马上停晃。平时睡在事件上，不轮询。"""
    handle = KERNEL32.CreateEventW(None, False, False, ACK_EVENT)
    if not handle:
        return

    def wait() -> None:
        while KERNEL32.WaitForSingleObject(handle, 0xFFFFFFFF) == 0:
            stop_attention("jumped")

    threading.Thread(target=wait, name="herdr-ack", daemon=True).start()


def _run_attention(window: dict[str, Any], rule: dict[str, Any], state: _AttentionState,
                   stop_event: threading.Event, log: Any) -> None:
    hwnd = int(window["hwnd"])
    interval = state.interval_seconds
    max_seconds = state.max_seconds
    amplitude = int(rule.get("ui_alert_amplitude", DEFAULT_AMPLITUDE) or DEFAULT_AMPLITUDE)
    cycles = int(rule.get("ui_alert_cycles", DEFAULT_CYCLES) or DEFAULT_CYCLES)
    delay = float(rule.get("ui_alert_shake_delay", DEFAULT_SHAKE_DELAY_SECONDS) or 0.0)
    started = time.monotonic()
    waited = 0.0
    reason = ""
    error = ""
    try:
        while True:
            if stop_event.is_set():
                reason = state.reason or "replaced"
                break
            if not USER32.IsWindow(hwnd):
                reason = "window closed"
                break
            if is_foreground(hwnd):
                reason = "focused"
                break
            if max_seconds > 0 and time.monotonic() - started >= max_seconds:
                reason = "timeout"
                break
            late = waited >= LATE_SECONDS
            send_cue(hwnd, late)
            try:
                flash_until_focus(hwnd)
            except Exception as exc:  # noqa: BLE001
                error = error or f"flash failed: {exc}"
                if log is not None:
                    log("flash failed")
            with state._lock:
                state.flashes += 1
            try:
                # 最小化不代表用户确认；保留闪烁，恢复窗口后再继续震动。
                if USER32.IsIconic(hwnd):
                    moved, shake_error = False, ""
                else:
                    moved, _restored, shake_error = shake(
                        hwnd, amplitude=max(amplitude, LATE_AMPLITUDE) if late else amplitude,
                        cycles=max(cycles, LATE_CYCLES) if late else cycles, delay=delay,
                    )
            except Exception as exc:  # noqa: BLE001
                reason = f"shake failed: {exc}"
                if log is not None:
                    log("shake failed")
                break
            if moved:
                with state._lock:
                    state.shakes += 1
            if shake_error:
                # 2026-10-31：窗口被外部移动/系统拒绝时只跳过本轮抖动，
                # 提醒必须持续到窗口获得焦点为止，不能因一次抖动失败就整体中止。
                with state._lock:
                    state.error = shake_error
            if user_idle_seconds() < 60:
                waited += interval  # 人不在的时间不算拖
            if stop_event.wait(interval):
                reason = state.reason or "replaced"
                break
    finally:
        if reason != "replaced":
            send_cue(0)
        if log is not None:
            log(f"attention ended: {reason or error} after {time.monotonic() - started:.0f}s")
        if USER32.IsWindow(hwnd):
            try:
                stop_flash(hwnd)
            except Exception as exc:  # noqa: BLE001
                if log is not None:
                    log("stop_flash failed")
        with state._lock:
            state.stopped_at = time.time()
            state.reason = reason
            state.error = error


def start_attention(rule: dict[str, Any] | None = None, log: Any = None,
                    window: dict[str, Any] | None = None) -> dict[str, Any]:
    """启动持续提醒（非阻塞）：默认抖动+闪烁直到窗口获得焦点或被确认。

    返回起始状态，用于记录；不抛异常。若窗口已在焦点内则不启动。
    """
    rule = rule or {}
    result: dict[str, Any] = {
        "window": 0,
        "title": "",
        "attention": "",
        "interval_seconds": 0.0,
        "max_seconds": 0.0,
        "error": "",
    }
    try:
        if window is None:
            window, error = find_herdr_window(str(rule.get("ui_alert_window", "")).strip())
            if window is None:
                result["error"] = error
                return result
        result["window"] = int(window["hwnd"])
        result["title"] = str(window.get("title", ""))
        if is_foreground(int(window["hwnd"])):
            result["attention"] = "already_focused"
            return result

        interval = max(0.5, float(rule.get("ui_alert_interval_seconds", DEFAULT_ATTENTION_INTERVAL_SECONDS)
                                  or DEFAULT_ATTENTION_INTERVAL_SECONDS))
        max_seconds = float(rule.get("ui_alert_max_seconds", DEFAULT_ATTENTION_MAX_SECONDS) or 0.0)
        max_seconds = max(interval, max_seconds) if max_seconds > 0 else 0.0
        _ATTENTION.cancel("replaced")
        stop_event = threading.Event()
        with _ATTENTION._lock:
            _ATTENTION.stop_event = stop_event
            _ATTENTION.window = window
            _ATTENTION.interval_seconds = interval
            _ATTENTION.max_seconds = max_seconds
            _ATTENTION.started_at = time.time()
            _ATTENTION.stopped_at = 0.0
            _ATTENTION.flashes = 0
            _ATTENTION.shakes = 0
            _ATTENTION.reason = ""
            _ATTENTION.error = ""
        thread = threading.Thread(
            target=_run_attention,
            args=(window, rule, _ATTENTION, stop_event, log),
            name="herdr-ui-attention",
            daemon=True,
        )
        with _ATTENTION._lock:
            _ATTENTION.thread = thread
        thread.start()
        result["attention"] = "started"
        result["interval_seconds"] = interval
        result["max_seconds"] = max_seconds
        return result
    except Exception as exc:  # noqa: BLE001 - 视觉提示不能影响主流程
        result["error"] = str(exc)
        return result


def alert(rule: dict[str, Any] | None = None, log: Any = None) -> dict[str, Any]:
    """同步单次提示（闪烁一次 + 抖动一轮 + 持续闪烁直到焦点）。用于手动验证。"""
    rule = rule or {}
    result: dict[str, Any] = {
        "window": 0, "title": "", "flash_requested": False, "window_was_active": None,
        "shake_moved": False, "shake_restored": False, "error": "",
    }
    window, error = find_herdr_window(str(rule.get("ui_alert_window", "")).strip())
    if window is None:
        result["error"] = error
        return result
    result["window"] = window["hwnd"]
    result["title"] = window["title"]
    try:
        result["window_was_active"] = flash_until_focus(window["hwnd"])
        result["flash_requested"] = True
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"flash failed: {exc}"
    try:
        amplitude = int(rule.get("ui_alert_amplitude", DEFAULT_AMPLITUDE) or DEFAULT_AMPLITUDE)
        moved, restored, shake_error = shake(window["hwnd"], amplitude=amplitude)
        result["shake_moved"] = moved
        result["shake_restored"] = restored
        if shake_error:
            result["error"] = f"{result['error']}; {shake_error}".strip("; ")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{result['error']}; shake failed: {exc}".strip("; ")
    return result


if __name__ == "__main__":  # 手动验证：python window_alert.py ["窗口标题包含"] ["振幅"]
    import json
    import logging
    import sys

    logging.basicConfig(level=logging.INFO)
    rule_args = {
        "ui_alert_window": sys.argv[1] if len(sys.argv) > 1 else "",
        "ui_alert_amplitude": int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_AMPLITUDE,
    }
    print(json.dumps(alert(rule_args, logging.getLogger("window_alert")), ensure_ascii=False))
