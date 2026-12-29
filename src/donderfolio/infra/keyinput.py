"""キーボードの入力を受け取る（`/input/` の打鍵表示と、スクリーンショットのキー用）。Windows の Raw Input を使う。

**キーボードフックは使わない。** フックは
全アプリのキー入力がこちらの処理を通ってから先へ進むので、ここが遅れると
**PC 全体のキー入力（ゲームを含む）が遅れる**。Raw Input は OS から写しを
受け取るだけで、ゲームへの入力の流れには挟まらない。

- 画面に出ない受信専用のウィンドウ（message-only window）を作り、`RIDEV_INPUTSINK` で
  **前面にいなくても**キーボードの通知を受け取る（ゲームが前面のときに要る）
- 受け取ったら、呼ぶ側が渡した**仮想キーコードの集合に入っているかだけ**を見て、
  入っていなければ何もせずに捨てる。割り当て以外のキーは記録も通知もしない
- ウィンドウとメッセージループは専用のスレッドに置く。コールバックはそのスレッドで
  呼ばれるので、**軽い処理だけにすること**（配信への受け渡しと、押されたことを伝えるだけ）
- Raw Input の登録は、1 つのプロセスで 1 つだけ。**RawKeyboard を 2 つ同時に動かさない。**
  使う側が 2 つ以上あるときは、`adapters/keyboard.py` の SharedKeyboard で分ける
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
RID_INPUT = 0x10000003
RIM_TYPEKEYBOARD = 1
RIDEV_INPUTSINK = 0x00000100
RIDEV_REMOVE = 0x00000001
RI_KEY_BREAK = 0x01
HWND_MESSAGE = wintypes.HWND(-3)
USAGE_PAGE_GENERIC, USAGE_KEYBOARD = 0x01, 0x06

LRESULT = ctypes.c_ssize_t
# Windows 以外でも import だけはできるようにする（テストのため）
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = _FUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                     wintypes.LPARAM)


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT),
                ("Reserved", wintypes.USHORT), ("VKey", wintypes.USHORT),
                ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("keyboard", RAWKEYBOARD)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


def _dlls():
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    u.RegisterClassExW.restype = wintypes.ATOM
    u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT,
                                          wintypes.UINT]
    u.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                  ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    u.GetRawInputData.restype = wintypes.UINT
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                              wintypes.UINT]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k.GetModuleHandleW.restype = wintypes.HMODULE
    return u, k


class RawKeyboard:
    """`on_key(vkey, pressed)` を、`vkeys` に入っているキーについてだけ呼ぶ。

    `vkeys` は、動いている間も別の集合に入れ替えてよい。

        kb = RawKeyboard({0x44, 0x46, 0x4A, 0x4B}, on_key).start()
        ...
        kb.stop()
    """

    CLASS_NAME = "donderfolio-rawinput"

    def __init__(self, vkeys, on_key, log=None):
        self.vkeys = frozenset(vkeys)
        self.on_key = on_key
        self.log = log or (lambda msg: None)
        self._thread = None
        self._tid = None
        self._ready = threading.Event()
        self._error = None

    def start(self, timeout=5.0):
        self._thread = threading.Thread(target=self._run, name="donderfolio-keys", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("キー入力の受け取りを始められませんでした")
        if self._error:
            raise self._error
        return self

    def stop(self, timeout=2.0):
        if self._tid:
            u, _ = _dlls()
            u.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout)
        self._thread = self._tid = None

    # ---- ここから下は専用スレッド ----

    def _run(self):
        u, k = _dlls()
        hinst = k.GetModuleHandleW(None)
        buf = RAWINPUT()
        size_header = ctypes.sizeof(RAWINPUTHEADER)
        on_key = self.on_key

        def wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_INPUT:
                size = wintypes.UINT(ctypes.sizeof(buf))
                got = u.GetRawInputData(lparam, RID_INPUT, ctypes.byref(buf),
                                        ctypes.byref(size), size_header)
                if got != 0xFFFFFFFF and buf.header.dwType == RIM_TYPEKEYBOARD:
                    vk = buf.keyboard.VKey
                    if vk in self.vkeys:    # **割り当て以外はここで捨てる**
                        try:
                            on_key(vk, not (buf.keyboard.Flags & RI_KEY_BREAK))
                        except Exception:  # noqa: BLE001 - 表示のために入力を止めない
                            pass
                return u.DefWindowProcW(hwnd, msg, wparam, lparam)
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        proc = WNDPROC(wndproc)      # 参照を持っておく（GC されると落ちる）
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.lpszClassName = self.CLASS_NAME
        hwnd = None
        try:
            if not u.RegisterClassExW(ctypes.byref(wc)) and ctypes.get_last_error() != 1410:
                raise OSError(f"RegisterClassExW に失敗しました ({ctypes.get_last_error()})")
            hwnd = u.CreateWindowExW(0, self.CLASS_NAME, self.CLASS_NAME, 0, 0, 0, 0, 0,
                                     HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                raise OSError(f"CreateWindowExW に失敗しました ({ctypes.get_last_error()})")
            dev = RAWINPUTDEVICE(USAGE_PAGE_GENERIC, USAGE_KEYBOARD, RIDEV_INPUTSINK, hwnd)
            if not u.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev)):
                raise OSError(f"RegisterRawInputDevices に失敗しました ({ctypes.get_last_error()})")
            self._tid = threading.get_native_id()
        except Exception as e:  # noqa: BLE001 - start() の呼び手へ運ぶ
            self._error = e
            self._ready.set()
            if hwnd:
                u.DestroyWindow(hwnd)
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        finally:
            off = RAWINPUTDEVICE(USAGE_PAGE_GENERIC, USAGE_KEYBOARD, RIDEV_REMOVE, None)
            u.RegisterRawInputDevices(ctypes.byref(off), 1, ctypes.sizeof(off))
            u.DestroyWindow(hwnd)
            u.UnregisterClassW(self.CLASS_NAME, hinst)
