"""Measure synthetic or real camera performance without sending anything to ChatGPT."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import statistics
import time

import cv2

from inksync.config import load
from inksync.imaging import prepare, sharpness
from inksync.providers import AndroidProvider, BufferedProvider, Frame, make_provider
from inksync.windows import (encode_clipboard, publish_clipboard, read_clipboard_image,
                             snapshot_clipboard, user, write_clipboard)
from tools.synthetic import photo


@contextmanager
def clipboard_window(enabled):
    if not enabled:
        yield None, None
        return
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    hwnd = root.winfo_id()
    try:
        initial, entries = snapshot_clipboard()
        sequence = [initial]
        try:
            yield hwnd, sequence
        finally:
            if sequence[0] != initial and user.GetClipboardSequenceNumber() == sequence[0]:
                write_clipboard(hwnd, entries, expected=sequence[0])
    finally:
        root.destroy()


def run(args):
    cv2.setNumThreads(2)
    options = load()
    if args.scrcpy_size:
        options["scrcpy"]["width"], options["scrcpy"]["height"] = (
            int(dimension) for dimension in args.scrcpy_size.lower().split("x"))
    if args.scrcpy_bitrate:
        options["scrcpy"]["bitrate"] = args.scrcpy_bitrate
    if args.scrcpy_encoder:
        options["scrcpy"]["encoder"] = args.scrcpy_encoder
    if args.provider != "synthetic":
        options["provider"] = args.provider
        provider = make_provider(options)
    else:
        provider = None
    image_options = dict(options["image"], quality_check=False)
    samples = []
    corners = None
    if args.size < 3 or args.samples < 1:
        raise ValueError("Use positive benchmark size and sample count.")
    if provider is None:
        image, corners = photo(args.size, args.size * 3 // 4)
        encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 98])[1]
    try:
        with clipboard_window(args.system_clipboard) as (hwnd, sequence):
            if isinstance(provider, BufferedProvider):
                # Allow the persistent stream to initialize before timing hot captures.
                for _ in range(3):
                    try:
                        provider.preview()
                        break
                    except RuntimeError:
                        if _ == 2:
                            raise
            if isinstance(provider, AndroidProvider):
                provider.status()
                if args.lock:
                    provider.controls(focus="lock")
            for _ in range(args.samples):
                start = time.perf_counter()
                frame = provider.capture() if provider else Frame(cv2.imdecode(encoded, cv2.IMREAD_COLOR), "synthetic")
                acquired = time.perf_counter()
                selected_corners = options["calibrations"].get(frame.source, corners)
                output = prepare(frame.image, image_options, selected_corners)
                processed = time.perf_counter()
                png, dib = encode_clipboard(output)
                if hwnd is not None:
                    sequence[0] = publish_clipboard(hwnd, (png, dib), expected=sequence[0])
                ready = time.perf_counter()
                if hwnd is not None and (read_clipboard_image()[:len(png)] != png or
                                         read_clipboard_image("CF_DIB")[:len(dib)] != dib):
                    raise RuntimeError("Native clipboard readback differs from encoded image.")
                samples.append({
                    "resolution": list(frame.image.shape[1::-1]),
                    "output": list(output.shape[1::-1]),
                    "jpeg_bytes": len(frame.jpeg) if frame.jpeg else None,
                    "af_state": frame.metrics.get("still_af_state"),
                    "stream_payload_mbps": frame.metrics.get("stream_payload_mbps"),
                    "sharpness_proxy": round(sharpness(output), 1),
                    "acquisition_ms": round((acquired-start)*1000, 1),
                    "processing_ms": round((processed-acquired)*1000, 1),
                    "clipboard_ms": round((ready-processed)*1000, 1),
                    "trigger_to_clipboard_ms": round((ready-start)*1000, 1),
                    **{name: value for name, value in frame.metrics.items() if name.endswith("_ms")},
                })
                time.sleep(args.pause)
    finally:
        if provider:
            provider.close()
            if isinstance(provider, BufferedProvider):
                provider.thread.join(5)
    keys = [name for name in samples[0] if name.endswith("_ms")]
    summary = {key: round(statistics.median(row[key] for row in samples), 1) for key in keys}
    return {"provider": args.provider, "focus_lock": args.lock, "native_clipboard": args.system_clipboard, "median": summary, "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=("synthetic", "android", "webcam", "scrcpy"))
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--size", type=int, default=4000, help="Synthetic long edge")
    parser.add_argument("--pause", type=float, default=.2, help="Seconds between captures")
    parser.add_argument("--lock", action="store_true", help="Lock Android autofocus before timing")
    parser.add_argument("--scrcpy-size", help="Override the scrcpy video dimensions, such as 3840x2160")
    parser.add_argument("--scrcpy-bitrate", type=int, help="Override the scrcpy bit rate in bits/s")
    parser.add_argument("--scrcpy-encoder", help="Override the scrcpy H.264 encoder")
    parser.add_argument("--system-clipboard", action="store_true", help="Publish and read back the image, then restore supported original clipboard formats")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = run(args)
    output = json.dumps(result, indent=2)
    if args.json:
        args.json.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
