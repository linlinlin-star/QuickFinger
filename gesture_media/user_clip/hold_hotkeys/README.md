# 静态长按 3 秒 = 系统快捷键（Open_Palm → Win+Tab，Closed_Fist → Win+D）

## 一句话结论

在 `run_dynamic_control.py --control` 里，两个此前没有映射的内置静态手势现在支持**按住设定时长触发系统快捷键**（默认 3 秒；控制面板中「长按触发」分组按动作分别调整 `win_tab_hold_s` / `win_d_hold_s`）：

| 手势 | 长按 3 秒动作 | 目标 |
|---|---|---|
| **Open_Palm（张开手掌）** | `win_tab()` → `Win+Tab` | 打开任务视图，展示后台所有任务 / 虚拟桌面 |
| **Closed_Fist（握拳）** | `win_d()` → `Win+D` | 显示桌面（清空桌面任务；再按一次恢复窗口） |

- 计时基于**去抖后**的 `static_gesture`（进入 2 帧 / 退出 3 帧）：中途 2 帧 `None` 闪烁不会打断计时；
- 一次按住只触发一次，松开（换手势）才重新计时；触发后继续按住不连发；
- 只在动态手势空闲时计时（双指 / 捏合 / 五指捏合占用时清零），其它静态手势（点赞、剪刀手、我爱你）不会触发。

## 手势映射（改后，共 6 项）

| 手势 | 动作 |
|---|---|
| 拇指 + 食指捏合 | 移动鼠标指针 |
| 食指 + 中指并拢，朝上/下/左/右移动保持 | 连续滚动 |
| 五指捏合（五指聚拢） | 左键按住 / 拖动选取（快捏一下 = 左键单击） |
| 点赞 Thumb_Up / 倒赞 Thumb_Down | 按住 Ctrl+滚轮 放大 / 缩小 |
| 剪刀手 Victory | 左键单击 |
| 我爱你 ILoveYou | 右键单击 |
| **张开手掌 Open_Palm** | **按住 3 秒 → Win+Tab（展示后台任务）** |
| **握拳 Closed_Fist** | **按住 3 秒 → Win+D（显示桌面）** |

仍无动作的内置手势：`Pointing_Up`（食指向上指）。

## 改动（`mediapipe_demo/run_dynamic_control.py`）

1. **绑定表**（类常量）：
   ```python
   STATIC_HOLD_S = 3.0
   STATIC_HOLD = {
       "Open_Palm":   {"action": "win_tab", "hotkey": "Win+Tab", "cn": "展示后台任务", "color": SKY},
       "Closed_Fist": {"action": "win_d",   "hotkey": "Win+D",   "cn": "显示桌面",     "color": LIME},
   }
   ```
   模块色板新增 `SKY=(120,200,255)`、`LIME=(168,226,110)`。
2. **后端新增热键方法**：
   - `WinMouseBackend`：新增常量 `VK_LWIN=0x5B`、`VK_TAB=0x09`、`VK_D=0x44`；
     `_win_hotkey(vk, name)`：`keybd_event(VK_LWIN 按下)` → `try: 按下/抬起 vk` → `finally: 抬起 VK_LWIN`；
     `win_tab()` / `win_d()` 调它并 `counts[name] += 1`，`--debug-metrics` 打 `HOTKEYDBG <name> <目标窗口>`；
   - `DryRunBackend.win_tab()/win_d()`：只计数。
   - 注：`Win+D` 会把预览窗自身也最小化（用户明确要 Win+D 的原生行为），再握拳长按 3s 或任务栏点回即可恢复。
3. **控制器长按状态机**（`DynamicMouseController`）：
   - 新增字段 `_hold_gesture / _hold_start / _hold_fired / last_hold_fire_time / last_hold_fire_gesture / hold_counts`；
   - `hold_progress()` 返回 0..1 进度（HUD 进度条用）；
   - `_update_static()` 在点击分支之后、`if not allowed` 之前插入长按块：
     `hold_spec = self.STATIC_HOLD.get(self.static_gesture) if allowed else None`；
     手势切换 → 重置 `_hold_start=clock, _hold_fired=False`；同手势按住未触发且 `clock-_hold_start >= 3.0`
     → `_hold_fired=True`、`last_hold_fire_*` 记录、`hold_counts[action]+=1`、`getattr(backend, action)()`、
     toast `"{cn} · {hotkey}"`、动作日志 `action=win_tab/win_d, gesture=..., x, y`；`hold_spec is None` 时清零；
   - `summary()` 增加 `"hold_counts": dict(self.hold_counts)`。
