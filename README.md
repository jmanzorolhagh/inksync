# InkSync

InkSync captures work on paper and pastes it into the same ChatGPT conversation on Windows 11. The default camera is the main rear camera on a USB-connected Android phone. The Windows tray app corrects perspective and lighting locally, then uses the Windows clipboard and Ctrl+V in a verified ChatGPT composer.

## Install on Windows

1. Install 64-bit Python 3.13 or 3.12 with the Windows Python launcher.
2. On your Android phone, enable **Developer options → USB debugging**. Connect a data-capable USB cable and accept the phone's USB debugging prompt.
3. Extract the Windows package to a directory you plan to keep. From that directory, run:

       powershell -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -InstallPhone
       powershell -NoProfile -ExecutionPolicy Bypass -File .\Launch.ps1

   The installer creates a local Python virtual environment and installs Google Platform Tools when needed. If you already have Windows ADB, add `-AdbPath 'C:\path\to\adb.exe'`. Add `-Startup` to put an InkSync shortcut in the current user's Startup folder.

4. Open **InkSync** on the phone, grant camera access, and tap **Start study session**. Open **Show or hide pairing key**. In the Windows tray, choose **InkSync → Pair phone** and enter the key as shown. Windows verifies it over USB before saving it. Use **Forget phone** in the tray to remove that computer's key. To revoke previous pairings, stop the phone's study session and select **Reset pairing key** on the phone.
5. Press **F10**. Aim the phone using the live preview. Select **Freeze still**, then mark the writing area's **top left, top right, bottom right, bottom left** corners. Press Enter to save. Use the actual photo for calibration so the preview's framing cannot shift the crop. If the page or mount moves, repeat this step.
6. Open an existing ChatGPT conversation in the browser. Focus its message composer once. Press **F8** after writing, then press **Enter** when the attachment finishes uploading. Capture leaves the current tab and conversation in place.

The phone display can be turned off after starting the session. Use **Stop study session** on the phone or its notification at the end. Installation requires Internet access for dependency downloads. The capture path uses USB and local processing. Submitting an attachment uses your browser's existing ChatGPT connection.

## Default keys

| Key | Action |
| --- | --- |
| F8 | Capture and enhance the full page, then paste when the composer is verified |
| F9 | Capture and paste with the original framing and colors, using a lossless image clipboard |
| F10 | Open live preview and calibration |
| Shift+F8 | Experimental changed-region capture with a safe full-page fallback |
| Ctrl+Shift+F8 | Capture and enhance to clipboard only |

F9 bypasses correction and image quality checks. The Android provider retains the original JPEG bytes in memory until the operation completes. To save those exact bytes explicitly, run `.venv\Scripts\python -m inksync original .\original.jpg`. When optional history is enabled, F9 also saves the untouched Android JPEG.

## Configuration and diagnostics

Use **Open configuration** in the tray. Save the JSON and restart InkSync after editing. Settings, the pairing key protected by Windows, and a rolling text log are under `%LOCALAPPDATA%\InkSync`. Image history and automatic submission default to off. The log includes capture timings and errors.

- [Configuration and camera controls](docs/configuration.md)
- [Architecture, measurements, and remaining tests](docs/benchmarks.md)
- [Troubleshooting](docs/troubleshooting.md)

## Development

From the repo root, install test dependencies and run:

    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest -q

To build the companion, set `JAVA_HOME` to JDK 17 and `ANDROID_HOME` to an Android SDK with Platform 35 and Build Tools 34.0.0. Run `.\Build-Android.ps1`. It uses the checked-in Gradle wrapper and produces `dist\InkSync-companion.apk`, a debug-signed APK for USB sideloading. Keep the same signing key to install future builds over it.

Git ignores local build outputs under `dist/`, the Android build cache, test tooling, pairing files, logs, and signing keys. Keep your Windows profile’s configuration, calibration entries, and history outside the repository. Distribute a public APK or Windows ZIP as a release asset.

The Android app targets API 35 and requires Android 12 or newer. Kotlin and Camera2 run the phone session. Native Windows APIs handle the desktop clipboard, hotkeys, and input. The application uses no browser extension, remote debugging port, OpenAI API key, or private ChatGPT endpoint.
