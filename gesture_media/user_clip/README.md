# 用户自拍双指视频评测与状态机调参（gesture_media/user_clip）

## 一句话结论

- MediaPipe 的 `assets/gesture_recognizer.task` 是预训练模型，**本地没有重训入口**；本轮仍沿用此前口径：**真实视频评测 → 定位问题 → 调状态机/阈值 → 回归验证**（见 `gesture_media/EVAL_REPORT.md` 第 1 节）。
- 用你 2026-12-22 上传的自拍片段（16.6 s / 249 帧）评测，发现 3 处漏触发里有 2 处（右滑、第二次下滑、上滑）是同一个状态机缺陷：**双指过程中手因运动模糊/短暂出画 1~5 帧，原逻辑立刻清空滑动原点，手回画后落点变成新原点，导致该方向再也够不到触发距离**。
- 改动只有 1 处：`run_dynamic_control.py` 新增 `TWO_ABSENT_KEEP_S = 0.50`（手离开画面 ≤0.5 s 又回到双指状态时，沿用原滑动原点/方向）。
- 用户片段效果：**上 0→10、下 5→13、左 10→10、右 0→4，四向全部可触发**（双指/手部检出率不变：hand 70.7%、raw_two 68.3%、stable_two 69.5%）。
- 回归：10 张双指图 10/10、6 段素材视频、40 组四向合成测试 38/40（逐项一致）、旧 9 图 9 视频、合成流 `test_field` 26 个事件——**正样本视频与合成测试零回退**；变化只在 2 段触控板教学视频的噪声计数上（见“回归验证”）。

![调参前后滑动触发对比](compare_user_clip_events.png)

## 视频信息

| 项 | 值 |
|---|---|
| 文件 | `videos/user_two_fingers_20261222.mp4`（你上传原片的副本；原路径 `E:\Administrator\Pictures\Camera Roll\WIN_20261222_19_10_34_Pro.mp4` 未改动，SHA256 一致） |
| 参数 | 1280×720，14.99 fps，249 帧，16.6 s，8,768,044 字节 |
| 画面 | 室内，手部在画面中上，不露脸；手姿含竖直朝上、朝下、横向指右，背景有黑外套 / 粉色收纳盒 / 窗帘 |

## 你的动作时间线（逐帧目视 + 关键点轨迹重建）

| 时间 | 画面动作 | 调参前（基线） | 调参后 |
|---|---|---|---|
| 0.0–1.7 s | 双指朝上停在画面顶部 | 仅 `two_finger_start`，无滑动 | 同 |
| 1.9–2.7 s | 手快速下落出画，2.8 s 在顶部重现 | 漏检 14 帧后重新入状态 | 同 |
| 3.2–4.1 s | 从顶部快速下滑到底 | `swipe_down` ×5 ✅ | 同（3.27–4.07 s ×5） |
| 4.2–4.5 s | 抬手，手短暂出画后回到顶部静止 | 无事件（正确） | 同（原点作废，无多余触发） |
| 4.5–5.8 s | 顶部双指静止 | 无事件 | 同 |
| 5.9–6.1 s | 手旋转为横向 | 无事件 | 同 |
| 6.1–8.9 s | 横向指右、手在画面右侧（**46 帧 hand=0**） | 手完全检不出 | 同（未变，见“已知限制”） |
| 8.9–9.2 s | 从右向左横扫 | 重新检出，9.07 s 进入双指 | 同 |
| 9.2–11.1 s | 在左侧保持横向 | `swipe_left` ×10 ✅ | 同（9.21–11.01 s ×10） |
| 11.1–11.5 s | 向右上回摆，11.27–11.34 出画 2 帧后从右侧回画 | **漏 `swipe_right`** ❌（回画被当新原点） | **`swipe_right` ×4 ✅（11.47–12.21）** |
| 11.5–12.2 s | 右上方保持 | 无事件 | 右滑保持重复触发 |
| 12.3–12.7 s | 向下挥出画 0.33 s，12.67 s 在底部重现 | **漏 `swipe_down`** ❌ | **`swipe_down` ×8 ✅（12.74–14.14）** |
| 12.7–14.2 s | 底部双指朝下保持 | 无事件 | 下滑保持重复触发 |
| 14.2–14.7 s | 快速上抬，14.48–14.54 出画后 14.61 s 在顶部重现 | **漏 `swipe_up`** ❌（宽限帧不更新滑动，出画又清原点） | **`swipe_up` ×10 ✅（14.68–16.48）** |
| 14.7–16.6 s | 顶部双指朝上保持 | 无事件 | 上滑保持重复触发 |

## 调参前定位到的 3 个问题

