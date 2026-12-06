# Architecture and benchmarks

## Architecture choice

Windows runs a Python tray process, a Win32 global-hotkey thread, and one capture worker. OpenCV does JPEG decode, perspective correction, filtering, and optional image registration in native code. Win32 provides clipboard and input injection. Windows UI Automation checks the browser's address bar and focused composer. The app validates the same window, conversation, composer, and clipboard again before injecting paste. Chrome exposes the renderer's accessibility tree lazily, so InkSync allows a brief warm-up. [Microsoft clipboard formats](https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-formats) · [Chromium native Windows UI Automation](https://developer.chrome.com/blog/windows-uia-support-update)

C#/.NET with WinForms or WPF is a viable alternative for tray UX, clipboard, UI Automation, and an MSI-style installer. WinRT MediaCapture adds native webcam capture and device controls. For this project the main camera lives on Android, both desktop implementations would wait on the same USB still-photo workflow, and the Python prototype already gave native clipboard performance with a small Windows dependency set. Moving the desktop shell to .NET would retain the phone protocol and still require an image-processing implementation or a native library. [WPF image clipboard](https://learn.microsoft.com/en-us/dotnet/api/system.windows.clipboard.setimage) · [Windows MediaCapture](https://learn.microsoft.com/en-us/windows/apps/develop/camera/basic-photo-capture)

The companion uses Kotlin and Camera2 directly for individual control and result metadata, the standard and maximum-resolution JPEG maps, and a timestamp match between the shutter request and JPEG reader. It sends the JPEG bytes from ImageReader over an authenticated TCP connection that listens only on phone loopback. Windows establishes a dedicated ADB USB forward, reuses it, and correlates responses by request ID. The Android study session runs as a camera foreground service started by the visible activity. The phone preview uses a small YUV stream for metering. Preview JPEG conversion happens on demand and the study session does not keep the phone display awake. [Camera2 characteristics](https://developer.android.com/reference/android/hardware/camera2/CameraCharacteristics) · [Camera foreground services](https://developer.android.com/develop/background-work/services/fgs/service-types#camera)

## Android capture approaches

| Approach | How it works | Trade-offs |
| --- | --- | --- |
| InkSync companion | Largest negotiated Camera2 JPEG with a persistent camera session and request-specific shutter | Original still JPEG bytes, AF/exposure telemetry, explicit session controls, USB loopback |
| scrcpy 3.3.4 camera source | Standalone scrcpy server exposes a high-bitrate H.264 stream, decoded on Windows with PyAV | A fresh recently decoded frame is fast. Video encoding and a continuous full-size stream affect image quality and power. |
| Android IP Camera 0.21.0 | Authenticated high-resolution snapshot endpoint, reachable through an ADB forward | A real JPEG candidate. Its standard release is a general-purpose web/streaming server with multiple interfaces and settings. Its listener settings do not expose loopback as a selectable interface. |
| Open Camera | Camera2 still photos, automation options such as timer and Bluetooth remote shutter | Useful as a manual still comparison. Its documented remote functions do not provide InkSync's USB request/response with the exact corresponding original. |

[Genymobile camera mirroring](https://github.com/Genymobile/scrcpy/blob/v3.3.4/doc/camera.md) · [Genymobile standalone server protocol](https://github.com/Genymobile/scrcpy/blob/v3.3.4/doc/develop.md#standalone-server) · [Android IP Camera snapshot API](https://github.com/DigitallyRefined/android-ip-camera#server-url-paths--remote-control-api) · [Open Camera features](https://www.opencamera.org.uk/)

## Measurements

The test setup used Windows 11 and a Galaxy S22 Ultra running Android 14. A stationary handwritten page served as the test scene. Image timing excludes ChatGPT upload, UI Automation, and model response. The InkSync harness read back PNG and CF_DIB from the native clipboard. The HTTPS comparison verified PNG readback. The source images were processed in memory.

| Capture source | Received pixels | Samples | Median acquisition | Median trigger to clipboard |
| --- | --- | ---: | ---: | ---: |
| InkSync Camera2 still | 4000 × 3000 | 12 | 972 ms | 1.73 s |
| scrcpy H.264, 48 Mbps requested, 15 fps cap | 4000 × 3000 | 12 | 119 ms | 0.87 s |
| scrcpy H.264, 220 Mbps requested, 15 fps cap | 4000 × 3000 | 10 | 58 ms | 0.84 s |
| Android IP Camera HTTPS snapshot over ADB | 4000 × 3000 | 8 | 411 ms to response header | 1.48 s |
| Synthetic transformed page | 1920 × 1440 | 8 | 13 ms | 0.12 s |
| Synthetic transformed page | 4000 × 3000 | 8 | 57 ms | 0.56 s |

The InkSync still-shot median was 569 ms to the Camera2 shutter callback and 646 ms to JPEG availability. Reading the approximately 6 MB JPEG body over USB took 117 ms median. That body-read measure starts after the response header and includes receive buffering and copying. Camera2 reported passive focus for all 12 shots in the notebook series. An independent focus lock plus AE/AWB lock and release succeeded. The third-party JPEG snapshot took 97 ms median to read after its response header; its API did not expose a shutter timestamp. OpenCV decoded all eight snapshots while logging an SOS-parameter warning on each.

All three phone approaches delivered 12 million pixels. The median Laplacian-variance sharpness proxies were 771.5 for InkSync, 738.8 for Android IP Camera, 165.1 for scrcpy at the 48 Mbps target, and 270.2 for scrcpy at the 220 Mbps target. The phone's vendor configuration lists 220 Mbps as the selected H.264 encoder's ceiling. The requested 220 Mbps was accepted, with a median measured stream payload rate of 42.5 Mbps on this mostly static page. Sharpness also responds to scene edges and sensor noise. Synthetic fainter subscripts, superscripts, a dot, and a fraction bar survived perspective correction and illumination normalization in the automated tests. Human reading of the physical pencil marks is a separate visual check. The custom companion remains the primary provider for its loopback-only listener, original JPEG transport, request-to-image correlation, and explicit controls.

Camera ID 0 exposed the main rear lens and a largest standard JPEG of 4000 × 3000. The maximum-resolution JPEG map was absent for that ID on this firmware. Samsung advertises a 108 MP rear sensor, but that specification does not establish third-party Camera2 access to 108 MP. InkSync reports the actual available maps. [Samsung S22 Ultra specifications](https://image-us.samsung.com/SamsungUS/samsungbusiness/pdfs/datasheet/Galaxy_S22_Ultra_Spec_Sheet.pdf) · [Android camera stream configuration maps](https://developer.android.com/reference/android/hardware/camera2/CameraCharacteristics#SCALER_STREAM_CONFIGURATION_MAP_MAXIMUM_RESOLUTION)

Windows enumerated EasyCamera and OBS Virtual Camera. On EasyCamera, DirectShow delivered 1280 × 720 for a 1920 × 1080 request, gave a first frame in 1.89 seconds, and selected a warm frame in 23 ms in a single probe. Media Foundation gave no fresh frame within the three-second preview deadline on the same index. The Logitech C920 was not available for a device-specific comparison. DirectShow is the default probe order and Media Foundation remains selectable. [Microsoft DirectShow device enumerator](https://learn.microsoft.com/en-us/windows/win32/directshow/using-the-system-device-enumerator)

During a separate three-minute companion check with the phone in Android's display standby state and USB power connected, four of four stills completed. Temperature went from 32.2 °C to 32.3 °C, Android thermal status stayed at 0, and the battery remained at 29%. The measured charge counter increased by about 13.6 mAh under USB power. This describes one short interval with charging and cannot estimate the camera's power consumption.

## Repeat the measurements

Run from the repo root. Add `--system-clipboard` to measure native clipboard publication and verify readback. That opt-in run temporarily replaces the clipboard and restores supported formats if another process has not changed it. Without the flag, the final timing includes encoding only. Benchmarks never send input to a browser.

    .venv\Scripts\python -m tools.benchmark synthetic --size 1920 --samples 20 --system-clipboard
    .venv\Scripts\python -m tools.benchmark android --samples 20 --system-clipboard --json android-timings.json
    .venv\Scripts\python -m tools.benchmark android --samples 20 --lock
    .venv\Scripts\python -m tools.benchmark scrcpy --scrcpy-size 4000x3000 --scrcpy-bitrate 48000000 --samples 20
    .venv\Scripts\python -m tools.benchmark scrcpy --scrcpy-size 4000x3000 --scrcpy-bitrate 220000000 --scrcpy-encoder c2.qti.avc.encoder --samples 20

For a physical legibility check, place handwritten subscripts, superscripts, decimal points, fraction bars, and faint pencil marks near the center and all four corners. Compare F8 and F9 at 100% zoom with a still from scrcpy at the same mount position and lighting. Score individual symbols by readability. To see the phone's unmodified JPEG, explicitly use the `original` command. Try room lighting and uneven light, then compare lock and continuous autofocus.

To measure sustained heating and battery behavior, use the same mount, charger/cable, display state, and capture cadence for each provider. Use `adb shell dumpsys battery` and `adb shell dumpsys thermalservice` at the start and after 15, 30, and 60 minutes. Record temperature, thermal status, charging state, temperature change, and capture failures. USB power means charge percentage alone cannot identify device power draw. Use an inline USB power meter for a matched comparison.

## Incremental capture and remaining checks

Shift+F8 registers the current image against the last full processed image that InkSync pasted into the same chat. It looks for both additions and erasures, then retains a full-width band with surrounding rows. Insufficient confidence, occlusion, large changes, or no reliable prior page produce the full image. InkSync cannot confirm that a manually pasted draft was submitted. Keep F8 for answers that need the entire derivation, especially dense equations and multi-column layouts.

The native global hotkey test reached the Android provider and produced a 3200 × 2400 image that Windows clipboard readback could decode. The phone applied manual focus, ISO, and exposure time to a real still. It rejected a wrong pairing key, and the desktop recovered a deliberately closed socket through a fresh USB forward. Browser guard recognition was verified in the existing Chrome conversation without typing or sending an image into it.

Remaining checks are a user-scored physical-pencil legibility comparison, a controlled sustained power comparison between providers, a physical USB unplug and replug, C920-specific driver controls, and a private ChatGPT thread where you can verify attachment uploads and optional automatic submission.
