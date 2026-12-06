from collections import deque
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
from typing import Protocol

import cv2
import numpy as np

from .config import HOME
from .imaging import sharpness
from .pairing import PairingError, PairingStore, normalize_key

LOGGER = logging.getLogger(__name__)
PHONE_PORT = 38751
MAX_IMAGE = 100 * 1024 * 1024
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class CaptureError(RuntimeError):
    pass


@dataclass
class Frame:
    image: np.ndarray
    source: str
    jpeg: bytes | None = None
    metrics: dict = field(default_factory=dict)


class Provider(Protocol):
    def capture(self) -> Frame: ...
    def preview(self) -> Frame: ...
    def close(self) -> None: ...


def rotate(image, rotation):
    if rotation not in (0, 90, 180, 270):
        raise CaptureError("Rotation must be 0, 90, 180, or 270 degrees clockwise.")
    return np.ascontiguousarray(np.rot90(image, -(rotation // 90))) if rotation else image


def jpeg_image(data, rotation):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise CaptureError("Phone response was not a complete JPEG.")
    # Both phone streams use sensor coordinates. Keep exact JPEG bytes on Frame.
    image = cv2.imdecode(np.frombuffer(data, np.uint8),
                         cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if image is None:
        raise CaptureError("Could not decode phone JPEG.")
    return rotate(image, rotation)


class Adb:
    def __init__(self, options):
        bundled = HOME / "platform-tools" / "adb.exe"
        configured = options["adb"]
        self.path = str(bundled) if configured == "adb" and bundled.exists() else configured
        self.requested_serial = options["serial"]
        self.serial = ""

    def command(self, *args, serial=True):
        return [self.path, *(["-s", self.serial] if serial and self.serial else []), *args]

    def run(self, *args, serial=True, timeout=5):
        try:
            result = subprocess.run(self.command(*args, serial=serial), capture_output=True,
                                    text=True, timeout=timeout, creationflags=NO_WINDOW)
        except FileNotFoundError as exc:
            raise CaptureError("ADB was not found. Rerun Install.ps1 or configure android.adb.") from exc
        except subprocess.TimeoutExpired as exc:
            raise CaptureError("ADB timed out. Check the USB connection.") from exc
        if result.returncode:
            raise CaptureError(result.stderr.strip() or result.stdout.strip() or "ADB command failed.")
        return result.stdout

    def discover(self):
        listing = self.run("devices", "-l", serial=False)
        rows = {}
        for line in listing.splitlines():
            fields = line.split()
            # Modern adb -l emits usb: for physical transports, including raw USB on Windows.
            if len(fields) >= 2 and any(field.startswith("usb:") for field in fields[2:]):
                rows[fields[0]] = fields[1]
        # Some Windows adb builds omit usb:. Get the sole local USB transport with -d.
        if not rows:
            try:
                usb = self.run("-d", "get-serialno", serial=False).strip()
            except CaptureError:
                usb = ""
            for line in listing.splitlines():
                fields = line.split()
                if len(fields) >= 2 and fields[0] == usb:
                    rows[usb] = fields[1]
        ready = [serial for serial, state in rows.items() if state == "device"]
        if self.requested_serial:
            ready = [serial for serial in ready if serial == self.requested_serial]
        if len(ready) != 1:
            if len(ready) > 1:
                raise CaptureError("Multiple USB phones are connected. Set android.serial.")
            raise CaptureError("No authorized USB phone. Connect it and accept the USB debugging prompt.")
        self.serial = ready[0]
        return self.serial

    def forward(self, remote):
        return int(self.run("forward", "tcp:0", remote).strip())

    def unforward(self, port):
        if port is not None:
            try:
                self.run("forward", "--remove", f"tcp:{port}", timeout=2)
            except CaptureError:
                LOGGER.debug("ADB forward already unavailable", exc_info=True)


def timed_read(sock, size, deadline):
    result = bytearray(size)
    view = memoryview(result)
    received = 0
    while received < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out receiving camera data.")
        sock.settimeout(remaining)
        count = sock.recv_into(view[received:])
        if count == 0:
            raise EOFError("Camera connection closed.")
        received += count
    return result


class AndroidProvider:
    def __init__(self, options, pairing=None):
        self.adb = Adb(options)
        self.pairing = PairingStore() if pairing is None else pairing
        self.rotation = options["rotation"]
        self.timeout = float(options["timeout"])
        self.port = None
        self.socket = None

    def _connect(self):
        self.close()
        self.adb.discover()
        self.port = self.adb.forward(f"tcp:{PHONE_PORT}")
        self.socket = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def _request(self, operation, /, *, pairing_key=None, **fields):
        try:
            token = self.pairing.load() if pairing_key is None else pairing_key
        except PairingError as error:
            raise CaptureError(str(error)) from error
        # Every logical request has a fresh ID so old responses cannot be accepted.
        request_id = secrets.token_hex(16)
        command = json.dumps({**fields, "v": 1, "id": request_id, "token": token,
                              "op": operation}, allow_nan=False).encode("utf-8")
        if len(command) > 8192:
            raise CaptureError("Camera request is too large.")
        last_error = None
        # Reconnect and retry transport failures once, but never issue a second shutter
        # after a request may have reached the phone.
        for attempt in range(2):
            sent = False
            try:
                if self.socket is None:
                    self._connect()
                deadline = time.monotonic() + self.timeout
                self.socket.settimeout(self.timeout)
                sent = True
                self.socket.sendall(struct.pack(">I", len(command)) + command)
                size = struct.unpack(">I", timed_read(self.socket, 4, deadline))[0]
                if not 1 <= size <= 8192:
                    raise ValueError("Invalid camera response header length.")
                header = json.loads(timed_read(self.socket, size, deadline))
                if not isinstance(header, dict) or header.get("id") != request_id or header.get("v") != 1:
                    raise ValueError("Camera response did not match this request.")
                if header.get("ok") is not True:
                    raise CaptureError(str(header.get("error", "The phone rejected the request.")))
                size = header.get("bytes", 0)
                if type(size) is not int or not 0 <= size <= MAX_IMAGE:
                    raise ValueError("Invalid camera image length.")
                header_ms = (time.monotonic() - (deadline - self.timeout)) * 1000
                start = time.perf_counter()
                payload = bytes(timed_read(self.socket, size, deadline))
                header["request_to_header_ms"] = round(header_ms, 2)
                header["desktop_payload_read_ms"] = round((time.perf_counter() - start) * 1000, 2)
                return header, payload
            except (OSError, EOFError, ValueError, AttributeError) as exc:
                last_error = exc
                # Reconnect on the next preflight if a shutter may have been accepted.
                self.close()
                if sent and operation == "capture":
                    break
        raise CaptureError(f"Phone unavailable or timed out. Start Study session and check USB. ({last_error})")

    def _frame(self, operation):
        # Low-cost status handshake recovers a stale USB forward before issuing a shutter.
        if operation == "capture":
            status = self.status()
            if not status.get("ready"):
                raise CaptureError(status.get("message") or "The phone camera is warming up.")
        metadata, payload = self._request(operation)
        image = jpeg_image(payload, self.rotation)
        source = f"android:{self.adb.serial}:{metadata['geometry']}:r{self.rotation}"
        return Frame(image, source, payload if operation == "capture" else None, metadata)

    def capture(self):
        return self._frame("capture")

    def preview(self):
        return self._frame("preview")

    def status(self):
        return self._request("status")[0]

    def pair(self, candidate):
        try:
            key = normalize_key(candidate)
            # Start with the currently connected phone, even after replacing a USB device.
            self.close()
            status, _ = self._request("status", pairing_key=key)
            self.pairing.save(key)
            return status
        except PairingError as error:
            self.close()
            raise CaptureError(str(error)) from error
        except CaptureError:
            self.close()
            raise

    def forget_pairing(self):
        self.close()
        self.pairing.forget()

    def controls(self, **options):
        return self._request("controls", **options)[0]

    def close(self):
        if self.socket is not None:
            self.socket.close()
            self.socket = None
        self.adb.unforward(self.port)
        self.port = None


class BufferedProvider:
    def __init__(self):
        self.frames = deque(maxlen=5)
        self.condition = threading.Condition()
        self.stopping = threading.Event()
        self.error = ""
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        if not self.thread.is_alive() and not self.stopping.is_set():
            self.thread.start()

    def run(self):
        try:
            while not self.stopping.is_set():
                try:
                    self.feed()
                except Exception as exc:
                    LOGGER.debug("Camera feed interrupted", exc_info=True)
                    with self.condition:
                        self.error = str(exc)
                        self.frames.clear()
                        self.condition.notify_all()
                self.stopping.wait(1)
        finally:
            with self.condition:
                self.condition.notify_all()

    def add(self, frame):
        with self.condition:
            self.frames.append((time.monotonic(), frame))
            self.error = ""
            self.condition.notify_all()

    def _recent(self, timeout):
        self.start()
        deadline = time.monotonic() + timeout
        with self.condition:
            while not self.stopping.is_set():
                now = time.monotonic()
                frames = [frame for stamp, frame in self.frames if now - stamp < .30]
                if frames:
                    return frames
                if now >= deadline:
                    break
                self.condition.wait(deadline - now)
            raise CaptureError(self.error or "No fresh frames from the camera.")

    def capture(self):
        return max(self._recent(5), key=lambda frame: sharpness(frame.image))

    def preview(self):
        return self._recent(3)[-1]

    def close(self):
        self.stopping.set()
        with self.condition:
            self.condition.notify_all()


def directshow_names():
    try:
        from .dshow import camera_names
        import comtypes
        comtypes.CoInitialize()
        try:
            return camera_names()
        finally:
            comtypes.CoUninitialize()
    except Exception:
        LOGGER.debug("DirectShow camera enumeration unavailable", exc_info=True)
        return []


def directshow_devices():
    names = directshow_names()
    if names:
        return [f"{index}: {name}" for index, name in enumerate(names)]
    # WMI supplies names for diagnostics if DirectShow cannot enumerate.
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                 "Get-CimInstance Win32_PnPEntity | Where-Object "
                                 "{$_.PNPClass -in 'Camera','Image' -and $_.Present} | "
                                 "ForEach-Object {$_.Name}"], capture_output=True, text=True,
                                timeout=4, creationflags=NO_WINDOW, errors="replace")
        return result.stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return []


class WebcamProvider(BufferedProvider):
    CONTROLS = {"autofocus": "AUTOFOCUS", "focus": "FOCUS", "auto_exposure": "AUTO_EXPOSURE",
                "exposure": "EXPOSURE", "auto_wb": "AUTO_WB", "white_balance": "WB_TEMPERATURE",
                "gain": "GAIN", "brightness": "BRIGHTNESS", "contrast": "CONTRAST",
                "saturation": "SATURATION", "sharpness": "SHARPNESS", "gamma": "GAMMA"}

    def __init__(self, options):
        super().__init__()
        self.options = options

    def feed(self):
        options = self.options
        index = options["index"]
        names = directshow_names() if index is None else []
        preferred = next((i for i, name in enumerate(names) if "c920" in name.lower()), None)
        indices = list(range(max(5, len(names)))) if index is None else [int(index)]
        if preferred is not None:
            indices.remove(preferred)
            indices.insert(0, preferred)
        choices = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF}
        backend = options["backend"]
        if backend not in ("auto", *choices):
            raise CaptureError("webcam.backend must be auto, dshow or msmf.")
        backends = choices.values() if backend == "auto" else [choices[backend]]
        for candidate in indices:
            for api in backends:
                if self.stopping.is_set():
                    return
                if self._read_camera(candidate, api, options):
                    return
        raise CaptureError("No usable webcam. Check the connection, Windows privacy settings and backend.")

    def _read_camera(self, index, api, options):
        camera = cv2.VideoCapture(index, api)
        delivered = False
        try:
            if not camera.isOpened():
                return False
            camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, int(options["width"]))
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, int(options["height"]))
            camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            for name, value in options["controls"].items():
                if value is None:
                    continue
                prop = getattr(cv2, "CAP_PROP_" + self.CONTROLS[name])
                if not camera.set(prop, float(value)):
                    LOGGER.warning("Webcam backend rejected %s", name)
            while not self.stopping.is_set():
                ok, image = camera.read()
                if not ok or image is None or not image.size:
                    if delivered:
                        raise CaptureError("Webcam stopped sending frames.")
                    return False
                height, width = image.shape[:2]
                source = f"webcam:{api}:{index}:{width}x{height}"
                self.add(Frame(image, source, metrics={"resolution": [width, height],
                                                      "backend": camera.getBackendName()}))
                delivered = True
            return delivered
        finally:
            camera.release()


