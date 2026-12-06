"""Native Win32 hotkeys, image clipboard and guarded input injection."""

import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import logging
import ntpath
import threading
import time

import cv2

from .hotkeys import parse_hotkey
from .target import ADDRESS_LABELS, ATTACHMENT_NAMES, BROWSERS, PROMPT_NAMES, conversation

LOGGER = logging.getLogger(__name__)
user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)


def declare(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args


declare(user, "RegisterHotKey", w.BOOL, w.HWND, c.c_int, w.UINT, w.UINT)
declare(user, "UnregisterHotKey", w.BOOL, w.HWND, c.c_int)
declare(user, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
declare(user, "GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
declare(user, "PostThreadMessageW", w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
declare(user, "GetForegroundWindow", w.HWND)
declare(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
declare(user, "OpenClipboard", w.BOOL, w.HWND)
declare(user, "EmptyClipboard", w.BOOL)
declare(user, "CloseClipboard", w.BOOL)
declare(user, "GetClipboardData", w.HANDLE, w.UINT)
declare(user, "SetClipboardData", w.HANDLE, w.UINT, w.HANDLE)
declare(user, "RegisterClipboardFormatW", w.UINT, w.LPCWSTR)
declare(user, "EnumClipboardFormats", w.UINT, w.UINT)
declare(user, "GetClipboardSequenceNumber", w.DWORD)
declare(user, "GetAsyncKeyState", w.SHORT, c.c_int)
declare(kernel, "GlobalAlloc", w.HGLOBAL, w.UINT, c.c_size_t)
declare(kernel, "GlobalLock", c.c_void_p, w.HGLOBAL)
declare(kernel, "GlobalUnlock", w.BOOL, w.HGLOBAL)
declare(kernel, "GlobalFree", w.HGLOBAL, w.HGLOBAL)
declare(kernel, "GlobalSize", c.c_size_t, w.HGLOBAL)
declare(kernel, "GetCurrentThreadId", w.DWORD)
declare(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
declare(kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
declare(kernel, "CloseHandle", w.BOOL, w.HANDLE)


class Hotkeys:
    def __init__(self, mappings, callback):
        self.mappings = mappings
        self.callback = callback
        self.errors = []
        self.thread_id = 0
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._listen, name="Win32 hotkeys", daemon=True)

    def start(self):
        self.thread.start()
        if not self.ready.wait(3):
            raise RuntimeError("The Windows hotkey thread did not start.")
        return self.errors

    def _listen(self):
        message = w.MSG()
        user.PeekMessageW(c.byref(message), None, 0, 0, 0)
        self.thread_id = kernel.GetCurrentThreadId()
        registered = {}
        try:
            for index, (action, value) in enumerate(self.mappings.items(), 1):
                try:
                    modifiers, key = parse_hotkey(value)
                    if not user.RegisterHotKey(None, index, modifiers | 0x4000, key):
                        raise ValueError(f"{value} is already reserved or in use.")
                    registered[index] = action
                except (TypeError, ValueError, AttributeError) as exc:
                    self.errors.append(str(exc))
            self.ready.set()
            while user.GetMessageW(c.byref(message), None, 0, 0) > 0:
                if message.message == 0x0312 and message.wParam in registered:
                    self.callback(registered[message.wParam], user.GetForegroundWindow(), time.perf_counter())
        finally:
            for index in registered:
                user.UnregisterHotKey(None, index)

    def close(self):
        if self.thread_id:
            user.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)


def _format(name):
    format_id = user.RegisterClipboardFormatW(name)
    if not format_id:
        raise c.WinError(c.get_last_error())
    return format_id


def encode_clipboard(image):
    # DIB needs an RGB-compatible BMP payload after its 14-byte file header.
    color = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if image.ndim == 2 else image
    png_ok, png = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    bmp_ok, bmp = cv2.imencode(".bmp", color)
    if not png_ok or not bmp_ok:
        raise RuntimeError("Could not encode clipboard image.")
    return png.tobytes(), bmp[14:].tobytes()


def publish_clipboard(hwnd, encoded, expected=None):
    png, dib = encoded
    entries = [(8, dib), (_format("PNG"), png),
               (_format("CanIncludeInClipboardHistory"), bytes(4)),
               (_format("CanUploadToCloudClipboard"), bytes(4))]
    return write_clipboard(hwnd, entries, expected)


def write_clipboard(hwnd, entries, expected=None):
    allocated = {}
    try:
        for format_id, data in entries:
            handle = kernel.GlobalAlloc(0x0002, len(data))
            if not handle:
                raise MemoryError("Could not allocate clipboard memory.")
            allocated[format_id] = handle
            address = kernel.GlobalLock(handle)
            if not address:
                raise c.WinError(c.get_last_error())
            try:
                c.memmove(address, data, len(data))
            finally:
                kernel.GlobalUnlock(handle)
        for _ in range(10):
            if user.OpenClipboard(hwnd):
                break
            time.sleep(.025)
        else:
            raise RuntimeError("The Windows clipboard is busy.")
        try:
            if expected is not None and user.GetClipboardSequenceNumber() != expected:
                raise RuntimeError("The clipboard changed during the benchmark.")
            if not user.EmptyClipboard():
                raise c.WinError(c.get_last_error())
            for format_id, handle in list(allocated.items()):
                if not user.SetClipboardData(format_id, handle):
                    raise c.WinError(c.get_last_error())
                del allocated[format_id]  # Windows owns the allocation after success.
        finally:
            user.CloseClipboard()
        return user.GetClipboardSequenceNumber()
    finally:
        for handle in allocated.values():
            kernel.GlobalFree(handle)


def snapshot_clipboard():
    """Copy HGLOBAL-backed formats for the opt-in benchmark."""
    if not user.OpenClipboard(None):
        raise RuntimeError("The clipboard is busy.")
    try:
        entries = []
        formats = []
        format_id = 0
        while True:
            format_id = user.EnumClipboardFormats(format_id)
            if not format_id:
                break
            formats.append(format_id)
        for format_id in formats:
            if format_id == 2 and (8 in formats or 17 in formats):
                continue  # Windows can regenerate CF_BITMAP from the preserved DIB.
            if format_id < 0xC000 and format_id not in (1, 4, 7, 8, 13, 15, 16, 17):
                raise RuntimeError("The clipboard has a format this benchmark cannot preserve.")
            handle = user.GetClipboardData(format_id)
            size = kernel.GlobalSize(handle) if handle else 0
            if not 0 < size <= 64 * 1024 * 1024:
                raise RuntimeError("The clipboard has data this benchmark cannot preserve.")
            address = kernel.GlobalLock(handle)
            if not address:
                raise RuntimeError("A clipboard item could not be preserved.")
            try:
                entries.append((format_id, c.string_at(address, size)))
            finally:
                kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()
    return user.GetClipboardSequenceNumber(), entries


def read_clipboard_image(name="PNG"):
    """Read a test image written by the native clipboard path."""
    if not user.OpenClipboard(None):
        raise RuntimeError("The clipboard is busy.")
    try:
        handle = user.GetClipboardData(_format(name) if name != "CF_DIB" else 8)
        address = kernel.GlobalLock(handle) if handle else None
        if not address:
            raise RuntimeError("No clipboard image in the requested format.")
        try:
            return c.string_at(address, kernel.GlobalSize(handle))
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()


class MouseInput(c.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class KeyInput(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD),
                ("extra", c.c_size_t)]


class InputData(c.Union):
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyInput)]


class Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("data", InputData)]


declare(user, "SendInput", w.UINT, w.UINT, c.POINTER(Input), c.c_int)


def send_keys(*keys):
    items = (Input * len(keys))()
    for index, (key, up) in enumerate(keys):
        items[index].type = 1
        items[index].data.keyboard = KeyInput(key, 0, 2 if up else 0, 0, 0)
    if user.SendInput(len(items), items, c.sizeof(Input)) != len(items):
        raise RuntimeError("Windows rejected input injection. Use browser and InkSync at the same privilege level.")


def modifiers_released():
    for _ in range(30):
        if not any(user.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
            return True
        time.sleep(.02)
    return False


def browser_process(hwnd):
    pid = w.DWORD()
    if not hwnd or not user.GetWindowThreadProcessId(hwnd, c.byref(pid)):
        return None
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        path = c.create_unicode_buffer(32768)
        length = w.DWORD(len(path))
        if kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(length)):
            if ntpath.basename(path.value).lower() in BROWSERS:
                return pid.value
        return None
    finally:
        kernel.CloseHandle(handle)


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    chat: str
    focus_id: tuple


class BrowserGuard:
    """Use Windows accessibility. Avoid browser scripting and focus changes."""

    def __init__(self):
        # Instantiate in the capture worker's COM apartment once.
        import comtypes
        import comtypes.client
        self.com = comtypes
        comtypes.CoInitialize()
        try:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as api
            self.api = api
            self.uia = comtypes.client.CreateObject(api.CUIAutomation8, interface=api.IUIAutomation)
            self.walker = self.uia.RawViewWalker
        except Exception:
            comtypes.CoUninitialize()
            raise
        self.unavailable = (AttributeError, OSError, TypeError, ValueError, comtypes.COMError)
        # Limit provider stalls if this optional interface is available.
        try:
            extended = self.uia.QueryInterface(api.IUIAutomation2)
            extended.ConnectionTimeout = 900
            extended.TransactionTimeout = 900
        except self.unavailable:
            LOGGER.debug("UI Automation timeout settings unavailable")

    def close(self):
        self.walker = None
        self.uia = None
        self.com.CoUninitialize()

    def condition(self, prop, value):
        return self.uia.CreatePropertyCondition(prop, value)

    def snapshot(self, hwnd):
        if not hwnd or hwnd != user.GetForegroundWindow():
            return None
        pid = browser_process(hwnd)
        if not pid:
            return None
        try:
            root = self.uia.ElementFromHandle(hwnd)
            url = self._address(root, pid)
            if not url:
                return None
            for attempt in range(4):
                focused = self.uia.GetFocusedElement()
                if focused.CurrentIsPassword or not focused.CurrentIsEnabled:
                    return None
                field, document = self._composer(focused)
                if field is not None or focused.CurrentControlType != self.api.UIA_PaneControlTypeId:
                    break
                if attempt < 3:
                    time.sleep(.07)  # Chromium enables the renderer tree lazily.
            if field is None:
                return None
            # The field must descend from this exact top-level browser window.
            ancestor = document
            for _ in range(36):
                if not ancestor:
                    return None
                if self.uia.CompareElements(ancestor, root):
                    break
                ancestor = self.walker.GetParentElement(ancestor)
            else:
                return None
            if hwnd != user.GetForegroundWindow():
                return None
            return Target(hwnd, pid, url, tuple(field.GetRuntimeId()))
        except self.unavailable:
            LOGGER.debug("Could not validate ChatGPT window", exc_info=True)
            return None

    def _composer(self, focused):
        field = None
        cursor = focused
        for _ in range(64):
            if not cursor:
                break
            if cursor.CurrentControlType == self.api.UIA_DocumentControlTypeId:
                return (field, cursor) if field is not None else (None, None)
            name = (cursor.CurrentName or "").strip().lower()
            # Some Chromium builds expose an unnamed contenteditable. Use its
            # accessibility AutomationId when the editable role is present.
            composer_id = (cursor.CurrentAutomationId or "") in ("prompt-textarea", "prompt-textarea-legacy")
            if (field is None and cursor.CurrentControlType in
                (self.api.UIA_EditControlTypeId, self.api.UIA_GroupControlTypeId) and
                (name in PROMPT_NAMES or composer_id)):
                field = cursor
            cursor = self.walker.GetParentElement(cursor)
        return None, None

    def _address(self, root, pid):
        api = self.api
        names = self.condition(api.UIA_NamePropertyId, ADDRESS_LABELS[0])
        for label in ADDRESS_LABELS[1:]:
            names = self.uia.CreateOrCondition(names, self.condition(api.UIA_NamePropertyId, label))
        editable = self.uia.CreateAndCondition(
            self.condition(api.UIA_ControlTypePropertyId, api.UIA_EditControlTypeId), names)
        elements = root.FindAll(api.TreeScope_Descendants, editable)
        for index in range(elements.Length):
            element = elements.GetElement(index)
            if element.CurrentProcessId != pid or element.CurrentIsOffscreen:
                continue
            cursor = self.walker.GetParentElement(element)
            inside_page = False
            for _ in range(36):
                if not cursor or self.uia.CompareElements(cursor, root):
                    break
                if cursor.CurrentControlType == api.UIA_DocumentControlTypeId:
                    inside_page = True
                    break
                cursor = self.walker.GetParentElement(cursor)
            else:
                continue
            if inside_page or not cursor:
                continue
            pattern = element.GetCurrentPattern(api.UIA_ValuePatternId)
            if pattern:
                value = pattern.QueryInterface(api.IUIAutomationValuePattern).CurrentValue
                if chat := conversation(value or ""):
                    return chat
        return None

    def attachments(self, target):
        if target is None or target != self.snapshot(target.hwnd):
            return set()
        try:
            _, document = self._composer(self.uia.GetFocusedElement())
            if not document:
                return set()
            api = self.api
            names = list(sorted(ATTACHMENT_NAMES))
            conditions = self.condition(api.UIA_NamePropertyId, names[0].capitalize())
            for name in names:
                for spelling in (name, name.capitalize()):
                    conditions = self.uia.CreateOrCondition(conditions, self.condition(api.UIA_NamePropertyId, spelling))
            elements = document.FindAll(api.TreeScope_Descendants, conditions)
            return {tuple(item.GetRuntimeId()) for i in range(elements.Length)
                    if not (item := elements.GetElement(i)).CurrentIsOffscreen}
        except self.unavailable:
            return set()

    def paste(self, target, sequence):
        if (target is None or not modifiers_released() or target != self.snapshot(target.hwnd)
                or target.hwnd != user.GetForegroundWindow() or sequence != user.GetClipboardSequenceNumber()):
            return False
        send_keys((0x11, False), (0x56, False), (0x56, True), (0x11, True))
        return True

    def submit(self, target, sequence, before, wait):
        # Give the browser time to accept the attachment. Require newly visible
        # accessibility evidence and revalidate the same composer before Enter.
        deadline = time.monotonic() + max(1, min(float(wait), 20))
        while time.monotonic() < deadline:
            time.sleep(.3)
            if sequence != user.GetClipboardSequenceNumber() or target != self.snapshot(target.hwnd):
                return False
            if self.attachments(target) - before:
                try:
                    _, document = self._composer(self.uia.GetFocusedElement())
                    api = self.api
                    buttons = self.uia.CreateOrCondition(
                        self.condition(api.UIA_NamePropertyId, "Send prompt"),
                        self.condition(api.UIA_NamePropertyId, "Send message"))
                    send = document.FindFirst(api.TreeScope_Descendants,
                        self.uia.CreateAndCondition(buttons,
                            self.condition(api.UIA_ControlTypePropertyId, api.UIA_ButtonControlTypeId)))
                    if (send and send.CurrentIsEnabled and not send.CurrentIsOffscreen
                            and modifiers_released() and target == self.snapshot(target.hwnd)
                            and sequence == user.GetClipboardSequenceNumber()
                            and user.GetForegroundWindow() == target.hwnd):
                        send_keys((0x0D, False), (0x0D, True))
                        return True
                except self.unavailable:
                    LOGGER.debug("Could not verify composer send control", exc_info=True)
        return False
