# 捏合松开后仍判“控制鼠标”修复（gesture_media/user_clip/pinch_release）

## 一句话结论

拇指 + 食指分开后仍被当成 `pinch`（预览面板/悬浮窗高亮“捏住移动鼠标 · 松开停止”、鼠标还跟手）由三层原因叠加造成，分两轮修复：

1. **松开阈值用了各向异性坐标**：`d48` 是归一化坐标（x 除以画面宽、y 除以画面高）——16:9 摄像头里拇指-食指**横向**分开被压缩成真实比例的 9/16；
2. **松开去抖按“精确标签连续 2 帧”**：松开时关键点在 `None` / `two_finger` 之间逐帧跳变，`None` 要 2 帧、`two_finger` 要 3 帧才切 `stable_pose`，交替抖动永远凑不齐 → `stable_pose` 卡 `pinch`；
3. **（第一轮实机测试暴露）旧进入门限 `d48 < 0.45` 仍能命中用户松手后的悬停位**：用户把食指伸直、拇指张开后停住的姿态 `d48 ≈ 0.41`（仍 < 0.45）但各向同性 `d48_iso ≈ 0.52~0.58`，恰好压在旧保持阈值 `PINCH_RATIO_OFF = 0.55` 两侧——松开退出后只要下一帧 `iso` 掉到 0.55 以下就又被 `d48 < 0.45` 锁回捏合。

最终规则（`run_dynamic_control.py`）：

- **进入**：`d48 < PINCH_RATIO_ON (0.45)` **且** `d48_iso < PINCH_RATIO_ON_ISO (0.45)`（两者同时满足；加 iso 门限后松开悬停位不再锁回，也避免手横放时 iso 偏小把双指姿态放进来）；
- **保持**：`d48_iso < PINCH_RATIO_OFF (0.50)`（位于“真捏合 ≤0.41”与“松开悬停 ≥0.52”之间的空带，0.45→0.50 留 0.05 滞回）；
- **退出**：`stable==pinch` 且 `raw!=pinch` 且 `d48_iso >= 0.50` 连续 2 帧立即退出（`None` / `two_finger` 怎样交替都累计；`d48_iso` 仍小的抖动不计入，不打断真捏合）。

## 实机日志证据

### 第 1 轮（旧逻辑，2026-12-24 14:38 会话，18183 帧 DBG，无 iso 字段）

| 现象 | 数字 |
|---|---|
| `raw=pinch` 帧 | 3257 帧；其中 `d48 ≥ 0.45` 92 帧（2.8%），`0.40 ≤ d48 < 0.45` 94 帧 |
| 连续 ≥3 帧 `raw=pinch` 但 `d48 ≥ 0.40` | 14 段，最长 10 帧 |
| `stable=pinch` 连续段 | 86 段；17 段 `raw` 在 pinch / 非 pinch 间抖动 ≥4 次（共 115 次切换） |
| 最严重一段（t=137402~137590） | `d48` 0.66→0.84 明显分开，`raw` 交替 `None / two_finger`，`stable` 仍保持 `pinch` 共 7 帧 |

### 第 2 轮（第一版修复 `a8196fb` 实机测试，`outputs/_live_dynamic_round1.log`）

接管开启期间 5889 帧 DBG（t=0.8~245.7 s，之后用户取消接管），`raw=pinch` 2518 帧，`stable=pinch` 60 段 / 2521 帧。

| 手型 | `d48_iso` 分布 |
|---|---|
| 真捏合（`d48 < 0.25`，n=1785） | p50 0.114 · p90 0.224 · p99 0.346 · **max 0.387** |
| 松手过渡（0.25 ≤ `d48` < 0.38，n=657） | p50 0.404 · p90 0.474 · max 0.538 |
| **松手悬停位**（`d48` 0.38~0.46 且 r8>1.65、r12<0.9，n=299，食指伸直+拇指张开停住） | p50 0.537 · p90 0.566 · **max 0.606**（`d48` 仍 ≈0.41 < 0.45） |
| `raw=pinch` 中 `d48_iso ≥ 0.55` | 37 / 2518 帧（1.5%）；`≥ 0.50` 为 333 帧（13.2%） |

即：旧阈值 0.55 正好落在用户“已分开”的悬停位分布中间（p50 0.537），`raw` 在 pinch/None 之间来回跳；真捏合 max 0.387 与悬停 p50 0.537 之间有明显空带，0.50 的保持阈值两侧各留 ~0.11 / ~0.02 以上余量。

## 改了什么（`mediapipe_demo/run_dynamic_control.py`）

1. `detect_pose`：新增 `metrics["d48_iso"]`（与五指捏合 `_id` 同一套各向同性坐标）：
   `palm_iso = hypot((x0-x9)*asp, y0-y9)`，`d48_iso = hypot((x4-x8)*asp, y4-y8) / palm_iso`。
   - 进入（`stable_pose != "pinch"`）：`d48 < 0.45` 且 `d48_iso < PINCH_RATIO_ON_ISO (0.45)`；
   - 保持期（`stable_pose == "pinch"`）：`d48_iso < PINCH_RATIO_OFF (0.50)`。
