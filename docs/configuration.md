# Configuration

InkSync creates `%LOCALAPPDATA%\InkSync\config.json` at first launch or install. Close the tray app and relaunch after changing settings. Calibration changes made in the app take effect immediately. Defaults live in `inksync/config.py`.

| Setting | Default | Effect |
| --- | --- | --- |
| `provider` | `android` | Choose `android`, `webcam`, or `scrcpy`. Each provider has its own calibration. |
| `android.adb` | `adb` | Path to Windows ADB. An installer-managed copy is used if present. |
| `android.serial` | Empty | Uses the sole authorized USB phone. Set the exact ADB serial for multiple devices. |
| `android.timeout` | 12 seconds | Response deadline for each authenticated request. ADB discovery and the status preflight have independent timeouts. |
| `android.rotation` | 0 | Clockwise rotation in 90° increments. Recalibrate after changing it. |
| `image.max_side` | 3200 | Output long edge from 512 to 8000 pixels. Increase to 4000 for very fine script. |
| `image.grayscale` | true | Grayscale output. Set false for colored ink and paper-relative white balance. |
| `image.trim` | false | Optional blank-margin trim. Leave off for isolated faint symbols near the edges. |
| `image.auto_page` | false | Try a large, closed page quadrilateral if no manual calibration exists. If detection fails, retain the original framing. |
| `image.quality_check` | true | Reject obviously dark, near-blank, or soft processed shots. F9 bypasses it. |
| `image.min_sharpness` | 8 | Laplacian-variance floor at reduced size. Lower only when usable pencil shots are rejected. |
| `paste.auto_submit` | false | Attempts Enter only in the same validated composer after detecting a new named attachment and an enabled Send button. |
| `paste.submit_delay` | 4 seconds | Maximum wait for accessibility evidence before falling back to manual Enter. |
| `history.enabled` | false | Store captures under `%LOCALAPPDATA%\InkSync\history`. |
| `history.limit` | 30 | Maximum retained images when history is enabled. |

The editable hotkey keys are `capture`, `raw`, `preview`, `changed`, and `clipboard`. Use F1–F24 or a letter or digit with one or more of Ctrl, Shift, Alt, or Win. Windows can reserve combinations even when they are valid. InkSync reports registration failures in the tray and log. Close the app before removing `InkSync.lnk` from the current user's Startup folder if you enabled startup.

Pairing keys are generated on the phone. Windows accepts grouped or ungrouped keys and verifies a candidate against the connected phone before replacing the saved key. The desktop stores it as `pairing.dat` under `%LOCALAPPDATA%\InkSync` using Windows per-user data protection. On first use, an older `pairing.txt` is migrated in place. [Windows Data Protection API](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)

## Android

Camera selection uses rear-facing Camera2 IDs and field-of-view metadata to choose the main wide lens. Set **Camera ID override** on the phone if necessary. The app attempts the largest standard JPEG reported for that ID, then tries smaller standard sizes when session setup fails. The optional maximum-resolution checkbox tries the distinct Camera2 maximum-resolution JPEG stream only when advertised. The measured S22 Ultra configuration did not advertise that map.

Use **Camera status** in the tray for the selected ID, available JPEG sizes, supported controls, and latest exposure/focus readings. **Focus and exposure** offers focus, AE, and AWB locks. To change controls manually from PowerShell, use:

    .venv\Scripts\python -m inksync controls '{"focus_diopters":2.5}'
    .venv\Scripts\python -m inksync controls '{"iso":100,"exposure_ns":12500000}'
    .venv\Scripts\python -m inksync controls '{"ev_steps":2,"awb_mode":5}'
    .venv\Scripts\python -m inksync controls '{"focus":"auto","auto_exposure":true,"awb_mode":1}'

Send focus locking on its own with `{"focus":"lock"}`. The remaining supported switches are `exposure_lock` and `wb_lock`. Numeric white balance presets are Camera2's `CONTROL_AWB_MODE` values. Manual ISO and shutter require the same command and a camera that exposes manual sensor control. Controls reset at every study session. The desktop UI can lock settings after previewing a page.

## USB webcam

Set `provider` to `webcam`. `webcam.index` defaults to automatic, with the Logitech C920 preferred when its DirectShow name is found. List devices with `python -m inksync webcams` from the environment. Set `webcam.backend` to `auto` (DirectShow then Media Foundation), `dshow`, or `msmf`, and set width and height as needed. The default request is 1920×1080 MJPEG. Confirm negotiated resolution in Camera status. Backends can enumerate devices in different orders. Set the index explicitly if the wrong device opens.

Set numeric properties in `webcam.controls` using `autofocus`, `focus`, `auto_exposure`, `exposure`, `auto_wb`, `white_balance`, `gain`, `brightness`, `contrast`, `saturation`, `sharpness`, or `gamma`. A value of `null` skips that property. Drivers control available values, units, and defaults. Rejected properties are reported in the log.

## scrcpy video fallback

Run `.\Install.ps1 -Scrcpy`, then choose `provider: "scrcpy"`. Stop the Android companion's study session before starting the desktop app in scrcpy mode. This provider depends on the official scrcpy 3.3.4 standalone server and PyAV.

Set `scrcpy.camera_id` to a verified rear main ID. The measured S22 Ultra uses ID 0. Set `scrcpy.width` and `scrcpy.height` together, or leave both zero for the server's default selection. For a tested high-resolution configuration use 4000, 3000, `bitrate: 48000000` and `fps: 15`. Use `scrcpy.encoder` to override the automatic H.264 encoder selection. If encoding fails, try 3840×2160 or lower. Set `scrcpy.rotation` to 0, 90, 180, or 270. To list sizes, use the matching [scrcpy CLI](https://github.com/Genymobile/scrcpy/blob/v3.3.4/doc/camera.md) with `--list-camera-sizes`.
