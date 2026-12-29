"""このアプリのメニューで、いま選んでいる項目を調べる。

Tk は、押せない項目を選んでいることを教えない（選んでいる項目が無いことになる）。Windows には残っている。
"""
import ctypes
import sys
from ctypes import wintypes

MF_BYPOSITION = 0x400
MF_HILITE = 0x80
NOT_FOUND = 0xFFFFFFFF


def highlighted_item(window: int, menu: int) -> int | None:
    """このアプリの window のメニューバーの、左から menu 番目（0 から）を開いて選んでいる項目の、上からの位置。"""
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32")
    user32.GetMenu.argtypes, user32.GetMenu.restype = [wintypes.HWND], wintypes.HMENU
    user32.GetSubMenu.argtypes, user32.GetSubMenu.restype = [wintypes.HMENU, ctypes.c_int], wintypes.HMENU
    user32.GetMenuItemCount.argtypes, user32.GetMenuItemCount.restype = [wintypes.HMENU], ctypes.c_int
    user32.GetMenuState.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    user32.GetMenuState.restype = wintypes.UINT

    def is_highlighted(handle: int, index: int) -> bool:
        state = user32.GetMenuState(handle, index, MF_BYPOSITION)
        return state != NOT_FOUND and bool(state & MF_HILITE)

    bar = user32.GetMenu(window)
    if not bar or not is_highlighted(bar, menu) or not (opened := user32.GetSubMenu(bar, menu)):
        return None
    return next((index for index in range(user32.GetMenuItemCount(opened)) if is_highlighted(opened, index)), None)
