# Troubleshooting

| Symptom | What to check |
| --- | --- |
| ADB sees no authorized USB phone | Run Windows `adb devices -l`. Unlock the phone, accept the USB debugging dialog, and try a data-capable cable or another port. If WSL owns the USB device via USB/IP, detach it from WSL so Windows ADB can use it. |
| Pairing fails | Accept the USB debugging prompt and start a study session on the phone. Enter the current key from **Show or hide pairing key**. A rejected key leaves the previous pairing in place. |
| A phone or Windows computer was replaced | Set the new phone's key using **Pair phone** in the Windows tray. Use **Forget phone** to remove a saved key on Windows. To revoke access from all previously paired computers, stop the phone study session, select **Reset pairing key**, and pair again. |
| Phone connected but no image | Open the companion and start an explicit study session while it is visible. Close the Samsung Camera app and scrcpy. On Android 14, starting a camera service from the background is restricted. |
| Still capture timed out after disconnect | Reconnect and authorize USB. The next hotkey preflights the connection and creates a new forward. Restart the phone study session if the camera itself was evicted. A timed-out shutter is never silently repeated. |
| F8 copies without pasting | Use a normal browser window, focus the composer inside an existing chat, and leave focus there through capture. Chrome's English UI was verified. Other browsers, localizations, app-mode windows, and future accessibility changes may fall back to clipboard-only. Ctrl+V manually in the intended chat. |
| Pasted image does not appear | Use the same Windows privilege level for InkSync and the browser. Wait for browser upload after paste. If the browser still rejects paste, use Ctrl+Shift+F8 and paste manually to isolate focus versus clipboard issues. |
| Auto-submit waits | Press Enter when the image is ready. InkSync only attempts automatic submission when the attachment and send control are exposed through browser accessibility. |
| A hotkey does nothing | Check the tray icon and the log. Some combinations are reserved or already taken. Change the affected binding and restart InkSync. |
| Image rotated or crop clipped | Change the provider's rotation in JSON if needed. Use F10, Freeze still, Reset corners, and save the four corners. Include clearance around existing and future lines. |
| Faint marks disappear | Disable margin trimming, use diffuse lighting, lock focus on the paper, and compare F9 with F8. Increase `image.max_side` if the camera image has fine detail. |
| Shift+F8 sends a full page | This is expected on the first image in a chat, after a calibration change, or when movement, occlusion, or ambiguous differences make a crop unsafe. |
| Wrong webcam or black preview | List the DirectShow devices and set the index explicitly. Test both `dshow` and `msmf`. Verify Windows camera privacy settings and close other camera apps. |
| APK update signature mismatch | Build with the same signing key. Reinstalling with a different key requires removing the prior app and pairing again. |

To remove the Windows tray app, exit it, remove the extracted project or package directory and any startup shortcut you created, and remove `%LOCALAPPDATA%\InkSync` if you no longer need the configuration or capture history. Remove the phone companion through Android's app settings.