2. `update()`：`self._pinch_out_count`，`stable_pose == "pinch"` 且 `raw_pose != "pinch"` 且 `d48_iso >= PINCH_RATIO_OFF` 连续 2 帧 → 立即退出 pinch（`stable_pose` 落 `None`，若当前 `raw` 已攒够进入帧数则直接落 `raw`）。
   - `d48_iso < 0.50` 的 `raw` 抖动（如真捏合时 `two_strong` 误触 `raw=two_finger`）**不计入**，保留原标签去抖，不打断真捏合；
   - 单帧非捏合（`_pinch_out_count == 1`）不退出，与原 2 帧去抖一致；
   - `__init__` / 取消接管 / 恢复接管 3 处同步清零 `_pinch_out_count`。
3. 调试/评测输出：`--debug-metrics` 每帧追加 `d48_iso`；`eval_gesture_media.py` 明细 CSV 增加 `d48_iso` 列；`test_field.py` 诊断面板保持期改显 `d48_iso / 0.50`，未命中原因加 `iso` 一项。
4. `PINCH_REACH_*`、`two_strong`、`gathered` 等其它阈值未改动。

## 验证

### 1) 仿真测试 `test_pinch_release.py`（15 项全部通过）

用 `gesture_media` fixture 关键点（`pinch` 取 `pinch.mp4` 第 10 帧真实关键点 `pinch_fixture.json`，`open_palm` / `two_fingers` 取 `user_clip/fixtures/landmarks.json`），30 fps 喂 `DynamicMouseController.update()`：

| 用例 | 断言 | 结果 |
|---|---|---|
| T1 / T1b | 捏合稳定进入 pinch 且指针跟手移动 | PASS（10 帧移动 293.8 px） |
| **T2** | 松开时 `open_palm→two_fingers` 交替：第 1 帧 stable 仍 pinch，**第 2 帧即退出为 None** | PASS |
| T2b / T2c | 继续交替抖动不再回到 pinch；`pinch_end` 只记 1 次 | PASS |
| T3 | 松开第 1 帧起指针不再移动（位移 0.000 px） | PASS |
| T4 | 捏合中单帧非捏合不误退 | PASS |
| T5 | 松开后稳定双指 3 帧仍能进入 `two_finger` | PASS |
| **T6b** | 真捏合中 `raw=two_finger` 2 帧但 `d48_iso=0.30`（指尖仍靠拢）→ 不退出 | PASS |
| T6 / T6c | `d48_iso` 与手算一致；张开手掌 `d48_iso=1.077` vs `d48=0.796` | PASS |
| **T8a/T8b** | 合成实机“松开悬停位”（`d48=0.399 < 0.45` 但 `d48_iso=0.540 > 0.50`）：2 帧退出 pinch，之后再喂 10 帧不会重新锁回（`raw` 一直 None，`pinch_end` 只 1 次） | PASS |
| **T9a/T9b** | 滞回带（`d48_iso=0.470`，0.45~0.50 之间）：保持期 5 帧不误退；退出后再喂滞回带 6 帧不重新进入 | PASS |

### 2) gesture_media 全量素材回归（`eval_gesture_media.py --tag pinch_release_fix2`）

对比上一版 `pinch_release_fix`：9 张图 + 9 段视频 1685 帧**逐帧 0 差异**（`pinch` 视频 94.1% 不变、`pointing_up` 误判 pinch 不变、`thumb_up/thumb_down` 不变）。

### 3) 第 2 轮实机日志回放（5889 帧，接管开启段）

| 方案 | `stable=pinch` 段数 | 总帧数 | 短段（≤5 帧） |
|---|---|---|---|
| 第一版（保持 iso<0.55，进入只 `d48<0.45`） | 59 | 2524 | 18 |
| **本次（进入 `d48<0.45` 且 iso<0.45；保持 iso<0.50；硬退 2 帧）** | **44** | **2145** | **10** |

净减少 379 帧（≈12.6 s）残留捏合，**新增 pinch 段 0 个**；原 `pinch` 段仅 1 段（t=47025~52119，154 帧）在松手中途 `iso` 抬到 0.47~0.58 悬停时按预期拆开（45 + 91 帧）；最长的 255 帧卡死段被截到 226 帧（在 `iso` 越过 0.50 的 2 帧内退出）。

### 4) 其它回归

- `user_clip/five_pinch/test_five_pinch.py`：12 项全过；`mediapipe_demo/test_field.py --source assets/dynamic_stream_input.mp4 --fast --no-show` 冒烟通过。
- `user_clip/victory_sensitivity/test_victory_sensitivity.py`：与 HEAD 基线同为 T3/T8 两项既有失败（与本次无关）。

## 文件

- `test_pinch_release.py` — 仿真测试（15 项）
- `pinch_fixture.json` — `pinch.mp4` 第 10 帧 21 个关键点（480×268，供无素材环境复现）
- `test_pinch_release_result.json` — 最近一次测试结果
- `mediapipe_demo/outputs/gesture_media_eval_pinch_release_fix2.json` / `gesture_media_frames_pinch_release_fix2.csv` — 回归评测输出（`outputs` 不入库）
- `mediapipe_demo/outputs/_live_dynamic_round1.log` — 第一版修复的实机测试日志备份（`outputs` 不入库）