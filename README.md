# quickefiger — MediaPipe 手势操控鼠标

基于 MediaPipe Gesture Recognizer 和手部 21 个关键点几何规则，把摄像头里的手势映射为 Windows 鼠标 / 键盘操作。主程序为 `mediapipe_demo/run_dynamic_control.py`，配套测试场、手势设计器、评测脚本与评测报告。

## 目录结构

```
quickefiger/
├── mediapipe_demo/                主程序与评测脚本
│   ├── run_dynamic_control.py     主入口：动态手势 + 静态手势 → 鼠标 / 快捷键
│   ├── run_mouse_control.py       早期鼠标控制版本
│   ├── test_field.py              测试场：识别 → 动作实时比对
│   ├── gesture_lab.py             自定义手势录制 / 测试
│   ├── run_stream.py              流式识别（LIVE_STREAM）
│   ├── run_demo.py                图片手势识别演示
│   ├── eval_*.py                  评测脚本（手势素材 / 双指方向 / 朝下姿态）
│   ├── assets/                    模型 gesture_recognizer.task 与示例输入
│   ├── outputs/                   运行生成物（不入库）
│   └── .venv/                     Python 虚拟环境（不入库）
├── gesture_media/                 评测素材与报告
│   ├── README.md                  手势与素材映射、图片 / 视频清单
│   ├── EVAL_REPORT.md             评测总报告
│   └── user_clip/                 用户片段评测与各专项修复记录
└── .gitignore
```

## 手势映射（`run_dynamic_control.py`）

| 手势 | 识别方式 | 动作 |
|---|---|---|
| 拇指 + 食指捏合（pinch） | 关键点几何 | 捏住移动鼠标指针（相对移动），松开停止 |
| 双指并拢（two_fingers） | 关键点几何 | 朝上 / 下 / 左 / 右移动并保持 → 对应方向连续滚动；手短暂出画 0.5 s 内保留滑动原点 |
| 五指捏合 | 关键点几何（五指尖聚拢） | 捏住 = 左键按住 / 拖动选取，松开 = 抬起 |
| 点赞 Thumb_Up | 内置分类 + 几何校验 | 按住连续放大（Ctrl + 滚轮↑） |
| 倒赞 Thumb_Down | 内置分类 + 几何校验 | 按住连续缩小（Ctrl + 滚轮↓） |
| 剪刀手 Victory | 内置分类 + V 几何补位 | 左键单击（0.35 s 冷却，同一保持期不连点） |
| 我爱你 ILoveYou | 内置分类 | 右键单击 |
| 张开手掌 Open_Palm | 内置分类，长按 3 s | Win+Tab（任务视图） |
| 握拳 Closed_Fist | 内置分类，长按 3 s | Win+D（显示 / 恢复桌面） |

## 运行

在 `mediapipe_demo` 目录下用 PowerShell 执行（使用已有的 `.venv`）：

```powershell
# 安全预览：摄像头实时识别，不注入系统事件
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save

# 真正接管鼠标 / 键盘（按 q / ESC 退出）
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control

# 离线干跑测试（视频输入）
.\.venv\Scripts\python.exe run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast
```

测试场：`.\.venv\Scripts\python.exe test_field.py`（摄像头 0 实时测试）。

## 评测与报告

- [gesture_media/README.md](gesture_media/README.md)：素材清单与对应性校验
- [gesture_media/EVAL_REPORT.md](gesture_media/EVAL_REPORT.md)：评测总报告
- [gesture_media/user_clip/README.md](gesture_media/user_clip/README.md)：用户视频评测与状态机调参
  - `down_poses/` 双指朝下专项
  - `zoom_stop/` 点赞 / 倒赞缩放停止修复
  - `five_pinch/` 五指捏合 = 左键按住 / 拖动
  - `iloveyou_right_click/` 我爱你手势 = 右键单击
  - `hold_hotkeys/` 静态长按 3 秒 = 系统快捷键
  - `victory_sensitivity/` 剪刀手左键单击灵敏度修复

## CI（GitHub Actions）

- `.github/workflows/ci-lint.yml`：push `main` / PR 时做语法检查（`compileall` + `ruff` 的 `E9,F63,F7,F82`）。
- `.github/workflows/ci-tests.yml`：push `main` / PR 时在 `windows-latest` 上跑 4 个状态机仿真测试；图片素材不入库，测试自动改用 `gesture_media/user_clip/fixtures/landmarks.json` 里的关键点 fixture。
- `.github/workflows/release.yml`：push `v*` 标签时在 Windows / macOS / Linux 上用 PyInstaller 打包可执行文件并创建 GitHub Release（手动触发只打包、不发 Release）。打包入口为 `mediapipe_demo/build_release.py`。
- 依赖版本见 `requirements.txt`。注意：当前手势操控后端是 Windows 专用（`ctypes.windll` / Win+Tab / Win+D），macOS / Linux 包只能预览，`--control` 需先做跨平台后端适配。

## Git 约定

以下内容由 `.gitignore` 排除，不入库：`.venv/`、`__pycache__/`、`*.log`、`mediapipe_demo/outputs/` 全部生成物、`gesture_media` 下网上搜集的图片 / 视频素材，以及用户个人视频与截图（`gesture_media/user_clip/videos/`、`gesture_media/user_clip/down_poses/down_0*.png`）。仓库只保留源码、文档、测试脚本和 `user_clip` 下的结果 JSON。