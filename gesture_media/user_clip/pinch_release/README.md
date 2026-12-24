# 捏合松开后仍判“控制鼠标”修复（gesture_media/user_clip/pinch_release）

## 一句话结论

拇指 + 食指分开后仍被当成 `pinch`（预览面板/悬浮窗高亮“捏住移动鼠标 · 松开停止”、鼠标还跟手）由两个原因叠加造成：

1. **松开阈值用了各向异性坐标**：保持期只看 `d48 < PINCH_RATIO_OFF (0.55)`，而 `d48` 是归一化坐标（x 除以画面宽、y 除以画面高）——16:9 摄像头里拇指-食指**横向**分开会被压缩成真实比例的 9/16，视觉上已明显分开时 `d48` 仍 < 0.55；
2. **松开去抖按“精确标签连续 2 帧”**：松开时关键点在 `None` / `two_finger` 之间逐帧跳变，`None` 要连续 2 帧、`two_finger` 要连续 3 帧才切 `stable_pose`，交替抖动时永远凑不齐 → `stable_pose` 卡在 `pinch`。

修复：保持期改用**各向同性** `d48_iso`（x 先乘宽高比）；退出捏合按“指尖是否已分开”做二值去抖——连续 2 帧 `raw != pinch` 且 `d48_iso >= PINCH_RATIO_OFF` 立即退出。进入仍用原 `d48`（原标定不变，不新蹭出 pinch 误判）。

## 实机日志证据（`mediapipe_demo/outputs/_live_dynamic.log`，2026-12-24 14:38 会话，18183 帧 DBG）

| 现象 | 数字 |
|---|---|
| `raw=pinch` 帧 | 3257 帧；其中 `d48 ≥ 0.45` 92 帧（2.8%），`0.40 ≤ d48 < 0.45` 94 帧 |
| 连续 ≥3 帧 `raw=pinch` 但 `d48 ≥ 0.40`（手指已分开仍在 pinch） | 14 段，最长 10 帧 |
| `stable=pinch` 连续段 | 86 段；其中 17 段 `raw` 在 pinch / 非 pinch 间抖动 ≥4 次（共 115 次切换） |
| 最严重一段（t=137402~137590） | `d48` 0.66→0.84 明显分开，`raw` 交替 `None / two_finger`，`stable` 仍保持 `pinch` 共 7 帧（≈0.23 s） |

旧逻辑下 `raw=None` 第 1 帧鼠标即停（`update` 只在 `stable=="pinch" and raw=="pinch"` 时移动），但 `stable_pose` 卡住 → 预览面板“拇指 + 食指捏合”行一直高亮、`pinch_end` 不触发，用户看到的就是“已经分开了还识别控制鼠标”。

## 改了什么（`mediapipe_demo/run_dynamic_control.py`）

1. `detect_pose`：新增 `metrics["d48_iso"]`（与五指捏合 `_id` 同一套各向同性坐标）：
   `palm_iso = hypot((x0-x9)*asp, y0-y9)`，`d48_iso = hypot((x4-x8)*asp, y4-y8) / palm_iso`。
   - 保持期（`stable_pose == "pinch"`）：`d48_iso < PINCH_RATIO_OFF`（0.55 不变）；
   - 进入（`stable_pose != "pinch"`）：仍用原 `d48 < PINCH_RATIO_ON`（0.45 不变）→ 避免其它姿态（如倒赞过渡帧）因 iso 变小新蹭出 pinch 误判。
2. `update()`：新增 `self._pinch_out_count`，`stable_pose == "pinch"` 且 `raw_pose != "pinch"` 且 `d48_iso >= PINCH_RATIO_OFF`（指尖确已分开）连续 2 帧 → 立即退出 pinch（`stable_pose` 落 `None`，若当前 `raw` 已攒够进入帧数则直接落 `raw`）。
   - `d48_iso < PINCH_RATIO_OFF` 的 `raw` 抖动（如真捏合时 `two_strong` 误触 `raw=two_finger`）**不计入**，保留原标签去抖，不打断真捏合；
   - 单帧非捏合（`_pinch_out_count == 1`）不退出，与原 2 帧去抖一致。
   - `__init__` / 取消接管 / 恢复接管 3 处同步清零 `_pinch_out_count`。
3. 调试/评测输出：`--debug-metrics` 每帧追加 `d48_iso`；`eval_gesture_media.py` 明细 CSV 增加 `d48_iso` 列。

阈值、`PINCH_REACH_*`、`two_strong`、`gathered` 等均未改动。

## 验证

### 1) 仿真测试 `test_pinch_release.py`（11 项全部通过）

用 `gesture_media` fixture 关键点（`pinch` 取 `pinch.mp4` 第 10 帧真实关键点 `pinch_fixture.json`，`open_palm` / `two_fingers` 取 `user_clip/fixtures/landmarks.json`），30 fps 喂 `DynamicMouseController.update()`：

| 用例 | 断言 | 结果 |
|---|---|---|
| T1 / T1b | 捏合稳定进入 pinch 且指针跟手移动 | PASS（10 帧移动 293.8 px） |
| **T2** | 松开时 `open_palm→two_fingers` 交替：第 1 帧 stable 仍 pinch，**第 2 帧即退出为 None**（旧逻辑会卡 pinch） | PASS |
| T2b / T2c | 继续交替抖动不再回到 pinch；`pinch_end` 只记 1 次 | PASS |
| T3 | 松开第 1 帧起指针不再移动（位移 0.000 px） | PASS |
| T4 | 捏合中单帧非捏合不误退 | PASS |
| T5 | 松开后稳定双指 3 帧仍能进入 `two_finger` | PASS |
| **T6b** | 真捏合中 `raw=two_finger` 2 帧但 `d48_iso=0.30`（指尖仍靠拢）→ 不退出 | PASS |
| T6 / T6c | `d48_iso` 与手算一致；张开手掌 `d48_iso=1.077` vs `d48=0.796`（横向分量 +35%） | PASS |

### 2) gesture_media 全量素材回归（`eval_gesture_media.py --tag pinch_release_fix`）

修正后 vs HEAD 基线（临时 `git checkout` 原文件跑 `head_baseline_tmp` 再还原）：9 张图 + 9 段视频 1676 帧，

**逐项（image/video × 9 项）的 `pipeline_acc` / `raw_pose_dist` / `stable_pose_dist` / `longest_correct_run` 全部 0 差异**
（`pinch` 视频 94.1% 不变、`pointing_up` 误判 pinch 21.6% 不变）。

### 3) 实机日志回放（用 `d48` 保守代理 `d48_iso`，不计 iso 放大收益）

86 个 `stable=pinch` 段中 **20 段可提前退出**（提前 1~6 帧，共省 58 帧残留）；按 `d48_iso` 放大后横向分开的段还会更多。

### 4) 其它回归

- `user_clip/five_pinch/test_five_pinch.py`：12 项全过；`user_clip/victory_sensitivity/test_victory_sensitivity.py`：与 HEAD 基线同为 T3/T8 两项既有失败（与本次无关）。

## 文件

- `test_pinch_release.py` — 仿真测试（`--debug` 无依赖，只需 `mediapipe_demo/.venv`）
- `pinch_fixture.json` — `pinch.mp4` 第 10 帧 21 个关键点（480×268，供无素材环境复现）
- `test_pinch_release_result.json` — 最近一次测试结果
- `mediapipe_demo/outputs/gesture_media_eval_pinch_release_fix.json` / `gesture_media_frames_pinch_release_fix.csv` — 回归评测输出（`outputs` 不入库）