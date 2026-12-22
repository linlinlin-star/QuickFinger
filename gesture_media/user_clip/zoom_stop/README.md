# 点赞 / 倒赞缩放“停不下来”修复（gesture_media/user_clip/zoom_stop）

## 一句话结论

点赞（Thumb_Up，放大）/ 倒赞（Thumb_Down，缩小）手势**停下后 Ctrl+滚轮还在继续触发**。
根因是旧逻辑的缩放状态只看内置分类标签；现在改成每帧 **“内置标签 + 关键点几何”双校验**，
进入 2 帧、退出 3 帧（≈0.07~0.1 s），停手后不再继续缩放。

## 原因（旧逻辑 `_update_static`）

旧逻辑里缩放只取决于 `static_gesture`（标签去抖：同标签 2 帧进入、`None` 连续 3 帧才退出）：

1. **残留标签**：手势停下（手放松 / 半握 / 放下）后，内置分类器仍可能继续输出 `Thumb_Up` / `Thumb_Down`
   → `static_gesture` 不变 → 一直按 `0.16 s` 节奏发 Ctrl+滚轮。
2. **闪烁**：标签在 `Thumb_Up` / `None` 之间逐帧交替时，`None` 永远凑不齐连续 3 帧 → 状态也退不出去。

历史实机证据（`tmp/user_video_round/live_session_20261222_2057.json`，308 s 会话）：
zoom_in 44 / zoom_out 70，其中 193.5–202.3 s 一段 zoom_out 连续 56 次（≈8.8 s 没停）。

## 改动（`mediapipe_demo/run_dynamic_control.py`）

新增 `DynamicMouseController._thumb_geometry(lms, gesture)`，用掌长 `dist(腕, 中指根)` 归一化 4 个指标：

| 指标 | 含义 | 点赞/倒赞应有 |
|---|---|---|
| `r4` | dist(腕, 拇指尖) / 掌长 | 大：拇指伸直（≥ `THUMB_R4_MIN = 1.55`） |
| `f4max` | max(dist(腕, 食/中/无名/小指尖)) / 掌长 | 小：四指蜷起（≤ `THUMB_F4MAX = 1.35`） |
| `d48` | dist(拇指尖, 食指尖) / 掌长 | 大：拇指与食指分开（≥ `THUMB_D48_MIN = 0.55`，排除捏合/剪刀手） |
| `t_dy` | (拇指尖.y − 腕.y) / dist(腕, 拇指尖) | 朝上 < 0 / 朝下 > 0（`THUMB_DIR_MIN = 0.15`，且要和标签方向一致） |

`_update_static()` 的缩放部分重写（不再跟 `static_gesture`）：

- 每帧 `zoom_ok = 标签 ∈ {Thumb_Up, Thumb_Down} 且 _thumb_geometry 通过`（动态手势占用时直接算不成立，立即停）；
- 连续 `ZOOM_ENTER_N = 2` 帧 `zoom_ok` 才进入并立刻触发 1 次，之后按住每 `ZOOM_REPEAT_S = 0.16` 触发 1 次；
- 激活期间只要有 1 帧不成立（标签换了 / 闪烁到 None / 几何不像）就累计 `_zoom_miss`，
  连续 `ZOOM_RELEASE_N = 3` 帧不成立立即退出；中途偶发 1 帧抖动不会中断、也不会重新触发“首帧”。

其它配套：

- 新增类常量 `STATIC_ZOOM_GATE = True`（可关）、`THUMB_R4_MIN / THUMB_F4MAX / THUMB_D48_MIN / THUMB_DIR_MIN`、`ZOOM_ENTER_N / ZOOM_RELEASE_N`；
- 新增 `zoom_end` 动作日志（`reason: not_thumb / dynamic`）、`summary().static_zoom_gate`；
- 新增 CLI `--no-zoom-gate`（关闭几何校验，退回旧行为）；启动行追加 `zoom_gate=ON/OFF`；
- `--debug-metrics` 每帧追加 `g=<内置标签> sc=<置信度> zoom=<_zoom_active>`，点赞/倒赞帧再追加 `th_r4 / th_f4max / th_d48 / th_t_dy`（实机调阈值用）；
- 顺带修 `eval_down_poses.py`：素材只取 `down_*.png`（之前目录里后放的 `eval_compare.png` 对比图会被当成第 4 张姿态图算进汇总）。

## 标定（gesture_media 9 段手势视频，隔帧采样 554 个手部帧，见 `probe_thumb_feat.py` / `eval_gate.py`）

| 类别 | 帧数 | r4 | f4max | d48 | t_dy |
|---|---|---|---|---|---|
| Thumb_Up（标签） | 50 | 1.78–2.54 | 1.00–1.09 | 0.71–1.71 | −0.98 ~ −0.89 |
| Thumb_Down（标签） | 77 | 1.72–2.60 | 0.83–1.20 | 0.79–1.75 | +0.64 ~ +0.99 |
| 其余帧（按自身标签校验） | 427 | — | — | — | — |

- 正样本 **127/127 通过**；其余 427 帧按各自标签 **0 通过**（强行按 Thumb_Up 校验只有 1 帧 open_palm 过渡帧能过）；
- 9 张静态图：`thumb_up.jpg`（r4 1.99 / f4max 0.82 / d48 1.33 / t_dy −0.95）与 `thumb_down.jpg`（1.69 / 0.98 / 0.87 / +0.71）通过，**其余 7 张 0 通过**。

