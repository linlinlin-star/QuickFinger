<h1 align="center"><img src="docs/QuickFinger.png" alt="QuickFinger" width="660"></h1>

<p align="center"><a href="README.md">English</a> | <b>简体中文</b></p>


QuickFinger 是一个基于 MediaPipe Gesture Recognizer 与手部 21 关键点几何规则的实时手势操控工具，把摄像头识别到的手势映射为鼠标和键盘操作。

## 手势映射

| 手势图 | 手势 | 动作 |
| :---: | --- | --- |
| <img src="docs/gestures/pinch.jpg" width="120" alt="拇指与食指捏合"> | 拇指 + 食指捏合（pinch） | 捏住移动鼠标指针（相对移动），松开停止 |
| <img src="docs/gestures/two_fingers.jpg" width="120" alt="双指并拢"> | 双指并拢（two_fingers） | 朝上 / 下 / 左 / 右移动并保持 → 对应方向连续滚动 |
| <img src="docs/gestures/five_pinch.jpg" width="120" alt="五指捏合"> | 五指捏合 | 捏住 = 左键按住 / 拖动选取，松开 = 抬起 |
| <img src="docs/gestures/thumb_up.jpg" width="120" alt="点赞"> | 点赞 Thumb_Up | 按住连续放大（Ctrl + 滚轮↑） |
| <img src="docs/gestures/thumb_down.jpg" width="120" alt="倒赞"> | 倒赞 Thumb_Down | 按住连续缩小（Ctrl + 滚轮↓） |
| <img src="docs/gestures/victory.jpg" width="120" alt="剪刀手"> | 剪刀手 Victory | 左键单击 |
| <img src="docs/gestures/iloveyou.jpg" width="120" alt="我爱你手势"> | 我爱你 ILoveYou | 右键单击 |
| <img src="docs/gestures/open_palm.jpg" width="120" alt="张开手掌"> | 张开手掌 Open_Palm | 长按设定时长（默认 3 秒，可在控制面板单独调整）= Win+Tab（任务视图） |
| <img src="docs/gestures/closed_fist.jpg" width="120" alt="握拳"> | 握拳 Closed_Fist | 长按设定时长（默认 3 秒，可在控制面板单独调整）= Win+D（显示 / 恢复桌面） |