"""Store the USB pairing key under the current Windows account."""

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import re
import tempfile

from .config import HOME

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class PairingError(RuntimeError):
    pass


def normalize_key(value):
    key = re.sub(r"[\s-]", "", value).lower()
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise PairingError("Enter the 32 hexadecimal characters shown in the phone app.")
    return key


class DataBlob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.POINTER(c.c_ubyte))]


def protect(data, *, decrypt=False):
    crypt = c.WinDLL("crypt32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = (c.POINTER(DataBlob), c.c_void_p if decrypt else w.LPCWSTR,
                          c.c_void_p, c.c_void_p, c.c_void_p, w.DWORD, c.POINTER(DataBlob))
    operation.restype = w.BOOL
    kernel.LocalFree.argtypes = (c.c_void_p,)
    kernel.LocalFree.restype = c.c_void_p
    buffer = (c.c_ubyte * len(data)).from_buffer_copy(data)
    source = DataBlob(len(data), buffer)
    target = DataBlob()
    try:
        if not operation(c.byref(source), None, None, None, None,
                         CRYPTPROTECT_UI_FORBIDDEN, c.byref(target)):
            raise c.WinError(c.get_last_error())
        return c.string_at(target.data, target.size)
    finally:
        c.memset(buffer, 0, len(data))
        if target.data:
            c.memset(target.data, 0, target.size)
            kernel.LocalFree(target.data)


class PairingStore:
    def __init__(self, directory=HOME):
        self.path = directory / "pairing.dat"
        self.legacy = directory / "pairing.txt"
        self.lockfile = directory / "pairing.lock"

    @contextmanager
    def _locked(self):
        import msvcrt

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lockfile.open("a+b") as file:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def load(self):
        try:
            with self._locked():
                try:
                    encrypted = self.path.read_bytes()
                except FileNotFoundError:
                    return self._migrate()
        except OSError as error:
            raise PairingError("Could not read the saved pairing key.") from error
        try:
            return normalize_key(protect(encrypted, decrypt=True).decode("ascii"))
        except (OSError, UnicodeError, PairingError) as error:
            raise PairingError("This Windows account could not read the saved key. Pair the phone again.") from error

    def _migrate(self):
        try:
            legacy = self.legacy.read_text(encoding="ascii")
        except FileNotFoundError as error:
            raise PairingError("Pair the phone first using Pair phone in the tray.") from error
        except (OSError, UnicodeError) as error:
            raise PairingError("Could not read the old pairing key. Pair the phone again.") from error
        key = normalize_key(legacy)
        try:
            self._write(key)
        except OSError as error:
            raise PairingError("Could not protect the old pairing key with Windows.") from error
        return key

    def save(self, key):
        key = normalize_key(key)
        try:
            with self._locked():
                self._write(key)
        except OSError as error:
            raise PairingError("Could not save the pairing key in your Windows profile.") from error

    def _write(self, key):
        encrypted = protect(key.encode("ascii"))
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(encrypted)
            temporary.replace(self.path)
            self.legacy.unlink(missing_ok=True)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def forget(self):
        with self._locked():
            self.legacy.unlink(missing_ok=True)
            self.path.unlink(missing_ok=True)
