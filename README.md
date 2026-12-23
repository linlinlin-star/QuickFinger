<h1 align="center"><img src="docs/QuickFinger.png" alt="QuickFinger" width="660"></h1>

<p align="center"><b>English</b> | <a href="README.zh-CN.md">简体中文</a></p>

QuickFinger is a real-time gesture control tool powered by MediaPipe Gesture Recognizer and geometric rules over 21 hand landmarks, mapping gestures detected by the camera to mouse and keyboard actions.

## Gesture Mapping

| Gesture | Name | Action |
| :---: | --- | --- |
| <img src="docs/gestures/pinch.jpg" width="120" alt="Thumb and index finger pinch"> | Thumb + index finger pinch | Pinch to move the cursor (relative movement); release to stop |
| <img src="docs/gestures/two_fingers.jpg" width="120" alt="Two fingers together"> | Two fingers together | Hold up / down / left / right to scroll continuously in that direction |
| <img src="docs/gestures/five_pinch.jpg" width="120" alt="Five-finger pinch"> | Five-finger pinch | Pinch = hold left button / drag-select; release = lift |
| <img src="docs/gestures/thumb_up.jpg" width="120" alt="Thumbs up"> | Thumb_Up | Hold to zoom in (Ctrl + scroll up) |
| <img src="docs/gestures/thumb_down.jpg" width="120" alt="Thumbs down"> | Thumb_Down | Hold to zoom out (Ctrl + scroll down) |
| <img src="docs/gestures/victory.jpg" width="120" alt="Victory sign"> | Victory | Left click |
| <img src="docs/gestures/iloveyou.jpg" width="120" alt="I love you gesture"> | ILoveYou | Right click |
| <img src="docs/gestures/open_palm.jpg" width="120" alt="Open palm"> | Open_Palm | Hold for the configured duration (default 3 s) = Win+Tab (Task View); adjustable separately in the control panel |
| <img src="docs/gestures/closed_fist.jpg" width="120" alt="Closed fist"> | Closed_Fist | Hold for the configured duration (default 3 s) = Win+D (Show / restore desktop); adjustable separately in the control panel |