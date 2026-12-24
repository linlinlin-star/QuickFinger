<h1 align="center"><img src="docs/QuickFinger.png" alt="QuickFinger" width="660"></h1>

<p align="center"><a href="README.md">English</a> | <b>简体中文</b></p>


QuickFinger 是一个基于 MediaPipe Gesture Recognizer 与手部 21 关键点几何规则的实时手势操控工具，把摄像头识别到的手势映射为鼠标和键盘操作。

## 安装说明（Windows）

从 [GitHub Releases](https://github.com/linlinlin-star/QuickFinger/releases/latest) 下载：

- **`QuickFinger-Setup-v*.exe`（推荐，安装向导）** — 中文安装向导，欢迎页与完成页使用 QuickFinger 项目图标风格的侧边图。安装时可在“选择目标位置”页面自定义安装目录（默认 `%LocalAppData%\Programs\QuickFinger`，无需管理员权限），并创建开始菜单快捷方式、可选的桌面快捷方式和卸载程序。安装完成后默认最小化到系统托盘并直接接入手势控制，可从托盘菜单打开控制面板。
- **`quickefiger-windows.exe`（便携版）** — 单文件可执行程序，放到任意可写目录即可双击运行，无需安装。

个人设置与校准数据保存在 `%AppData%\QuickFinger`。内置更新功能会从 GitCode Releases 或 GitHub Releases 获取最新版（默认自动：并发实测两边的 Releases 接口，优先向响应更快且可达的一方取更新，首选源没有比当前更新的版本或失败时自动回落另一方；也可用环境变量 `QUICKFINGER_UPDATE_SOURCE=gitcode` 或 `github` 强制指定更新源），并替换安装目录里的 `QuickFinger.exe`，因此使用默认的用户目录（或其他可写目录）可自动更新；如果自定义到 `Program Files` 等受保护目录，更新时会提示手动下载安装包。卸载程序不会删除个人设置。

## 构建与打包

```powershell
cd mediapipe_demo

# 1. 生成单文件程序 mediapipe_demo\dist\quickefiger.exe
.\.venv\Scripts\python.exe build_release.py

# 2. 用 Inno Setup 编译安装向导（ISCC 需已安装，输出到 release\）
ISCC.exe /DAppVersion=0.0.3 ..\installer\QuickFinger.iss
```

推送 `v*` 标签时，GitHub Actions 会自动构建并同时发布 `quickefiger-windows.exe` 与 `QuickFinger-Setup-v<版本>.exe`。

## 手势映射

| 手势图 | 手势 | 动作 |
| :---: | --- | --- |
| <img src="docs/gestures/pinch.jpg" width="120" alt="拇指与食指捏合"> | 拇指 + 食指捏合（pinch） | 捏住移动鼠标指针（相对移动），松开停止 |
| <img src="docs/gestures/two_fingers.jpg" width="120" alt="双指并拢"> | 双指并拢（two_fingers） | 朝上 / 下 / 左 / 右移动并保持 → 对应方向连续滚动 |
| <img src="docs/gestures/five_pinch.jpg" width="120" alt="五指捏合"> | 五指捏合 | 捏住 = 左键按住 / 拖动选取，松开 = 抬起 |
| <img src="docs/gestures/thumb_up.jpg" width="120" alt="点赞"> | 点赞 Thumb_Up | 保持约 0.2 秒触发一次左键双击（手心/手背均可识别，松开后再重新触发） |
| <img src="docs/gestures/victory.jpg" width="120" alt="剪刀手"> | 剪刀手 Victory | 左键单击 |
| <img src="docs/gestures/iloveyou.jpg" width="120" alt="我爱你手势"> | 我爱你 ILoveYou | 右键单击 |
| <img src="docs/gestures/rock.jpg" width="120" alt="摇滚手势"> | 摇滚手势 Rock（食指 + 小指竖起、拇指收拢，自研几何） | 保持约 0.2 秒发送 Enter 回车（一次保持触发一次，松开后再触发） |
| <img src="docs/gestures/open_palm.jpg" width="120" alt="张开手掌"> | 张开手掌 Open_Palm | 长按设定时长（默认 3 秒，可在控制面板单独调整）= Win+Tab（任务视图） |
| <img src="docs/gestures/closed_fist.jpg" width="120" alt="握拳"> | 握拳 Closed_Fist | 长按设定时长（默认 3 秒，可在控制面板单独调整）= Win+D（显示 / 恢复桌面） |
| <img src="docs/gestures/thumb_down.jpg" width="120" alt="大拇指向下"> | 倒赞 Thumb_Down（自研几何） | 竖起大拇指向下，长按约 1 秒进入 / 退出音量模式；模式内拇指 + 食指捏合 = 音量 −，拉开 = 音量 + |
| <img src="docs/gestures/pointing_up.jpg" width="120" alt="食指指向"> | 食指指向 Pointing_Up（食指伸直、其余三指蜷起，自研几何） | 食指指向哪个方向（上 / 下 / 左 / 右）就映射对应方向键 ↑ / ↓ / ← / →，保持指向连续触发 |
| <img src="docs/gestures/middle_up.jpg" width="120" alt="竖起中指"> | 竖起中指 Middle_Up（自研几何） | 长按约 1 秒进入 / 退出亮度模式；模式内拇指 + 食指捏合 = 亮度 −，拉开 = 亮度 + |
| <img src="docs/gestures/six_up.jpg" width="120" alt="六手势（拇指和小指伸出）"> | 六手势 Six_Up（拇指 + 小指伸出，自研几何） | 长按约 1 秒进入 / 退出缩放模式；模式内拇指 + 食指捏合 = 缩小，拉开 = 放大 |
| <img src="docs/gestures/four_fingers.jpg" width="120" alt="四指伸直、大拇指贴合掌心"> | 四指伸直 + 大拇指贴合掌心 Four_Fingers（自研几何） | 按设定触发时间（默认 0 秒，立即触发；可在控制面板「长按与冷却」中调整 0~3 秒）打开 Windows 语音输入（Win+H）；持续保持手势则一直输入，松开约 0.3 秒后自动停止 |