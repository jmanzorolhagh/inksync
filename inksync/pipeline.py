from datetime import datetime, timezone
import logging
from uuid import uuid4

import cv2

from .config import HOME
from .imaging import incremental, prepare, trim

LOGGER = logging.getLogger(__name__)


class CapturePipeline:
    def __init__(self, settings):
        self.settings = settings
        self.previous = None
        self.previous_key = None

    def corners(self, frame):
        return self.settings["calibrations"].get(frame.source)

    def process(self, frame, action, chat=None):
        if action == "raw":
            return frame.image, None, None, False
        options = self.settings["image"]
        corners = self.corners(frame)
        page = prepare(frame.image, options, corners)
        key = (frame.source, repr(corners), chat)
        changed = False
        output = page
        if action == "changed" and chat is not None and key == self.previous_key:
            output, changed = incremental(self.previous, page)
        if options["trim"] and not changed:
            output = trim(output)
        return output, page, key, changed

    def remember(self, page, key):
        if page is not None and key is not None:
            self.previous = page
            self.previous_key = key

    def save_history(self, frame, output, action):
        config = self.settings["history"]
        if not config["enabled"]:
            return
        directory = HOME / "history"
        directory.mkdir(parents=True, exist_ok=True)
        stem = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
        original = action == "raw" and frame.jpeg is not None
        path = directory / (stem + (".jpg" if original else ".png"))
        temp = path.with_suffix(".tmp")
        try:
            if original:
                temp.write_bytes(frame.jpeg)
            else:
                ok, encoded = cv2.imencode(".png", output, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                if not ok:
                    raise OSError("Could not encode image history.")
                temp.write_bytes(encoded.tobytes())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        entries = sorted((entry for entry in directory.iterdir()
                          if entry.suffix in (".jpg", ".png") and entry.is_file()), reverse=True)
        for old in entries[max(1, int(config["limit"])):]:
            old.unlink(missing_ok=True)
