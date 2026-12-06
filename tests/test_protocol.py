import json
import socket
import struct
import threading

import cv2
import numpy as np
import pytest

from inksync.config import DEFAULTS
from inksync.pairing import PairingError
from inksync.providers import AndroidProvider, CaptureError

PHONE_KEY = "a" * 32


def read_header(stream):
    size = struct.unpack(">I", stream.read(4))[0]
    return json.loads(stream.read(size))


class FakePhone:
    def __init__(self, malformed=None, ready=True):
        self.malformed = malformed
        self.ready = ready
        self.requests = []
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.listener.settimeout(.2)
        self.port = self.listener.getsockname()[1]
        self.image = cv2.imencode(".jpg", np.full((34, 47, 3), 180, np.uint8))[1].tobytes()
        self.thread = threading.Thread(target=self.handle, daemon=True)
        self.thread.start()

    def handle(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with sock, sock.makefile("rb") as stream:
                self.handle_connection(sock, stream)

    def handle_connection(self, sock, stream):
        while True:
            try:
                request = read_header(stream)
            except (struct.error, OSError):
                return
            self.requests.append(request)
            authenticated = request["token"] == PHONE_KEY
            data = self.image if authenticated and request["op"] == "capture" else b""
            meta = {"id": request["id"], "v": 1, "ok": authenticated, "ready": self.ready,
                    "geometry": "0:0:47x34", "bytes": len(data)}
            if not authenticated:
                meta["error"] = "Pairing key does not match."
            if data and self.malformed == "stale":
                meta["id"] = "previous"
            if data and self.malformed == "truncated":
                data = data[:len(data)//2]
            header = json.dumps(meta).encode()
            sock.sendall(struct.pack(">I", len(header)) + header + data)
            if not authenticated or (self.malformed and data):
                return


class MemoryPairing:
    def __init__(self, key):
        self.key = key

    def load(self):
        if self.key is None:
            raise PairingError("Pair the phone first.")
        return self.key

    def save(self, key):
        self.key = key

    def forget(self):
        self.key = None


@pytest.fixture
def create_phone(monkeypatch):
    phones = []

    def make(malformed=None, *, saved_key=PHONE_KEY, ready=True):
        phone = FakePhone(malformed, ready)
        provider = AndroidProvider(dict(DEFAULTS["android"], timeout=.5), MemoryPairing(saved_key))
        monkeypatch.setattr(provider.adb, "discover", lambda: "test-serial")
        monkeypatch.setattr(provider.adb, "forward", lambda remote: phone.port)
        monkeypatch.setattr(provider.adb, "unforward", lambda port: None)
        phones.append((phone, provider))
        return phone, provider

    yield make
    for phone, provider in phones:
        provider.close()
        phone.listener.close()
        phone.thread.join(2)


def test_exact_camera_jpeg_and_persistent_connection(create_phone):
    phone, provider = create_phone()
    first = provider.capture()
    second = provider.capture()
    assert first.jpeg == second.jpeg == phone.image
    assert first.image.shape == (34, 47, 3)
    assert first.source == second.source
    assert [r["op"] for r in phone.requests] == ["status", "capture", "status", "capture"]
    assert len({r["id"] for r in phone.requests}) == 4
    assert all(r["token"] == PHONE_KEY for r in phone.requests)


@pytest.mark.parametrize("malformed", ["stale", "truncated"])
def test_never_accept_stale_or_partial_data(create_phone, malformed):
    phone, provider = create_phone(malformed)
    with pytest.raises(CaptureError):
        provider.capture()
    assert sum(r["op"] == "capture" for r in phone.requests) == 1


def test_pair_checks_candidate_and_preserves_working_key_on_rejection(create_phone):
    phone, provider = create_phone()
    provider.status()
    with pytest.raises(CaptureError, match="does not match"):
        provider.pair("b" * 32)
    assert provider.pairing.load() == PHONE_KEY
    assert provider.status()["ready"]
    assert [r["token"] for r in phone.requests] == [PHONE_KEY, "b" * 32, PHONE_KEY]


def test_pair_accepts_grouped_key_while_camera_warms_up(create_phone):
    phone, provider = create_phone(saved_key=None, ready=False)
    grouped = " -\n".join(["A" * 8] * 4)
    assert not provider.pair(grouped)["ready"]
    assert provider.pairing.load() == PHONE_KEY
    assert [r["op"] for r in phone.requests] == ["status"]
    provider.forget_pairing()
    with pytest.raises(CaptureError, match="Pair the phone first"):
        provider.status()
    assert len(phone.requests) == 1
