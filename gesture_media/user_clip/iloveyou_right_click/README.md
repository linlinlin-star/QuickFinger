# 我爱你手势（ILoveYou）= 鼠标右键单击

## 一句话结论

内置静态手势 **ILoveYou（我爱你手势）** 在 `run_dynamic_control.py --control` 里映射为 **鼠标右键单击**：
手势标签连续 2 帧去抖 → 右键按下 + 抬起；同一保持期内不连点（与剪刀手共用 `CLICK_COOLDOWN_S = 0.35s` 冷却）；
只在动态手势空闲（`stable_pose == "None"` 且 `raw_pose == "None"`）时生效，双指/捏合/五指捏合占用时不会误点。

## 手势映射（改后）

| 手势 | 动作 |
|---|---|
| 拇指 + 食指捏合 | 移动鼠标指针 |
| 食指 + 中指并拢，朝上/下/左/右移动保持 | 连续滚动 |
| 五指捏合（五指聚拢） | 左键按住 / 拖动选取（快捏一下 = 左键单击） |
| 点赞 Thumb_Up / 倒赞 Thumb_Down | Ctrl+滚轮 放大 / 缩小 |
| 剪刀手 Victory | 左键单击 |
| **我爱你 ILoveYou** | **右键单击（本次新增）** |

仍无动作的内置手势：`Closed_Fist`（握拳）、`Pointing_Up`（食指向上指）、`Open_Palm`（张开手掌）。

## 改动（`mediapipe_demo/run_dynamic_control.py`）

1. **绑定表**：`STATIC_CLICK = {"Victory": "left", "ILoveYou": "right"}`（原只有 Victory→left）。
2. **后端新增 `right_click()`**：
   - `WinMouseBackend.right_click()`：`mouse_event(MOUSEEVENTF_RIGHTDOWN)` + `mouse_event(MOUSEEVENTF_RIGHTUP)`
     （新增常量 `MOUSEEVENTF_RIGHTDOWN = 0x0008`、`MOUSEEVENTF_RIGHTUP = 0x0010`），`counts["right_click"] += 1`，
     `--debug-metrics` 打 `CLICKDBG right <目标窗口>`；
   - `DryRunBackend.right_click()`：只计数 `counts["right_click"]`。
3. **`_update_static()`**：点击分支按 `STATIC_CLICK[g]` 分左右键：
   - `right` → `backend.right_click()`、`click_counts["right"] += 1`、toast“我爱你手势 · 右键单击”、动作日志 `right_click`（gesture=ILoveYou）；
   - `left` → 原剪刀手逻辑（`left_click`、toast“剪刀手 · 左键单击”、日志 `left_click`）不变；
   - 新增 `last_clicked_gesture` 记录最近一次点击由哪个手势触发（HUD 高亮/状态卡用）。
4. **HUD**：
   - 静态手势面板新增第 4 行“我爱你 ILoveYou · 右键单击”（ROSE 色）；点击后该行高亮 0.7s；
   - 左下状态卡：点击后显示“右键单击 / ILoveYou · 我爱你手势”；等待态副标题改为
     “None · 捏合 双指 五指捏合 点赞倒赞 剪刀手 我爱你”（字号 14，避免超出卡片宽度）；
   - 面板因多 1 行整体压缩竖向尺寸（960×540 下不再裁切）：
     `py0 96 + header 38 + 3×41 + 22 + 4×18 + 24 + 4×34 + 24 = 535 < 540`；
     滚动图例行高 20→18、字号 11.5→11，静态行高 36→34。
5. 文档串/argparse 描述补上“我爱你手势右键单击”。

## 测试（`test_iloveyou_right_click.py`，DryRunBackend 状态机仿真，7 项全过）

| 用例 | 结果 |
|---|---|
| T1 ILoveYou 按住 12 帧 → 只触发 1 次 `right_click`（日志 gesture=ILoveYou），left_click=0 | PASS |
| T1b `static_gesture=ILoveYou` / `last_clicked_gesture=ILoveYou` | PASS |
| T2 切 None 再切 Victory → left_click 1 次，右键计数不变 | PASS |
| T3 冷却期（0.35s）内 Victory 后立刻切 ILoveYou → 不触发右键（不连点） | PASS |
| T4 动态手势占用（双指并拢关键点稳定 + 内置标签 ILoveYou）→ 不触发右键 | PASS |
| T5 单帧闪现 ILoveYou（去抖需 2 帧）→ 不触发 | PASS |
| T6 只有右键，无 left_down/left_up 残留 | PASS |

## 回归 / 验证

- `run_dynamic_control.py` py_compile 通过；`WinMouseBackend` 含 `right_click`，常量 `0x8 / 0x10` 正确；
- `gesture_media/user_clip/five_pinch/test_five_pinch.py` → 12 项全过（五指捏合拖动不受影响）；
- `eval_gesture_media.py --tag five_pinch` → 图片 9/9；视频 pipeline 35.0% / macro 39.8%（与基线一致）；
- 干跑 `run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save` →
  `counts={'zoom_in': 13, 'left_click': 1}`、`click_counts={'left': 1}`、`drag_counts={}`（该视频没有 ILoveYou，结果与改前一致）；
- 离线渲染 HUD（960×540）：`hud_check_960x540.png` / `hud_check_iloveyou.png` 确认 4 行静态手势完整显示、右键点击高亮/状态卡/toast 正常；
- 实机：`pythonw run_dynamic_control.py --control` 已重启（`control=ON | fallback=ON | zoom_gate=ON | five_pinch=ON`），
  截屏确认 HUD 右下静态列表出现“我爱你 ILoveYou · 右键单击”。

## 说明 / 限制

- 右键单击走的是 Windows `mouse_event`（与左键单击同一接口），实际点击会落在**指针所在窗口**上（HUD 提示“滚轮 / 缩放发给指针所在窗口”同理）；
  若指针停在预览窗上，右键菜单会弹在预览窗里。
- 右键没有“按住拖动”语义，只有单击；连点间隔至少 0.35s，且同一保持期内只打一次。
- 识别依赖 MediaPipe 内置分类器的 ILoveYou 标签（置信度门限与其它静态手势一致），没有额外几何校验；
  如果实机发现 ILoveYou 误识别/不识别，可 `--debug-metrics` 看 `g=ILoveYou sc=...`，再决定是否加几何门控。

## 复现

```powershell
cd D:\Dwork\quickefiger\mediapipe_demo
# 单元测试（右键映射状态机）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\iloveyou_right_click\test_iloveyou_right_click.py
# 回归
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\test_five_pinch.py
.\.venv\Scripts\python.exe eval_gesture_media.py --tag five_pinch
# 实机
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control
```

## 目录内容

- `test_iloveyou_right_click.py` / `test_iloveyou_right_click_result.json`：7 项右键映射仿真用例与结果