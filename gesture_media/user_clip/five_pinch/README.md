# 五指捏合 = 左键按住 / 拖动选取（gesture_media/user_clip/five_pinch）

## 一句话结论

左键“拖动选取”按用户指定改用 **五指捏合（拇指 + 其余四指指尖全部聚拢）**：
捏住 = 左键按下，五指尖质心跟随手移动拖动光标，松开（指尖散开）/ 换手型 / 手出画 → 左键抬起；
捏一下马上松开 = 按下 + 抬起（一次单击）。剪刀手（Victory）保持原来的“左键单击”不变。
内置分类器没有“五指捏合”这一类 → 用关键点几何自研判定（与捏合 / 双指 / 点赞校验同一套方法）。

## 手势映射（本次改动后）

| 手势 | 动作 |
|---|---|
| 拇指 + 食指捏合 | 移动鼠标指针（五指聚拢时不再误入这一路） |
| 食指 + 中指并拢 → 朝上/下/左/右移动保持 | 连续滚动（不变） |
| **五指捏合（五指聚拢）** | **左键按住；移动 = 拖动选取；松开 = 抬起；快捏一下 = 单击** |
| 点赞 / 倒赞按住 | Ctrl+滚轮 放大 / 缩小（不变） |
| 剪刀手 Victory | 左键单击（不变） |
| 我爱你 ILoveYou | 右键单击（后续追加，见 [../iloveyou_right_click/README.md](../iloveyou_right_click/README.md)） |

## 改动（`mediapipe_demo/run_dynamic_control.py`）

### 1) 检测：`detect_pose()` 新增步骤 0（排在捏合之前）

用 **各向同性坐标**（x 乘画面宽高比 w/h，单位 = 画面高度）算距离再除以各向同性掌长 `dist(腕, 中指根)`：

| 指标 | 含义 | 五指聚拢时 | 进入门限 | 保持门限 |
|---|---|---|---|---|
| `t_spread` | 五指尖(4,8,12,16,20)两两最大距离 / 掌长 | 小（样图 0.33） | ≤ 0.45 | ≤ 0.58 |
| `d4max` | 拇指尖到其余四指尖最大距离 / 掌长 | 小（样图 0.21） | ≤ 0.50 | ≤ 0.65 |
| `reach` | 五指尖到腕的平均距离 / 掌长 | 聚拢在掌前（样图 1.19） | ≥ 1.05 | ≥ 0.98 |
| `t2m` | 各指指尖到自身指根平均距离 / 掌长 | 弯折聚拢（样图 0.76） | ≥ 0.60 | ≥ 0.50 |

- 进入 / 保持双门限：`stable_pose == five_pinch` 时用保持门限，否则用进入门限；
- 命中后 `gathered=True`，捏合（pinch）判据加上 `and not gathered` → 五指聚拢时不会进“捏合移动指针”；
- 五指捏合判定在 pinch / two_finger 之前，优先级最高。

> 为什么用各向同性坐标：MediaPipe 的 `x` 按画面宽归一化、`y` 按画面高归一化，16:9 画面下 x 方向被压缩 0.5625 倍；
> 唯一正样本 `images/pinch.jpg` 是 280×360 竖图（宽高比 0.78），直接用归一化坐标算距离会和 16:9 帧不可比
> （信噪比最差的 `t2m` 从 0.76 掉到 0.50，竖图放进 16:9 画布后正样本直接过不了门限）。

### 2) 状态机（`_on_pose_change` / `_update_drag_move` / `_start_drag` / `_stop_drag`）

- 稳定进入 `five_pinch`（2 帧去抖后）→ `_start_drag`：`backend.left_down()`、toast“五指捏合 · 左键按下 · 移动拖动”、
  动作日志 `drag_start` + `five_pinch_start`；
- 拖动中每帧 `stable == five_pinch and raw == five_pinch` → `_update_drag_move`：锚点 = 五指尖质心，
  复用捏合移动的 `_follow_pointer`（同一套 g_x/g_y 增益、平滑、死区；首帧只建锚点不跳光标）；
- 拖动中手仍在画面内、但分类/几何抖动（raw 变成别的）→ 宽限 `FIVE_GRACE_FRAMES = 3` 帧：保持左键按住、不动指针，
  超过宽限才真正退出；手离开画面（`lms=None`）不宽限，立即抬键；
- 退出 → `_stop_drag("released")`：`backend.left_up()`、toast“松开 · 结束拖动”、动作日志 `drag_end`（带 reason/x/y）；
- 捏一下马上松开：进入即 `left_down`、退出即 `left_up` = 一次单击；
- 拖动期间不会进入捏合指针移动 / 双指滚动 / 静态手势（`allowed` 条件不变，动态手势占用时静态手势不响应）。

### 3) 鼠标后端