## 仿真对比：旧逻辑 vs 新逻辑（真实关键点拼场景，30 fps，见 `sim_zoom_gate.py` / `sim_result.txt`）

| 场景（前 1 s 按住，t=1.0 s 停手，共 4 s） | 旧逻辑 总触发 | 新逻辑 总触发 | 停手后（t≥1.0 s）触发 旧 → 新 |
|---|---|---|---|
| S1 停手，分类器残留 Thumb_Up 标签（关键点已是张开手） | 23 | 5 | **18 → 0**（t=1.07 zoom_end） |
| S2 停手，Thumb_Up / None 逐帧闪烁（张开手） | 23 | 5 | **18 → 0**（t=1.07） |
| S3 停手，手离开画面（info=None） | 6 | 5 | 1 → 0 |
| S4 停手，换成“向上指”手型（标签 None） | 6 | 5 | 1 → 0 |
| S5 点赞 1 s → 直接切倒赞 2 s | 17 (in 6/out 11) | 16 (in 5/out 11) | 切换帧少 1 次 zoom_in |
| S6 按住中偶发 1 帧 None（手型不变） | 18 | 17 | 连续、无 zoom_end（不中断） |
| S7 倒赞→停手，残留 Thumb_Down 标签（张开手） | 23 | 5 | **18 → 0**（t=1.07） |

## 端到端干跑（LIVE_STREAM，默认 fallback=ON，`dryrun_compare.py` / `dryrun_compare.json`）

| 视频 | `--no-zoom-gate`（旧） | 默认（几何校验） |
|---|---|---|
| `assets/gesture_stream_input.mp4` | zoom_in 13，left_click 1 | zoom_in 13，left_click 1，2.37 s `zoom_end(dynamic)` |
| `videos/thumb_up.mp4` | zoom_in 23 | zoom_in 23，4.75 s `zoom_end(not_thumb)`（连续无中断） |
| `videos/thumb_down.mp4` | zoom_out 37 | zoom_out 36，7.52 s `zoom_end(dynamic)` |
| `assets/dynamic_stream_input.mp4` | scroll up/down/left/right = 5/5/5/5 | 5/5/5/5（一致） |

## 回归（实跑，全部与修前一致）

- `eval_two_fingers_more.py --media ..\gesture_media\user_clip --no-images --tag user_clip_tuned` → up10 / down13 / left10 / right4
- `eval_two_fingers_more.py --tag user_tuned` → 01:0/0/34/0，02:14/31/0/0，03:8/44/0/0，04:9/3/0/3，05:13/4/1/1，06:3/6/0/2
- `eval_two_fingers_direction.py --tag user_tuned` → TOTAL 38/40（up 9/10 down 9/10 left 10/10 right 10/10）
- `eval_gesture_media.py --tag user_tuned` → 图片 9/9（100%）；视频 pipeline 35.0% / macro 39.8%
- `eval_down_poses.py` → base 检出 44.8% / raw two 39.1% / 下滑 23；fallback 70.7% / 65.0% / 37
- `test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show` → scroll 15/15/15/15、swipe 5/5/5/5、moves 67 / 401.1 px

## 实机状态

- 已用 `pythonw run_dynamic_control.py --control` 重启（启动行 `control=ON | fallback=ON | zoom_gate=ON`），HUD 显示“鼠标已接管”。
- 若实机觉得点赞/倒赞变难触发（说明你的拇指/四指姿态与标定样本差别大），可先 `--no-zoom-gate` 回旧行为，
  再加 `--debug-metrics` 把 `th_r4 / th_f4max / th_d48 / th_t_dy` 发我重新标阈值。

## 复现命令（在 `D:\Dwork\quickefiger\mediapipe_demo` 下，PowerShell）

```powershell
# 关键点特征采集 + 阈值评估（需要 gesture_media 9 段视频）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\zoom_stop\probe_thumb_feat.py
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\zoom_stop\eval_gate.py

# 旧逻辑 vs 新逻辑 仿真对比
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\zoom_stop\sim_zoom_gate.py

# 端到端干跑对比（gate 开/关各跑 4 段视频，会覆盖 outputs/dynamic_control_stats.json）
.\.venv\Scripts\python.exe ..\gesture_media\user_clip\zoom_stop\dryrun_compare.py

# 实机（真接管）
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control
# 实机调试（看标签/置信度/拇指几何）
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control --debug-metrics
```

## 目录内容

- `sim_zoom_gate.py` / `sim_result.txt`：7 个场景旧 vs 新仿真对比
- `dryrun_compare.py` / `dryrun_compare.json`：4 段视频端到端干跑对比
- `probe_thumb_feat.py` / `thumb_feat.json`：9 段手势视频 554 个手部帧的拇指几何特征
- `eval_gate.py`：门限扫描（正样本通过率 / 误放数）

## 限制

- 几何阈值来自 gesture_media 的 9 段公开手势视频（127 个点赞/倒赞帧）+ 2 张静态图，没有用户本人点赞/倒赞的关键点样本；
  与标定姿态差异很大的手势可能校验不过 → 用 `--no-zoom-gate` 或 `--debug-metrics` 回传指标再调。
- 退出有 3 帧（≈0.07~0.1 s）滞回：手型变成非点赞/倒赞后不再触发新缩放（旧逻辑同一场景停手后 3 s 内仍触发 18 次）；
  过渡期间若手型仍像点赞（拇指伸直 + 四指蜷起）则仍算保持。
- 本次仍属于阈值/状态机调参，不是对 MediaPipe 预训练分类模型做重训。