4. **HUD 重排**（静态行从 4 → 6 行，960×540 下不裁切）：
   - 面板竖向常数：`header 38 + 3×41 + 图例标题 22 + 2×18 + 静态标题 24 + 6×25 + 底边距 24 = 417`，底边 96+417=513 < 540；
   - 滚轮图例改为 **2×2 网格**（`cell_w=138*s`），静态 6 行改为**单行样式**（左圆点+名称，右侧右对齐描述）：
     Thumb_Up 按住放大 · Ctrl+滚轮↑ / Thumb_Down 按住缩小 · Ctrl+滚轮↓ / Victory 左键单击 / ILoveYou 右键单击 /
     Open_Palm 按住 3 秒 · 展示后台任务（SKY）/ Closed_Fist 按住 3 秒 · 显示桌面（LIME）；
   - 长按命中行高亮，行底画进度条（底槽 `(40,52,68)`，填充=手势色，`prog = 1.0 if _hold_fired else hold_progress()`）；
   - 左下状态卡新增长按分支：计时中 `big="继续按住"`、`sub="Open_Palm · 展示后台任务（1.8/3s）"`；
     已触发 `big="展示后台任务"`、`sub="Open_Palm · 已触发 Win+Tab · 松开后可再来"`；默认等待态副标题改为 `"None · 手势列表见右侧面板"`。
5. 文件头 docstring 与 argparse 描述补上两条长按映射。

## 测试（`test_hold_hotkeys.py`，DryRunBackend 状态机仿真，18 项全过）

| 用例 | 结果 |
|---|---|
| H1 Open_Palm 按 2.5s 不触发（`_hold_gesture=Open_Palm`，未触发） | PASS |
| H1b 2.5s 时进度 ≈ 2.5/3（实测 0.811） | PASS |
| H2 按满 3.2s 触发 1 次 `win_tab`，`last_hold_fire_gesture=Open_Palm` | PASS |
| H2b 触发后继续按住 2s 不重复触发 | PASS |
| H2c 动作日志 `win_tab`（gesture=Open_Palm） | PASS |
| H3 松开后重新长按 → 第 2 次 Win+Tab | PASS |
| H4 Closed_Fist 按 2.9s 不触发 Win+D（进度 0.94） | PASS |
| H4b 松开即取消计时（`_hold_gesture=None`，进度 0） | PASS |
| H4c 重新长按 3.2s → Win+D 1 次且不触发 Win+Tab | PASS |
| H4d 触发后继续按住不重复 Win+D | PASS |
| H5 中途 2 帧 None 闪烁不重置计时 | PASS |
| H6 动态手势（双指关键点）占用 → 长按计时清零 | PASS |
| H6b 回到空闲后重新按 1.5s 不触发 | PASS |
| H6c 再按满 3s → 触发 Win+Tab | PASS |
| H7 Open_Palm 2s 后直接切 Closed_Fist 2s → 都没触发 | PASS |
| H7b 继续按 Closed_Fist 满 3s → 只触发 Win+D | PASS |
| H8 其它静态手势（点赞/剪刀手/我爱你）不触发 win_tab/win_d | PASS |
| H9 `WinMouseBackend` 有 `win_tab/win_d` 且 `VK_LWIN/VK_TAB/VK_D`、`STATIC_HOLD_S==3.0` | PASS |

## 实机验证（`test_win_hotkey_live.py`，Windows 本机真实 `keybd_event`）

直接调用 `WinMouseBackend.win_tab()/win_d()` 发真实按键，`PIL.ImageGrab` 每步截图：

