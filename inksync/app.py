from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import subprocess
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import cv2
from PIL import Image, ImageDraw, ImageTk
import pystray

from .config import CONFIG, HOME, load, save
from .imaging import detect_page, warp
from .pipeline import CapturePipeline
from .providers import AndroidProvider, BufferedProvider, CaptureError, make_provider
from .windows import BrowserGuard, Hotkeys, encode_clipboard, publish_clipboard

LOGGER = logging.getLogger(__name__)


class Calibration:
    def __init__(self, app):
        self.app = app
        self.frame = None
        self.frozen = False
        self.points = []
        self.bounds = None
        self.photo = None
        self.window = tk.Toplevel(app.root)
        self.window.title("InkSync calibration")
        self.window.minsize(580, 395)
        self.window.geometry("900x710")
        body = ttk.Frame(self.window, padding=12)
        body.pack(fill="both", expand=True)
        self.status = tk.StringVar(value="Waiting for a camera frame…")
        ttk.Label(body, textvariable=self.status, wraplength=840).pack(anchor="w")
        self.canvas = tk.Canvas(body, background="#202429", highlightthickness=0)
        self.canvas.pack(expand=True, fill="both", pady=(8, 8))
        tools = ttk.Frame(body)
        tools.pack(fill="x")
        self.freeze_button = ttk.Button(tools, text="Freeze still", command=self.freeze)
        self.freeze_button.pack(side="left")
        self.resume_button = ttk.Button(tools, text="Resume live", command=self.resume)
        self.resume_button.pack(side="left", padx=4)
        self.detect_button = ttk.Button(tools, text="Find page", command=self.detect)
        self.detect_button.pack(side="left", padx=4)
        self.reset_button = ttk.Button(tools, text="Reset corners", command=self.reset)
        self.reset_button.pack(side="left", padx=4)
        self.save_button = ttk.Button(tools, text="Save calibration", command=self.save)
        self.save_button.pack(side="right")
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.window.bind("<Escape>", lambda _: self.close())
        self.window.bind("<Return>", lambda _: self.save() if len(self.points) == 4 else self.freeze())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.show()
        self.poll()

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def close(self):
        self.app.preview = None
        self.window.destroy()

    def poll(self):
        if not self.frozen and not self.app.busy:
            self.app.work(self.app.provider.preview, self.received)
        self.window.after(260, self.poll)

    def received(self, frame, error):
        if self.app.preview is not self or self.frozen:
            return
        if error:
            self.status.set(str(error))
            return
        self.frame = frame
        self.points = self.app.settings["calibrations"].get(frame.source, [])
        self.status.set("Live positioning. Freeze a full-resolution still before marking corners.")
        self.draw()

    def freeze(self):
        if self.app.busy:
            self.status.set("Camera busy. Press Enter to retry.")
            return
        self.frozen = True
        self.frame = None
        self.points = []
        self.status.set("Capturing a calibration still…")
        self.app.work(self.app.provider.capture, self.still)

    def still(self, frame, error):
        if self.app.preview is not self or not self.frozen:
            return
        if error:
            self.frozen = False
            self.status.set(str(error))
            return
        self.frame = frame
        self.points = list(self.app.settings["calibrations"].get(frame.source, []))
        self.instructions()
        self.draw()

    def instructions(self):
        corners = ("top left", "top right", "bottom right", "bottom left")
        self.status.set(f"Click the {corners[len(self.points)]} corner of the desired writing area."
                        if len(self.points) < 4 else "Four corners selected. Press Enter to save or reset to try again.")

    def resume(self):
        self.frozen = False
        self.frame = None
        self.points = []
        self.draw()

    def reset(self):
        if self.frozen and self.frame is not None:
            self.points = []
            self.instructions()
            self.draw()

    def detect(self):
        if self.frozen and self.frame is not None:
            result = detect_page(self.frame.image)
            if result is None:
                self.status.set("No reliable page boundary. Mark the four corners manually.")
                return
            self.points = result
            self.instructions()
            self.draw()

    def click(self, event):
        if not self.frozen or self.frame is None or not self.bounds or len(self.points) >= 4:
            return
        left, top, width, height = self.bounds
        x, y = (event.x-left) / (width-1), (event.y-top) / (height-1)
        if 0 <= x <= 1 and 0 <= y <= 1:
            self.points.append([x, y])
            self.instructions()
            self.draw()

    def draw(self):
        self.canvas.delete("all")
        self.bounds = None
        if self.frame is None:
            return
        image = self.frame.image
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        rows, cols = image.shape[:2]
        scale = min(width / cols, height / rows)
        display_width, display_height = round(cols * scale), round(rows * scale)
        if min(display_width, display_height) < 2:
            return
        left, top = (width-display_width)//2, (height-display_height)//2
        display = cv2.resize(image, (display_width, display_height),
                             interpolation=cv2.INTER_AREA if scale <= 1 else cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(display, cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb), master=self.window)
        self.canvas.create_image(left, top, anchor="nw", image=self.photo)
        self.bounds = left, top, display_width, display_height
        marked = [(left + x*(display_width-1), top + y*(display_height-1)) for x, y in self.points]
        if len(marked) >= 2:
            line = marked + marked[:1] if len(marked) == 4 else marked
            self.canvas.create_line(*[coord for point in line for coord in point], fill="#54f0be", width=2)
        for x, y in marked:
            self.canvas.create_oval(x-4, y-4, x+4, y+4, fill="#54f0be", outline="")

    def save(self):
        if len(self.points) != 4 or not self.frozen or self.frame is None:
            self.status.set("Freeze a still and select four corners first.")
            return
        try:
            warp(self.frame.image, self.points, 512)
            self.app.settings["calibrations"][self.frame.source] = self.points
            save(self.app.settings)
        except (ValueError, OSError, cv2.error) as error:
            self.status.set(str(error))
            return
        self.app.pipeline.previous = None
        self.app.pipeline.previous_key = None
        self.app.notify("Calibration saved.")
        self.close()


