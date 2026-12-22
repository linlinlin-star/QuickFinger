# 剪刀手（Victory）= 左键单击：识别灵敏度修复（方案 A）

## 一句话结论

剪刀手左键点不出来，主要不是“手势没认出”，而是三层原因叠加：
① 内置分类器做 V 时经常给 `None`（44 分钟日志里 Victory 标签 773 帧，`None` 但 V 几何成立 2017 帧）；
② 旧逻辑只在 `static_gesture` 跳变那一帧尝试点击，被动态手势占用或冷却就永久吞掉；
③ “滚完直接换 V”时已进入 `two_finger` 稳定态，KEEP 门限 `TWO_SEP_KEEP=2.05` 把 1.8~2.0 张角的剪刀手继续判成双指，`allowed=False` 整段挡住。
现在三层都处理了：**V 几何补位**（`None`+V 几何视作 Victory）、**双指占位豁免**（内置标签 Victory + V 几何通过，双指占着也放行单击）、**点击待发锁存**（条件不满足先挂起，恢复后补点，一次按住只点一次，`CLICK_REARM_S=0.30s` 后可再点）。
44 分钟实机日志逐帧回放：左键单击 **55 → 80 次**（旧逻辑实机 44 次），含明确 Victory 标签的保持段覆盖 **45/82 → 60/82**；右键 25 次不变；双指滚动判定一行未改。

## 改动（`mediapipe_demo/run_dynamic_control.py`）

| # | 改动 | 说明 |
|---|---|---|
| 1 | `_victory_geometry(metrics)` + `VICTORY_GATE_ENABLED` | 标签 `None` 且 V 几何成立 → 按 `Victory` 参与去抖/点击。阈值：`r8≥1.35`、`r12≥1.25`、`ring_ratio≤0.55`、`d48≥0.60`、`sep_ratio≥1.40`、`r8/r12∈[0.55,1.80]`。其它静态手势标签不改写（避免把别的手势当 V）。 |
| 2 | `VICTORY_TRUST_LABEL=True` 双指占位豁免 | `static_gesture=="Victory"` 且当前帧 `g=="Victory"` 且 `_victory_geometry` 通过 → 即使 `stable/raw` 还占着 `two_finger`（`allowed=False`）也允许左键单击。只靠 `None`+V 几何**不**豁免（双指滚动保持段也满足 V 几何，会误点）。 |
| 3 | 点击“待发锁存” + `CLICK_REARM_S=0.30` | 点击条件不满足（`allowed=False` 或冷却 `CLICK_COOLDOWN_S=0.35` 中）→ 挂起，等恢复立即点；同一保持期只点一次；连续无 V 证据（标签 Victory 或 V 几何）≥0.30s 后重新武装。静态去抖：Victory 2 帧 / None 3 帧。 |

可回退开关：`VICTORY_GATE_ENABLED=False` 关闭几何补位；`VICTORY_TRUST_LABEL=False` 关闭双指占位豁免。`_update_static` 开头统一算 `vic_geo`，`v_geo = vic_geo and g=="None"`。

### 为什么没有按原方案 A 的第 2 点“下调 TWO_SEP 把窄角度剪刀手让出来”

用 44 分钟实机日志（`live_debug.log`，40369 帧）标定发现**用户真双指滚动的姿态与窄张角剪刀手几何重叠**：
- 真滚动保持段（有 `SCROLLDBG` 滚轮输出，例如 628.5~631.7s、1923.2~1927.4s）实测 `sep_ratio≈1.2~1.6`、`ring_ratio≈0.32~0.35`、`d48≈0.8~0.9` —— 正好落在“窄 V”区间里；
- 若把 `TWO_SEP` 从 1.75 下调到 1.3~1.45 或在 `detect_pose` 里用 V 几何抢双指，会直接打断这些滚动（按帧统计被抢的滚轮帧 16~43 行 / 671）。
- 反过来，**内置分类器给 `Victory` 标签的帧几乎只在做 V 时出现**：671 个滚轮帧里 `g=Victory` 只有 1 帧（且那 1 帧正是做 V 时被误判双指触发的滚轮）。
因此第 2 点改成“**内置标签 Victory + V 几何 → 豁免双指占位**”，`TWO_SEP / TWO_SEP_KEEP / detect_pose` 完全未动，双指滚动零回归。

### 阈值标定（44 分钟实机日志）

| 指标 | 数值 |
|---|---|
| 日志帧 / 滚轮事件帧 | 40369 / 671 |
| `g=Victory` 帧 → V 几何通过 | 773 → 734（95.0%） |
| 其它静态手势标签（6909 帧）→ V 几何通过 | 12 帧（Open_Palm 10 / Thumb_Down 1 / Pointing_Up 1，均为过渡帧；且补位只在 `g=="None"` 生效） |
| `g=None` 且 V 几何通过 | 2017 帧 |
| `Victory & raw=two_finger`（被双指占位挡住） | 169 帧，其中 `stable=two_finger` 150 帧、V 几何通过 112 帧 |
| 滚轮帧中 `g=Victory` | 1 / 671 |

## 离线回放对比（`live_debug.log` 逐帧喂给真实 `controller.update()`，DryRunBackend）

| 配置 | 左键单击 | 右键单击 | 覆盖「Victory≥2帧保持段」 | 滚轮活动帧 ±0.4s 内点击 |
|---|---|---|---|---|
| 旧逻辑实机（`CLICKDBG`，旧进程） | 44 | 19 | — | — |
| 回放 off（关补位、关豁免；保留锁存） | 55 | 25 | 45 / 82 | 0 |
| 回放 仅补位+锁存（`VICTORY_GATE_ENABLED=True`） | 57 | 25 | 43 / 82 | 1 |
| **回放 当前代码（补位+锁存+`VICTORY_TRUST_LABEL`）** | **80** | **25** | **60 / 82** | 9（逐条核对均为滚完/换 V 时连续 Victory 标签+几何通过的真实剪刀手，无滚动中误点） |