| 步骤 | 截图 | 观察到 |
|---|---|---|
| 触发前 | （略） | 正常桌面 + 各窗口 |
| `win_tab()` | `live_win_tab.jpg` | **任务视图打开**：所有窗口缩略图 + 底部“桌面 1 / 新建桌面” |
| 发 `Esc` 关闭任务视图 | （略） | 回到原桌面，窗口全部还原 |
| `win_d()` | `live_win_d.jpg` | **显示桌面**：只剩壁纸和桌面图标，所有窗口最小化（含预览窗） |
| 再 `win_d()` | （略） | 所有窗口恢复原位 |

`HOTKEYDBG` 日志同时打印了发送前的目标窗口 (`under=... fg=...`) 与 `counts={'win_tab': 1, 'win_d': 2}`。
实机 HUD 截图 `live_hud.png`：6 行静态列表（Open_Palm / Closed_Fist 两行可见）+ 2×2 滚轮图例完整不裁切。

## 回归 / 验证

- `run_dynamic_control.py` py_compile 通过；
- `gesture_media/user_clip/five_pinch/test_five_pinch.py` → 12 项全过；
- `gesture_media/user_clip/iloveyou_right_click/test_iloveyou_right_click.py` → 7 项全过；
- `eval_gesture_media.py --tag five_pinch` → 图片 9/9；视频 pipeline 35.0% / macro 39.8%（与基线一致）；
- 干跑 `run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save` →
  `counts={'zoom_in': 13, 'left_click': 1}`、`click_counts={'left': 1}`、`drag_counts={}`、`hold_counts={}`（结果与基线一致）；
- 离线 HUD 渲染（960×540）：`hud_check_hold.png`（握拳 1.8/3s，进度条 60%）、`hud_check_hold_fired.png`（Open_Palm 刚触发，toast+状态卡）；
- 实机：`pythonw run_dynamic_control.py --control` 已重启加载新代码（`control=ON | fallback=ON | zoom_gate=ON | five_pinch=ON`），`live_hud.png` 确认新 HUD。

## 说明 / 限制

- 长按识别依赖 MediaPipe 内置分类器把张开手掌 / 握拳稳定判为 `Open_Palm` / `Closed_Fist` 满 3 秒；如果实机手位变化导致标签抖动，可 `--debug-metrics` 看 `g=... sc=...`，必要时调 `STATIC_HOLD_S`。
- 触发后 `Win+Tab` 打开任务视图，本程序不会帮你关闭（用户自己 `Esc` 或点选窗口）；`Win+D` 最小化全部窗口，预览窗也会被最小化，但采集循环不会停：实测 `win_d()` 最小化 4.5s 再 `win_d()` 恢复，HUD 帧计数 4214 → 4329（约 6s 内 115 帧，约 20 FPS，与最小化前一致），即恢复后无需重开程序，继续握拳长按 3s 即可再次切换显示桌面。
- 动作落在系统 shell（无需激活目标窗口），与左/右键单击“落在指针所在窗口”不同。
- `Win+D` 会把桌面上的窗口全部最小化，属于用户明确要求的原生行为；在演示/录屏前请留意。

## 复现

```powershell
cd D:\Dwork\quickefiger\mediapipe_demo
# 状态机单测（不真实发按键）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\hold_hotkeys\test_hold_hotkeys.py
# 实机热键验证（会真的切任务视图 / 最小化再恢复所有窗口，约 10 秒后自动还原）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\hold_hotkeys\test_win_hotkey_live.py
# 回归
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\test_five_pinch.py
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\iloveyou_right_click\test_iloveyou_right_click.py
.\.venv\Scripts\python.exe eval_gesture_media.py --tag five_pinch
# 实机
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control
```

## 目录内容

- `test_hold_hotkeys.py` / `test_hold_hotkeys_result.json`：18 项长按状态机仿真用例与结果
- `test_win_hotkey_live.py`：实机热键验证脚本（真实 `keybd_event` + 截图）
- `live_win_tab.jpg` / `live_win_d.jpg`：实机验证截图（任务视图 / 显示桌面）
- `live_hud.png`：实机 HUD 截图（6 行静态列表）
- `hud_check_hold.png` / `hud_check_hold_fired.png`：离线 HUD 渲染（长按进度条 / 触发态）