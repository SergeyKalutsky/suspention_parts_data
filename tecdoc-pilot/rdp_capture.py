"""Read the displayed pixels of the Autopoisk Remote Desktop client."""

import ctypes as ct
from ctypes import wintypes as wt
import struct


WIDTH, HEIGHT = 1920, 1080
TAB_POINTS = (
    (45, "technical"), (263, "unsupported"), (475, "unsupported"),
    (645, "oe"), (894, "fitment"), (1055, "analogues"),
)


def windows_api(library, name, result, *arguments):
    func = getattr(library, name)
    func.argtypes = arguments
    func.restype = result
    return func


def capture():
    user, gdi = ct.WinDLL("user32", use_last_error=True), ct.WinDLL("gdi32", use_last_error=True)
    handle, integer = wt.HANDLE, ct.c_int
    callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    enum = windows_api(user, "EnumWindows", wt.BOOL, callback, wt.LPARAM)
    visible = windows_api(user, "IsWindowVisible", wt.BOOL, wt.HWND)
    minimized = windows_api(user, "IsIconic", wt.BOOL, wt.HWND)
    title = windows_api(user, "GetWindowTextW", integer, wt.HWND, wt.LPWSTR, integer)
    client_rect = windows_api(user, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
    to_screen = windows_api(user, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
    window_at = windows_api(user, "WindowFromPoint", wt.HWND, wt.POINT)
    ancestor = windows_api(user, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)

    targets = []

    @callback
    def find(window, _):
        label = ct.create_unicode_buffer(512)
        title(window, label, len(label))
        if label.value.startswith("Autopoisk") and "autopoisk.vin:" in label.value.lower():
            targets.append(window)
        return True

    enum(find, 0)
    if len(targets) != 1 or not visible(targets[0]) or minimized(targets[0]):
        raise ValueError("Open one visible Autopoisk Remote Desktop window.")
    window = targets[0]
    rect, origin = wt.RECT(), wt.POINT(0, 0)
    if not client_rect(window, ct.byref(rect)) or not to_screen(window, ct.byref(origin)):
        raise OSError("Could not locate the Autopoisk screen.")
    size = (rect.right, rect.bottom)
    if size != (WIDTH, HEIGHT):
        raise ValueError(f"Autopoisk is {size[0]} × {size[1]}. Use the 1920 × 1080 layout.")
    # Check that the key table areas are on the target window before reading pixels.
    for x, y in ((35, 285), (WIDTH // 2, HEIGHT // 2), (WIDTH - 36, HEIGHT - 48)):
        point = wt.POINT(origin.x + x, origin.y + y)
        if ancestor(window_at(point), 2) != window:
            raise ValueError("Expose the Autopoisk window and move other windows away from it.")

    get_dc = windows_api(user, "GetDC", handle, wt.HWND)
    release_dc = windows_api(user, "ReleaseDC", integer, wt.HWND, handle)
    create_dc = windows_api(gdi, "CreateCompatibleDC", handle, handle)
    delete_dc = windows_api(gdi, "DeleteDC", wt.BOOL, handle)
    create_bitmap = windows_api(gdi, "CreateCompatibleBitmap", handle, handle, integer, integer)
    select_object = windows_api(gdi, "SelectObject", handle, handle, handle)
    delete_object = windows_api(gdi, "DeleteObject", wt.BOOL, handle)
    copy = windows_api(gdi, "BitBlt", wt.BOOL, handle, integer, integer, integer, integer,
                       handle, integer, integer, wt.DWORD)
    print_window = windows_api(user, "PrintWindow", wt.BOOL, wt.HWND, handle, wt.UINT)
    get_pixels = windows_api(gdi, "GetDIBits", integer, handle, handle, wt.UINT, wt.UINT,
                             ct.c_void_p, ct.c_void_p, wt.UINT)
    pixels = ct.create_string_buffer(WIDTH * HEIGHT * 3)
    header = ct.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, WIDTH, -HEIGHT, 1, 24,
                                                 0, len(pixels), 0, 0, 0, 0))
    desktop = get_dc(None)
    memory = bitmap = old = None
    try:
        if not desktop:
            raise OSError("Could not read the Windows desktop.")
        memory = create_dc(desktop)
        bitmap = create_bitmap(desktop, WIDTH, HEIGHT)
        if not memory or not bitmap:
            raise OSError("Could not allocate a screenshot bitmap.")
        old = select_object(memory, bitmap)
        if not old:
            raise OSError("Could not select the screenshot bitmap.")
        if not (
            copy(memory, 0, 0, WIDTH, HEIGHT, desktop, origin.x, origin.y, 0x40CC0020)
            or copy(memory, 0, 0, WIDTH, HEIGHT, desktop, origin.x, origin.y, 0x00CC0020)
            or print_window(window, memory, 3)
        ):
            raise OSError("Could not capture the Autopoisk window.")
        select_object(memory, old)
        old = None
        if get_pixels(memory, bitmap, 0, HEIGHT, pixels, header, 0) != HEIGHT:
            raise OSError("Could not read the complete Autopoisk screenshot.")
    finally:
        if old:
            select_object(memory, old)
        if bitmap:
            delete_object(bitmap)
        if memory:
            delete_dc(memory)
        if desktop:
            release_dc(None, desktop)

    raw = pixels.raw
    if not any(raw):
        raise ValueError("Autopoisk returned a black screenshot. Restore the remote window and try again.")
    bmp = struct.pack("<2sIHHI", b"BM", 54 + len(raw), 0, 0, 54) + header.raw[:40] + raw
    return bmp, detect_tab(raw)


def detect_tab(pixels):
    def blue(x, y):
        index = (WIDTH * y + x) * 3
        b, g, r = pixels[index:index + 3]
        return 20 <= r <= 85 and 88 <= g <= 155 and 141 <= b <= 209 and b > g + 25

    for y in range(40, 260):
        # A long blue border below the tabs distinguishes them from header buttons.
        if not (blue(1170, y) and blue(1780, y)):
            continue
        matches = [tab for x, tab in TAB_POINTS if sum(blue(x, y - d) for d in range(6, 25)) >= 15]
        if len(matches) == 1:
            return matches[0]
    return None