1. **横向指右 6.07–8.94 s（46 帧）完全检不出手**：用 IMAGE 模式把置信度从 0.5 降到 0.35 / 0.25 同样检不出（只有 f86、f135 之后能检出）。这是 MediaPipe 手掌检测器对“手背朝镜头、横向指右、粉色盒/窗帘背景”的能力边界，**不是阈值问题，本轮未改**。
2. **手短暂出画 → 滑动原点被重置**（`_on_pose_change` 里 `prev=="two_finger" and new!="two_finger"` 无条件 `_reset_swipe_state()`）：导致 11.47 s 右滑、12.74 s 下滑、14.68 s 上滑三处漏触发。→ **本轮修复**。
3. **双指宽限帧（raw=None 但手仍在画面内）不更新滑动跟踪**（`update()` 里只在 `raw_pose=="two_finger"` 时 `_update_swipe`）：曾尝试一并放开（`TWO_TRACK_IN_GRACE`），但用户片段结果与只修 #2 完全一致，且在“握拳↔伸双指”手指操视频上多出 8 次 `down`，**默认关闭，仅保留开关**。

## 改了什么（`mediapipe_demo/run_dynamic_control.py`）

新增 2 个类常量（`DynamicMouseController`）：

```python
TWO_ABSENT_KEEP_S = 0.50   # 双指过程中手离开画面不超过 0.5 s 又回来，沿用原滑动原点/方向；<=0 关闭
TWO_TRACK_IN_GRACE = False # 宽限帧（手在画面内、分类是 None）是否继续跟踪滑动；实测无收益，默认关
```

状态与调用逻辑（`__init__` / `_on_pose_change` / `update`）：

- `__init__` 增加 `self._two_absent_since = None`、`self._pose_change_has_hand = True`。
- `_on_pose_change(prev, new, clock)`（**签名未改**，`test_field.py` 的 `TestFieldController` 仍以 3 参数重写并 `super()` 调用）：
  - `two_finger → 非 two_finger` 时：若 `new == "None"`、此时手不在画面（`_pose_change_has_hand == False`）且已有滑动原点 → 只记 `_two_absent_since = clock`，**保留**原点/方向/最远点（仍照常写 `two_finger_end` 日志与提示）；其他情况照旧 `_reset_swipe_state()`。
  - `→ two_finger` 时：若在宽限期内回来（`_two_absent_since is not None`）→ 跳过 reset，清标记；否则照旧 reset。
- `update()`：
  - 调 `_on_pose_change` 前先写 `self._pose_change_has_hand = lms is not None`；
  - 宽限超时：`_two_absent_since` 存在且 `clock - _two_absent_since > TWO_ABSENT_KEEP_S` → 才真正 `_reset_swipe_state()`；
  - `stable_pose != "two_finger"` 的兜底 reset 仅在 `_two_absent_since is None` 时执行。
  - `TWO_TRACK_IN_GRACE` 打开时，宽限帧（`raw_pose=="None"` 且 `_two_grace <= TWO_GRACE_FRAMES`、手仍在画面内）也会调 `_update_swipe(lms, clock)`。

## 效果对比（用户片段，同一口径：不镜像、LIVE_STREAM num_hands=1、conf 0.5/0.5、宽≤960）

| 方向 | 调参前 | 调参后 | 说明 |
|---|---|---|---|
| 上 up | 0 | **10** | 14.68–16.48 s 上举并保持（0.18 s/次） |
| 下 down | 5 | **13** | 3.27–4.07 s 原有 5 次 + 12.74–14.14 s 新增 8 次 |
| 左 left | 10 | 10 | 9.21–11.01 s，不变 |
| 右 right | 0 | **4** | 11.47–12.21 s |
| 合计 | 15 | **37** | |

手部检出 70.7%、raw_two 68.3%、stable_two 69.5% 三项前后完全一致（双指判定阈值没动）。
产物：基线 `outputs/two_fingers_more_eval_user_clip.json` / `two_fingers_more_frames_user_clip.csv`；调参后 `outputs/two_fingers_more_eval_user_clip_tuned.json` / `two_fingers_more_frames_user_clip_tuned.csv`。

## 回归验证（全部真实脚本实跑，非推算）

| 测试 | 基线 | 调参后 | 结论 |
|---|---|---|---|
| `two_fingers_more` 10 张双指图 | 10/10 | 10/10（逐项完全一致） | 不变 |
| `two_fingers_more` 6 段视频（8317 帧）帧级指标 | hand 70.2% / raw 53.8% / stable 58.2% | 完全相同 | 不变 |
| `eval_two_fingers_direction.py` 四向合成（40 组） | 38/40（上 9 下 9 左 10 右 10） | 38/40，逐项一致 | 不变 |
| `eval_gesture_media.py` 旧 9 图 9 视频 | 9/9 100%，视频 35.0% / macro 39.8% | 完全一致 | 不变 |
| `test_field.py` 合成流 `assets/dynamic_stream_input.mp4` | 26 事件；scroll 上/下/左/右 15/15/15/15；swipe 5/5/5/5 | 完全相同 | 不变 |