class Application:
    def __init__(self, root):
        self.root = root
        self.settings = load()
        if not CONFIG.exists():
            save(self.settings)
        self.provider = make_provider(self.settings)
        self.pipeline = CapturePipeline(self.settings)
        self.hwnd = root.winfo_id()
        self.actions = queue.SimpleQueue()
        self.done = queue.SimpleQueue()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="InkSync capture")
        self.busy = False
        self.preview = None
        self.guard = None
        self.guard_failed = False
        self.running = True
        self.hotkeys = Hotkeys(self.settings["hotkeys"], self.hotkey)
        logo = Image.new("RGB", (64, 64), "#17252b")
        draw = ImageDraw.Draw(logo)
        draw.rounded_rectangle((12, 14, 51, 50), radius=7, outline="#7bf0bd", width=4)
        draw.ellipse((24, 21, 39, 37), outline="#7bf0bd", width=3)
        draw.line((23, 42, 40, 42), fill="#7bf0bd", width=3)
        self.tray = pystray.Icon("InkSync", logo, "InkSync", pystray.Menu(
            pystray.MenuItem("Calibration and live preview", self.menu("preview"), default=True),
            pystray.MenuItem("Capture to clipboard", self.menu("clipboard")),
            pystray.MenuItem("Pair phone", self.menu("pair"),
                             enabled=isinstance(self.provider, AndroidProvider)),
            pystray.MenuItem("Forget phone", self.menu("forget"),
                             enabled=isinstance(self.provider, AndroidProvider)),
            pystray.MenuItem("Camera status", self.menu("status")),
            pystray.MenuItem("Focus and exposure", self.menu("controls")),
            pystray.MenuItem("Open configuration", self.menu("config")),
            pystray.MenuItem("Open log", self.menu("log")),
            pystray.MenuItem("Exit", self.menu("exit")),
        ))

    def menu(self, action):
        return lambda *_: self.hotkey(action, None, time.perf_counter())

    def start(self):
        self.tray.run_detached()
        errors = self.hotkeys.start()
        if isinstance(self.provider, BufferedProvider):
            self.provider.start()
        if errors:
            self.root.after(900, lambda: self.notify("\n".join(errors)))
        self.root.after(20, self.poll)

    def hotkey(self, action, hwnd, stamp):
        self.actions.put((action, hwnd, stamp))

    def notify(self, message):
        LOGGER.info("%s", message)
        try:
            self.tray.notify(str(message)[:235], "InkSync")
        except Exception:
            LOGGER.debug("Tray notification unavailable", exc_info=True)

    def work(self, function, completed):
        if self.busy or not self.running:
            return
        self.busy = True
        future = self.executor.submit(function)
        future.add_done_callback(lambda item: self.done.put((item, completed)))

    def poll(self):
        while not self.done.empty():
            task, callback = self.done.get()
            self.busy = False
            try:
                value = task.result()
            except Exception as error:
                LOGGER.info("Operation failed: %s", error, exc_info=not isinstance(error, (CaptureError, ValueError)))
                callback(None, error)
            else:
                callback(value, None)
        while self.running and not self.actions.empty():
            action, hwnd, stamp = self.actions.get()
            try:
                self.dispatch(action, hwnd, stamp)
            except Exception as error:
                self.notify(str(error))
                LOGGER.exception("Could not run %s", action)
        if self.running:
            self.root.after(20, self.poll)

    def dispatch(self, action, hwnd, stamp):
        if action == "exit":
            self.running = False
            self.hotkeys.close()
            self.tray.stop()
            # Serialize phone shutdown after any active request.
            self.executor.submit(self.close_worker)
            self.executor.shutdown(wait=False)
            self.root.destroy()
        elif action == "preview":
            if self.preview is None:
                self.preview = Calibration(self)
            else:
                self.preview.show()
        elif action == "pair":
            self.pair()
        elif action == "forget":
            self.forget_pairing()
        elif action == "config":
            os.startfile(CONFIG)
        elif action == "log":
            os.startfile(HOME / "inksync.log")
        elif action == "status":
            if isinstance(self.provider, AndroidProvider):
                self.work(self.provider.status, self.status)
            else:
                self.work(lambda: self.provider.preview().metrics, self.status)
        elif action == "controls":
            self.controls()
        elif action in ("capture", "raw", "changed", "clipboard"):
            if self.busy:
                self.notify("Camera busy. Press the capture hotkey again when it finishes.")
            else:
                self.work(lambda: self.capture(action, hwnd, stamp),
                          lambda message, error: self.notify(str(error) if error else message))

    def close_worker(self):
        try:
            self.provider.close()
        finally:
            if self.guard is not None:
                self.guard.close()

    def pair(self):
        if self.busy:
            self.notify("Camera busy. Try pairing again when it finishes.")
            return
        self.busy = True
        try:
            key = simpledialog.askstring(
                "Pair phone",
                "Connect the phone by USB, start a study session, and enter the key shown in InkSync.",
                parent=self.root, show="*")
        finally:
            self.busy = False
        if key is not None:
            self.work(lambda: self.provider.pair(key), self.pair_result)

    def pair_result(self, status, error):
        if error:
            messagebox.showerror("Pairing failed", str(error), parent=self.root)
        elif status.get("ready"):
            messagebox.showinfo("Phone paired", "Camera ready. Press F10 to calibrate.", parent=self.root)
        else:
            detail = status.get("message") or "The camera is warming up."
            messagebox.showinfo("Phone paired", detail, parent=self.root)

    def forget_pairing(self):
        if self.busy:
            self.notify("Camera busy. Try again when it finishes.")
            return
        self.busy = True
        try:
            confirmed = messagebox.askyesno("Forget phone", "Remove the saved key from this Windows account?",
                                            parent=self.root)
        finally:
            self.busy = False
        if confirmed:
            self.work(self.provider.forget_pairing,
                      lambda _, error: self.notify(str(error) if error else "Phone pairing removed."))

    def status(self, value, error):
        if error:
            self.notify(str(error))
            return
        messagebox.showinfo("InkSync camera status", json.dumps(value, indent=2), parent=self.root)

    def controls(self):
        if not isinstance(self.provider, AndroidProvider):
            self.notify("Edit webcam.controls in the configuration and restart InkSync.")
            return
        if self.busy:
            self.notify("Camera busy. Try again in a moment.")
            return
        window = tk.Toplevel(self.root)
        window.title("InkSync camera controls")
        window.lift()
        window.focus_force()
        panel = ttk.Frame(window, padding=15)
        panel.pack(fill="both", expand=True)
        status = tk.StringVar(value="Aim at the page before locking focus or exposure.")
        ttk.Label(panel, textvariable=status, wraplength=330).pack(anchor="w", pady=(0, 8))

        def apply(options):
            def complete(result, error):
                if window.winfo_exists():
                    status.set(str(error) if error else "Camera controls applied.")
            if self.busy:
                status.set("Camera busy.")
            else:
                self.work(lambda: self.provider.controls(**options), complete)

        for label, options in (
            ("Lock focus", {"focus": "lock"}), ("Continuous autofocus", {"focus": "auto"}),
            ("Lock exposure", {"exposure_lock": True}), ("Unlock exposure", {"exposure_lock": False}),
            ("Lock white balance", {"wb_lock": True}), ("Unlock white balance", {"wb_lock": False}),
            ("Restore auto exposure", {"auto_exposure": True}),
        ):
            ttk.Button(panel, text=label, command=lambda value=options: apply(value)).pack(fill="x", pady=2)
        ttk.Button(panel, text="Close", command=window.destroy).pack(fill="x", pady=(8, 0))

    def capture(self, action, hwnd, stamp):
        if not self.guard and not self.guard_failed and hwnd and action != "clipboard":
            try:
                self.guard = BrowserGuard()
            except Exception:
                self.guard_failed = True
                LOGGER.exception("Windows UI Automation unavailable")
        target = self.guard.snapshot(hwnd) if self.guard and hwnd and action != "clipboard" else None
        before = self.guard.attachments(target) if target and self.settings["paste"]["auto_submit"] else set()
        started = time.perf_counter()
        frame = self.provider.capture()
        obtained = time.perf_counter()
        output, page, key, changed = self.pipeline.process(frame, action, target.chat if target else None)
        processed = time.perf_counter()
        sequence = publish_clipboard(self.hwnd, encode_clipboard(output))
        ready = time.perf_counter()
        result = "Image copied."
        if action != "clipboard":
            if target and self.guard.paste(target, sequence):
                self.pipeline.remember(page, key)
                result = "Paste requested. Press Enter when the attachment is ready."
                if self.settings["paste"]["auto_submit"]:
                    if self.guard.submit(target, sequence, before, self.settings["paste"]["submit_delay"]):
                        result = "Paste and Enter sent."
            else:
                result = "Copied only. Focus the composer in an existing ChatGPT conversation."
        if action == "changed" and not changed:
            result = "Full page used. " + result
        try:
            self.pipeline.save_history(frame, output, action)
        except (OSError, ValueError, cv2.error):
            LOGGER.exception("Capture history could not be saved")
            result += " History could not be saved."
        LOGGER.info("capture provider=%s size=%sx%s acquisition=%.1fms processing=%.1fms clipboard=%.1fms "
                    "trigger_to_clipboard=%.1fms camera=%s", self.settings["provider"], frame.image.shape[1],
                    frame.image.shape[0], (obtained-started)*1000, (processed-obtained)*1000,
                    (ready-processed)*1000, (ready-stamp)*1000,
                    {key: value for key, value in frame.metrics.items() if key.endswith("_ms")})
        return result


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(HOME / "inksync.log", maxBytes=300_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(message)s")
    cv2.setNumThreads(2)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, r"Local\InkSyncDesktop")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        return
    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    try:
        app = Application(root)
        app.start()
    except Exception as error:
        LOGGER.exception("InkSync startup failed")
        messagebox.showerror("InkSync startup failed", str(error), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
