<h1 align="center"><img src="docs/QuickFinger.png" alt="QuickFinger" width="660"></h1>

<p align="center"><b>English</b> | <a href="README.zh-CN.md">简体中文</a></p>

QuickFinger is a real-time gesture control tool powered by MediaPipe Gesture Recognizer and geometric rules over 21 hand landmarks, mapping gestures detected by the camera to mouse and keyboard actions.

## Installation (Windows)

Download from [GitHub Releases](https://github.com/linlinlin-star/QuickFinger/releases/latest):

- **`QuickFinger-Setup-v*.exe` (recommended installer)** — runs a wizard with a custom QuickFinger icon-style sidebar. You can choose any install directory on the directory page (default: `%LocalAppData%\Programs\QuickFinger`, no administrator rights required). It creates Start Menu shortcuts, an optional desktop shortcut, and an uninstaller. After installation QuickFinger starts in the system tray and takes over mouse control by default; open the control panel from the tray menu.
- **`quickefiger-windows.exe` (portable)** — a single executable that can be placed and run from any writable folder without installation.

Settings and calibration data are stored per user in `%AppData%\QuickFinger`. The built-in updater reads GitCode Releases or GitHub Releases (auto by default: it probes both Releases endpoints concurrently and prefers the faster reachable source, falling back to the other source when the preferred one has no newer release or fails; you can pin a source with `QUICKFINGER_UPDATE_SOURCE=gitcode` or `github`) and replaces `QuickFinger.exe` inside the install directory, so installing to the default per-user directory (or another writable directory) allows in-place updates. If installed in a protected folder such as `Program Files`, download and run the new installer manually when prompted. Uninstalling keeps your personal settings.

## Gesture Mapping

| Gesture | Name | Action |
| :---: | --- | --- |
| <img src="docs/gestures/pinch.jpg" width="120" alt="Thumb and index finger pinch"> | Thumb + index finger pinch | Pinch to move the cursor (relative movement); release to stop |
| <img src="docs/gestures/two_fingers.jpg" width="120" alt="Two fingers together"> | Two fingers together | Hold up / down / left / right to scroll continuously in that direction |
| <img src="docs/gestures/five_pinch.jpg" width="120" alt="Five-finger pinch"> | Five-finger pinch | Pinch = hold left button / drag-select; release = lift |
| <img src="docs/gestures/thumb_up.jpg" width="120" alt="Thumbs up"> | Thumb_Up | Hold for about 0.2 s to double-click (left button); works with palm or back of hand, release before triggering again |
| <img src="docs/gestures/victory.jpg" width="120" alt="Victory sign"> | Victory | Left click |
| <img src="docs/gestures/iloveyou.jpg" width="120" alt="I love you gesture"> | ILoveYou | Right click |
| <img src="docs/gestures/rock.jpg" width="120" alt="Rock on gesture"> | Rock (index + pinky extended, thumb tucked, custom geometry) | Hold for about 0.2 s to press Enter; triggers once per hold, release before triggering again |
| <img src="docs/gestures/open_palm.jpg" width="120" alt="Open palm"> | Open_Palm | Hold for the configured duration (default 3 s) = Win+Tab (Task View); adjustable separately in the control panel |
| <img src="docs/gestures/closed_fist.jpg" width="120" alt="Closed fist"> | Closed_Fist | Hold for the configured duration (default 3 s) = Win+D (Show / restore desktop); adjustable separately in the control panel |
| <img src="docs/gestures/thumb_down.jpg" width="120" alt="Thumbs down"> | Thumb_Down (custom geometry) | Hold thumbs down for about 1 s to enter / exit Volume mode; pinch thumb + index finger = volume down, spread them apart = volume up |
| <img src="docs/gestures/pointing_up.jpg" width="120" alt="Pointing finger"> | Pointing_Up (index extended, other three fingers curled, custom geometry) | Point the index finger up / down / left / right to send the matching arrow key ↑ / ↓ / ← / →; keep pointing to repeat |
| <img src="docs/gestures/middle_up.jpg" width="120" alt="Middle finger up"> | Middle_Up (custom geometry) | Hold for about 1 s to enter / exit Brightness mode; pinch thumb + index finger = brightness down, spread them apart = brightness up |
| <img src="docs/gestures/six_up.jpg" width="120" alt="Six gesture with thumb and pinky extended"> | Six_Up (thumb + pinky extended, custom geometry) | Hold for about 1 s to enter / exit Zoom mode; pinch thumb + index finger = zoom out, spread them apart = zoom in |
| <img src="docs/gestures/four_fingers.jpg" width="120" alt="Four fingers extended with thumb tucked into the palm"> | Four_Fingers (four fingers extended, thumb tucked into palm, custom geometry) | Starts Windows voice typing (Win+H) after the configured trigger time (default 0 s = instantly; adjustable 0–3 s in the control panel under Hold & cooldown); keep holding the gesture to keep dictating, release for about 0.3 s to stop automatically |