class ScrcpyProvider(BufferedProvider):
    VERSION = "3.3.4"

    def __init__(self, options, android):
        super().__init__()
        self.options = options
        self.adb = Adb(android)
        self.stream = None

    def feed(self):
        import av

        options = self.options
        file = Path(options["server"])
        if not file.is_file():
            raise CaptureError(f"Set scrcpy.server to the official {self.VERSION} scrcpy-server file.")
        camera = options["camera_id"]
        if camera and not re.fullmatch(r"[A-Za-z0-9_.-]+", camera):
            raise CaptureError("Invalid scrcpy camera ID.")
        encoder = options["encoder"]
        if encoder and not re.fullmatch(r"[A-Za-z0-9_.-]+", encoder):
            raise CaptureError("Invalid scrcpy encoder name.")
        width, height = int(options["width"]), int(options["height"])
        if bool(width) != bool(height) or min(width, height) < 0:
            raise CaptureError("Choose both scrcpy dimensions or leave both zero.")
        self.adb.discover()
        instance = secrets.token_hex(4)
        instance = f"{int(instance, 16) & 0x7fffffff:08x}"
        remote = f"/data/local/tmp/inksync-scrcpy-{instance}.jar"
        self.adb.run("push", str(file), remote, timeout=10)
        port, process = None, None
        try:
            port = self.adb.forward("localabstract:scrcpy_" + instance)
            flags = [f"scid={instance}", "tunnel_forward=true", "audio=false", "control=false",
                     "cleanup=false", "video_source=camera", "video_codec=h264",
                     f"video_bit_rate={int(options['bitrate'])}", f"max_fps={int(options['fps'])}",
                     "send_device_meta=false", "send_codec_meta=false", "send_dummy_byte=true",
                     f"camera_id={camera}" if camera else "camera_facing=back"]
            if width and height:
                flags.append(f"camera_size={width}x{height}")
            if encoder:
                flags.append(f"video_encoder={encoder}")
            process = subprocess.Popen(
                self.adb.command("shell", f"CLASSPATH={remote}", "app_process", "/",
                                 "com.genymobile.scrcpy.Server", self.VERSION, *flags),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
            )
            deadline = time.monotonic() + 6
            while not self.stopping.is_set() and time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.6) as stream:
                        if timed_read(stream, 1, time.monotonic() + 1) == b"\x00":
                            self.stream = stream
                            self._decode(stream, av)
                            return
                except (TimeoutError, ConnectionError, EOFError):
                    self.stopping.wait(.15)
            raise CaptureError("scrcpy did not produce video. Stop the phone session and verify camera size and server version.")
        finally:
            self.stream = None
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=2)
            self.adb.unforward(port)
            try:
                self.adb.run("shell", "rm", "-f", remote, timeout=2)
            except CaptureError:
                LOGGER.debug("Could not remove temporary scrcpy server")

    def _decode(self, stream, av):
        decoder = av.CodecContext.create("h264", "r")
        config = b""
        rate_start, bytes_received, payload_mbps = time.monotonic(), 0, None
        while not self.stopping.is_set():
            deadline = time.monotonic() + 2
            pts, size = struct.unpack(">QI", timed_read(stream, 12, deadline))
            if not 0 < size <= 32 * 1024 * 1024:
                raise CaptureError("Invalid scrcpy video packet.")
            data = bytes(timed_read(stream, size, deadline))
            bytes_received += size
            now = time.monotonic()
            if now - rate_start >= 1:
                payload_mbps = round(bytes_received * 8 / ((now - rate_start) * 1e6), 2)
                rate_start, bytes_received = now, 0
            if pts & (1 << 63):
                config = data
                continue
            for decoded in decoder.decode(av.Packet(config + data)):
                rotation = self.options["rotation"]
                image = rotate(decoded.to_ndarray(format="bgr24"), rotation)
                height, width = image.shape[:2]
                source = (f"scrcpy:{self.adb.serial}:{self.options['camera_id']}:"
                          f"{width}x{height}:r{rotation}")
                self.add(Frame(image, source, metrics={"resolution": [width, height],
                                                      "stream_payload_mbps": payload_mbps}))
            config = b""

    def close(self):
        super().close()
        stream = self.stream
        if stream is not None:
            try:
                stream.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self.thread.is_alive():
            self.thread.join(4)


def make_provider(settings):
    name = settings["provider"]
    if name == "android":
        return AndroidProvider(settings["android"])
    if name == "webcam":
        return WebcamProvider(settings["webcam"])
    if name == "scrcpy":
        return ScrcpyProvider(settings["scrcpy"], settings["android"])
    raise CaptureError("provider must be android, webcam, or scrcpy.")
