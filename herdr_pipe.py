"""在进程内直接调用 herdr 命名管道（不起子进程）。复制自 herdr-session-parking/parking_rpc.py。"""
import json
import os
import time

DEFAULT_SOCKET = r"C:\Users\user\AppData\Roaming\herdr\herdr.sock"


def call(method, params=None, timeout=10):
    import pywintypes
    import win32event
    import win32file
    import win32pipe
    endpoint = os.environ.get("HERDR_SOCKET_PATH") or DEFAULT_SOCKET
    if not endpoint.startswith("\\\\.\\pipe\\"):
        endpoint = "\\\\.\\pipe\\" + endpoint
    deadline = time.monotonic() + timeout
    while True:
        try:
            handle = win32file.CreateFile(endpoint, 0xC0000000, 0, None, 3, 0x40000000, None)
            break
        except pywintypes.error as error:
            if error.winerror != 231 or time.monotonic() >= deadline:
                raise RuntimeError(f"herdr pipe unavailable ({error.winerror})") from error
            win32pipe.WaitNamedPipe(endpoint, max(1, int((deadline - time.monotonic()) * 1000)))

    def transfer(write=None):
        overlap = pywintypes.OVERLAPPED()
        overlap.hEvent = win32event.CreateEvent(None, True, False, None)
        try:
            if write is None:
                _, buffer = win32file.ReadFile(handle, 65536, overlap)
            else:
                win32file.WriteFile(handle, write, overlap)
                buffer = None
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            if win32event.WaitForSingleObject(overlap.hEvent, remaining) != 0:
                win32file.CancelIoEx(handle, overlap)
                raise RuntimeError("herdr pipe request timed out")
            size = win32file.GetOverlappedResult(handle, overlap, False)
            return bytes(buffer[:size]) if buffer is not None else None
        finally:
            overlap.hEvent.Close()

    try:
        transfer((json.dumps({"id": "reminder", "method": method, "params": params or {}}) + "\n").encode())
        data = b""
        while b"\n" not in data:
            chunk = transfer()
            if not chunk:
                raise RuntimeError("herdr pipe closed before reply")
            data += chunk
            if len(data) > 8 * 1024 * 1024:
                raise RuntimeError("herdr pipe response exceeds limit")
        response = json.loads(data.split(b"\n", 1)[0])
        if response.get("error"):
            raise RuntimeError(response["error"].get("message", "herdr request failed"))
        return response.get("result", {})
    finally:
        handle.Close()