- `DryRunBackend` / `WinMouseBackend` 新增 `left_down()` / `left_up()`（`left_down_active` 幂等保护，
  counts 记 `left_down` / `left_up`，`--debug-metrics` 输出 `DRAGDBG down/up`）；
- `WinMouseBackend.cleanup()`：退出 / 异常时若左键还按着先 `left_up()`，避免系统残留“按住左键”。

### 4) 其它配套

- 类常量：`FIVE_PINCH_ENABLED = True`、`GATHER_*`（见上表）、`FIVE_GRACE_FRAMES = 3`；
- CLI `--no-five-pinch`（关闭五指捏合，回到旧行为：pinch.jpg 那类手型按捏合处理）；启动行追加 `five_pinch=ON/OFF`；
- `--debug-metrics` 追加 `drag=0/1` 与 `ga_t_spread / ga_t_rad / ga_d4max / ga_reach / ga_t2m`；
- `summary()` 新增 `drag_counts`（start/end）、`five_pinch_enabled`；
- HUD：
  - 动态手势面板新增第 3 行“五指捏合（五指聚拢）· 捏住 = 左键按住 · 移动拖动”（紫色）；为在 960×540 里放下，
    面板行高压缩（后因静态列表追加“我爱你 ILoveYou”，以及再追加“Open_Palm 长按 Win+Tab / Closed_Fist 长按 Win+D”两行，
    现为 6 行静态单行 + 2×2 图例网格：38+3×41+22+2×18+24+6×25+24 = 417，底边 513 < 540，不裁切；详见 `../hold_hotkeys/README.md`）；
  - 画面中五指尖质心画紫色“抓取环”；
  - 左下状态卡：`五指捏合拖动 / 左键按住中 · 移动拖动选取 · 松开结束`（拖动中）或 `五指捏合 / Five-Finger Pinch · 左键按住中`；
  - 静态手势行：Victory 仍为“左键单击”。
- `eval_gesture_media.py` 适配：`TWO_STRONG` 加入 `five_pinch`；静态图期望覆写 `pinch.jpg → five_pinch`（`IMAGE_EXPECTED_OVERRIDE`）；
  CSV 增加 `ga_*` 5 列；阈值快照记录 `FIVE_PINCH_ENABLED / GATHER_* / FIVE_GRACE_FRAMES`。

## 标定（各向同性坐标，`probe_gather_iso.py` / `gather_iso_feat.json` / `analyze_gather_iso.py`）

素材：9 段 gesture_media 视频 + `user_clip/videos/user_two_fingers_20261222.mp4`（隔帧采样）+ 9 张静态图，共 563 个手部帧。
唯一正样本 = `gesture_media/images/pinch.jpg`（画面本来就是五指指尖聚拢成一团）。

- 正样本 pinch.jpg：`t_spread 0.328 / t_rad 0.181 / d4max 0.212 / reach 1.190 / t2m 0.761` → **通过进入门限**；
- 负样本 562 帧：`t_spread` 最小 0.459（`thumb_down` 视频第 194 帧，拇指过渡帧，仅 1 帧）、
  其余最近的是同段 192 帧（0.509）、握拳图（0.740 / d4max 0.570 / reach 0.861 / t2m 0.187）；
- **进入门限在 562 个负样本上 0 误触**；`eval_gesture_media.py --tag five_pinch` 9 段视频 1676 帧 `raw_pose` 里 `five_pinch` 出现 0 次；
- 进入门限关键区分：`t_spread`（0.328 vs 负样本最小 0.459）、`t2m`（0.761 vs 握拳 0.187）、`reach`（1.19 vs 握拳 0.86）；
- 各向同性向量（静态图）：closed_fist 0.74/0.57/0.86/0.19、open_palm 1.80/1.80/1.71/0.85、victory 1.61/1.32/1.24/0.62、
  thumb_up 1.45/1.45/0.75/0.41、two_fingers 1.28/1.25/1.89/1.04、iloveyou 1.94/1.94/1.31/0.62、pointing_up 1.59/1.17/0.99/0.45、
  thumb_down 1.50/1.50/1.03/0.21（t_spread / d4max / reach / t2m）。

## 状态机仿真测试（`test_five_pinch.py`，真实图片关键点 letterbox 到 960×540 拼时序喂 `controller.update()`）

12 项全部 PASS（结果在 `test_five_pinch_result.json`）：