回放脚本（会话临时目录）：`tmp\five_pinch\replay_victory_state.py`，结果 `tmp\five_pinch\replay_victory_result.json`。回放时 landmarks 用固定“画面中央静止手”，只统计静态通道点击；`SCROLLDBG` 归到紧邻的下一行 DBG（`update()` 里先滚动、后打 DBG）。

## 单元测试（`test_victory_sensitivity.py`，13 项全过，`fails=[]`）

| 用例 | 结果 |
|---|---|
| T1 标签 None + V 几何 → 左键 1 次，`static_gesture=Victory` | PASS |
| T2 V 几何按住 40 帧 → 只点 1 次 | PASS |
| T3 其它 8 种手势关键点（标签 None）→ 0 误触 | PASS |
| T4 连续两次剪刀手（松手 0.33s）→ 左键 2 次 | PASS |
| T5 双指宽限期内的 Victory 跳变 → 延后补点 1 次 | PASS |
| T6 双指占用 + ILoveYou 标签 → 不触发左右键 | PASS |
| T7 仅 Victory 标签（无关键点）→ 仍左键 1 次 | PASS |
| T8 ILoveYou 仍右键 1 次 | PASS |
| T9 V 几何：victory 样图通过，其余 8 张 0 通过 | PASS |
| T10 关闭 `VICTORY_GATE_ENABLED` → 补位不生效 | PASS |
| T11 双指稳定态 + Victory 标签 + 宽张角 V（sepR=1.87，raw 仍 two_finger、allowed=False）→ 豁免左键 1 次 | PASS |
| T12 同上但 `VICTORY_TRUST_LABEL=False` → 不点（可回退） | PASS |
| T13 双指稳定态 + 仅 `None`+V 几何（无 Victory 标签）→ 不误点 | PASS |

宽张角 V 关键点：用真实 victory 样图把食/中指指尖朝中点收拢 `k=0.60`（`sepR 3.12→1.87`），空闲态 `raw=None`、双指稳定态 `raw=two_finger` —— 与实机 722.0~722.7s 段（16 帧 Victory 0.75、ring 0.22、sepR 1.8~1.9 却点不出）同型。

## 回归 / 验证（与改前基线一致）

- `five_pinch/test_five_pinch.py`：12 项全过；`iloveyou_right_click/test_iloveyou_right_click.py`：7 项全过；`hold_hotkeys/test_hold_hotkeys.py`：18 项全过；
- `eval_gesture_media.py --tag five_pinch`：图片 9/9、视频 pipeline 35.0% / macro 39.8%；
- `eval_two_fingers_more.py --tag user_tuned`：图片 10/10；`eval_two_fingers_direction.py --tag user_tuned`：38/40（95.0%）；
- `eval_down_poses.py`：base 44.8% / 39.1% / 23，fallback 70.7% / 65.0% / 37；
- `test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show`：scroll_ticks 15×4、swipe_triggers 5×4、moves 67 / 401.1px；
- 干跑 `run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save`：`counts={'zoom_in': 13, 'left_click': 1}`、`click_counts={'left': 1}`、`drag/hold/swipe={}`；
- 实机：2026-12-23 00:27:53 重启 `pythonw run_dynamic_control.py --control --debug-metrics`（pid 10684 窗口 / 25492），首行
  `DYNAMIC CONTROL | source=0 | control=ON | screen=2560x1440 | fps=30.0 | fallback=ON | zoom_gate=ON | five_pinch=ON | save=None`，
  截屏 frame 4664 / 30.2 FPS / 等待手势，新逐帧日志 `tmp\five_pinch\live_debug_after.log`。

## 说明 / 限制

- 双指占位豁免只在“内置标签明确是 Victory + V 几何通过”时放行；只靠几何（无标签）不豁免，因为双指滚动保持段同样满足 V 几何。
- `VICTORY_TRUST_LABEL` 放行时会跳过 `allowed`，极端情况（滚完瞬间同时把手指张开成 V 且内置标签已连续 2 帧给 Victory）可能同时带出 1 次滚轮 + 1 次左键；日志里这种帧只有 1 帧（1372.35s），可接受。
- 纯几何补位（`None`+V 几何）仍需动态层空闲后生效；手握在双指稳定态且只有几何时不会点，这正是为了防止滚动中误点。
- 若实机仍觉得不灵敏：用 `--debug-metrics` 日志看 `g=Victory` 与 `r8/r12/sep_ratio/ring_ratio`，或临时 `VICTORY_TRUST_LABEL=False` 对比；需要的话可再做个人化阈值。

## 复现

```powershell
cd D:\Dwork\quickefiger\mediapipe_demo
# 单元测试（13 项）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\victory_sensitivity\test_victory_sensitivity.py
# 回归
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\test_five_pinch.py
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\iloveyou_right_click\test_iloveyou_right_click.py
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\hold_hotkeys\test_hold_hotkeys.py
.\.venv\Scripts\python.exe eval_gesture_media.py --tag five_pinch
# 实机
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control --debug-metrics
```

## 目录内容

- `test_victory_sensitivity.py` / `test_victory_sensitivity_result.json`：13 项剪刀手灵敏度仿真用例与结果
- `README.md`：本文件