6 段素材视频的滑动触发次数（上/下/左/右）：

| 视频 | 内容 | 调参前 | 调参后 | 评价 |
|---|---|---|---|---|
| 01 man_up_pexels | 真实双指左移 | 0/0/34/0 | 0/0/34/0 | 不变 |
| 02 stand_up | 空中双指起落 | 14/31/0/0 | 14/31/0/0 | 不变 |
| 03 finger_exercise | 握拳↔伸双指（金刚立掌） | 8/44/0/0 | 8/44/0/0 | 不变 |
| 04 trackpad_mac | MacBook 触控板教学（不包含空中双指滑动真值） | 7/14/0/3 | 9/3/0/3 | 4.1–5.7 s / 7.4–8.0 s “平放手”连续误触发 down 12 次被消除，变为 3.4–3.7 s “单指指屏幕”过渡时 2 次 up；误触净减少 |
| 05 trackpad_huawei | 手很小的触控板教学（无真值） | 13/1/0/0 | 13/4/1/1 | 零散噪声变化，±3 次内 |
| 06 trackpad_mac_teach | 触控板教学（无真值） | 3/6/0/2 | 3/6/0/2 | 不变 |
| 合计 | | 45/96/34/5 | 47/88/35/6 | 3 段空中双指正样本零变化 |

（03/04/05/06 是剪过的教学视频，没有逐帧真值，这些计数仅用于鲁棒性/误触压力测试，不宜当准确率。）

### 尝试过但默认关闭：宽限帧继续跟踪（`TWO_TRACK_IN_GRACE=True`）

在逐帧关键点缓存（`tmp/user_video_round/infos_cache.json`）上离线回放的对照结果：

- 用户片段：与只开 `TWO_ABSENT_KEEP_S` 的结果**完全相同**（37 次事件，无提前/增多）；
- `03 finger_exercise`：down 44→52（+9/−1，握拳下落时的宽限帧被当成滑动）；
- `05 trackpad_huawei`：up 13→14，多出 3 次 down；`06 trackpad_mac_teach`：down 6→11、right 2→1、多出 up/left。

→ 对目标片段没有额外收益、在非目标视频上多出误触发，故默认关闭。

## 已知限制（如实记录）

1. **横向指右 6.07–8.94 s（46 帧）仍完全检不出手**：降置信度到 0.25 也无效，属 MediaPipe 手掌检测器能力边界；本轮修复的是“重新检出后原点被重置”的部分，检测本身要等换模型 / 提高输入分辨率 / 加检测增强等手段，本轮未做。
2. **未加 `r16/r12 < 0.70` 的“触控板平放手”约束**：`two_fingers_more/README.md` 里的这条观察仍待你确认，本轮未实施。
3. 动作时间线是“逐帧目视 + 关键点轨迹”重建的，方向标签按你的实际动作语义判定，不是逐帧人工标注真值。

## 复现命令（在 `D:\Dwork\quickefiger\mediapipe_demo` 下，PowerShell）

```powershell
# 调参后的用户片段评测（写 outputs/two_fingers_more_eval_user_clip_tuned.json）
.\.venv\Scripts\python.exe eval_two_fingers_more.py --media ..\gesture_media\user_clip --no-images --tag user_clip_tuned
# 调参后 6 段素材视频 + 10 图回归
.\.venv\Scripts\python.exe eval_two_fingers_more.py --tag user_tuned
# 四向合成测试回归
.\.venv\Scripts\python.exe eval_two_fingers_direction.py --tag user_tuned
# 旧 9 图 9 视频回归
.\.venv\Scripts\python.exe eval_gesture_media.py --tag user_tuned
# 合成动态流（测试场画布 + 状态机）回归
.\.venv\Scripts\python.exe test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show
```

## 产物清单

- `gesture_media/user_clip/videos/user_two_fingers_20261222.mp4`：你的原片副本（后续可直接作为评测素材）
- `gesture_media/user_clip/README.md`：本报告
- `gesture_media/user_clip/compare_user_clip_events.png`：调参前后滑动触发的三车道时间线对比图
- `mediapipe_demo/run_dynamic_control.py`：状态机改动（`TWO_ABSENT_KEEP_S` / `TWO_TRACK_IN_GRACE`）
- `mediapipe_demo/outputs/`：`two_fingers_more_eval_user_clip.json`（基线）、`two_fingers_more_eval_user_clip_tuned.json`（调参后）、`two_fingers_more_eval_user_tuned.json`、`two_fingers_direction_eval_user_tuned.json`、`gesture_media_eval_user_tuned.json` 及对应 `*_frames_*.csv`