| 用例 | 结果 |
|---|---|
| T1 张开手掌 15 帧 / T2 握拳 15 帧 不触发拖动 | PASS（raw 全 None，left_down=0） |
| T3 五指捏合 10 帧 → 稳定进入 + 左键按下 | PASS（stable=five_pinch，left_down=1） |
| T4 按住并移动手（每帧 +0.012） | PASS（光标右移 428 px，y 不变） |
| T5 拖动中张开手 2 帧再恢复 → 不抬键、不重复按下 | PASS（宽限帧） |
| T5b 松开（张开手 6 帧）→ 抬键；T5c drag_end reason=released | PASS |
| T6 快速捏一下（2 帧）松开 → 按下 + 抬起 = 单击 | PASS（down=1 up=1） |
| T7 拖动中手离开画面 → 立即抬键 | PASS |
| T8 `--no-five-pinch` 不触发拖动 | PASS |
| T9 拖动中换握拳 → 宽限后抬键，握拳不新起拖动 | PASS |
| T10 五指捏合期间不进入 pinch 指针移动 | PASS |

## 回归（实跑，全部与改前一致）

- `eval_gesture_media.py --tag five_pinch` → 图片 **9/9**（pinch.jpg 期望改为 five_pinch 后命中）；视频 pipeline 35.0% / macro 39.8%（与 `user_tuned` 基线一致，视频 0 次 five_pinch）
- `eval_two_fingers_more.py --media ..\gesture_media\user_clip --no-images --tag user_clip_tuned` → up10 / down13 / left10 / right4
- `eval_two_fingers_more.py --tag user_tuned` → 10/10 图；01:0/0/34/0，02:14/31/0/0，03:8/44/0/0，04:8/3/0/3，05:13/4/1/1，06:3/6/0/2
- `eval_two_fingers_direction.py --tag user_tuned` → TOTAL 38/40（up 9/10 down 9/10 left 10/10 right 10/10）
- `eval_down_poses.py` → base 44.8% / 39.1% / 23；fallback 70.7% / 65.0% / 37
- `test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show` → events 与基线一致（scroll 15×4、swipe 5×5×5×5、moves 67 / 401.1 px）；跑完已把 `outputs/test_field_session.json`、`test_field_frames.csv` 还原为基线
- `run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save` → zoom_in 13 / left_click 1，`drag_counts={}`（无误触拖动）

## 实机状态

- 已用 `pythonw run_dynamic_control.py --control` 重启（启动行 `control=ON | fallback=ON | zoom_gate=ON | five_pinch=ON`），HUD 面板第三行与左下状态卡已能看到“五指捏合拖动 / 左键按住中 · 移动拖动选取 · 松开结束”；
- 试的时候若觉得难触发或太容易触发，可 `--debug-metrics` 看 `ga_t_spread / ga_t_rad / ga_d4max / ga_reach / ga_t2m`（五指捏合时才会刷新），或 `--no-five-pinch` 先关掉；
  退出（q / ESC）会写 `outputs/dynamic_control_stats.json`，`controller.drag_counts` 是 start/end 次数，`action_log` 里有 `drag_start / drag_end / five_pinch_start`。

## 复现命令（在 `D:\Dwork\quickefiger\mediapipe_demo` 下，PowerShell）

```powershell
# 1) 特征采集 + 阈值分析（各向同性坐标）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\probe_gather_iso.py
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\analyze_gather_iso.py

# 2) 状态机仿真测试（12 项）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\five_pinch\test_five_pinch.py

# 3) 评测 / 回归
.\.venv\Scripts\python.exe eval_gesture_media.py --tag five_pinch
.\.venv\Scripts\python.exe eval_two_fingers_more.py --tag user_tuned
.\.venv\Scripts\python.exe eval_two_fingers_direction.py --tag user_tuned
.\.venv\Scripts\python.exe eval_down_poses.py
.\.venv\Scripts\python.exe run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save

# 4) 实机（真接管）
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control
# 关掉五指捏合 / 看调试指标
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control --no-five-pinch --debug-metrics
```

## 目录内容

- `probe_gather_iso.py` / `gather_iso_feat.json`：563 个手部帧的四项各向同性几何指标
- `analyze_gather_iso.py`：正/负样本分布、最近负样本、候选门限误触统计
- `test_five_pinch.py` / `test_five_pinch_result.json`：12 项状态机仿真用例与结果

## 限制

- 五指捏合的正样本只有 `images/pinch.jpg` 一张（竖向样图），**没有用户本人五指捏合的真实视频/关键点样本**；
  阈值是按这张样图 + 562 帧负样本定的，若实机手型偏松/偏紧，需要你录一段五指捏合（按住-移动-松开 5~6 次）再标定。
- 从张开手掌过渡到五指捏合的过程中，若中间经过“拇指+食指捏”的形态，可能在宽限后短暂进入 pinch 移动指针；
  反之五指散开时也可能有 1~2 帧 pinch 闪现（当前没有专门抑制）。
- 进入判定需要连续 2 帧（≈0.07~0.1 s）；`five_pinch` 保持期宽限 3 帧，超过才抬左键。
- 本次属于阈值/状态机调参，不是对 MediaPipe 预训练分类模型做重训（模型本身没有“五指捏合”类）。