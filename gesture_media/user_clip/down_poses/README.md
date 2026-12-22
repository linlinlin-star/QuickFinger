# 双指朝下专项（down_poses）

针对用户反馈「这几个向下的动作再拟合一下」：3 张自拍截图（食指+中指并拢、指尖朝下）用于定位并修复「双指朝下」识别不稳的问题。

## 素材

| 文件 | 姿态 | 分辨率 | 说明 |
|---|---|---|---|
| `down_01_back_closed.png` | 手背朝镜头 · 双指并拢朝下 | 259×263 | 拇指被食指挡住，d48=0.38 落进捏合门限（0.45）内 |
| `down_02_back_slight_gap.png` | 手背朝镜头 · 双指朝下略分 | 206×206 | 指尖略有分叉，sep_ratio=0.25 仍远低于 1.75 |
| `down_03_palm_side.png` | 掌心侧 · 双指并拢朝下 | 243×240 | ring_ratio=0.16、sep_ratio=1.44，掌心侧角度更大 |

`eval_compare.png`：调参前后「合成向下滑动片段」的检出帧数与下滑触发对比图（数据来自 `mediapipe_demo/outputs/down_poses_eval.json`）。

## 一、排查结论（为什么“向下”不行）

1. **静态单帧本身没问题**：3 张原图（以及 rot180 / flipH）主通路都判 `raw=two_finger`，几何指标远超门限（见下表）。
2. **问题一：朝下姿态漏检严重（主因）**。把手背朝镜头的截图放到 960×540 真实背景（用户自拍视频第 35 帧）上，按手部尺寸 140~520px 扫描，主通路（conf 0.5/0.5）检出率只有 **22%**（down_01 3/9、down_02 0/9、down_03 3/9）；而掌心/朝上/朝右的对照图几乎全检出。漏检帧让双指状态反复断掉、滑动原点被清 → “向下滑不动”。
3. **问题二：朝下时 d48 落进捏合区间，容易抖成捏合**。手背朝镜头+指尖朝下时拇指被食指遮挡，`d48=0.38 < PINCH_RATIO_ON=0.45`；一旦无名指/小指投影变长（`ring_ratio` 抖到 ≥0.95），`two_strong` 不成立就会掉进 pinch 分支：鼠标指针乱动 + 滑动原点被清。实机日志也印证了抖动：20:57 那次 `--control` 会话（308s / 7254 帧）里 `pinch↔two_finger` 互切 **65 次**（two→pinch 37、pinch→two 28），53 段捏合里 26 段 ≤0.35s。

| 图 | r8 | r12 | r16 | r20 | d48 | sep_ratio | ring_ratio | 静态判定 |
|---|---|---|---|---|---|---|---|---|
| down_01_back_closed | 2.02 | 2.04 | 1.64 | 1.49 | **0.38** | 0.26 | 0.73 | two_finger |
| down_02_back_slight_gap | 3.09 | 3.16 | 1.82 | 1.81 | 0.81 | 0.25 | 0.57 | two_finger |
| down_03_palm_side | 2.02 | 2.10 | 0.34 | 0.40 | 1.34 | 1.44 | 0.16 | two_finger |

## 二、改动（`mediapipe_demo/run_dynamic_control.py`）

1. **捏合门限加固**：新增 `TWO_STRONG_MID = 1.45`。真捏合时中指是弯的（既有 pinch 素材 r12 最高约 1.39），中指伸到 1.45 以上不可能是捏合 → 此时即使 `ring_ratio ≥ 0.95` 也判为“双指证据”，不再进入 pinch 分支（`detect_pose` 中 `two_strong` 增加 `or r12 > TWO_STRONG_MID`）。
2. **主通路漏检回退 `FallbackHandDetector`（默认开启，`--no-detect-fallback` 关闭）**：
   - 触发：主通路（LIVE_STREAM）该帧没检出人手，且最近 1.5s 内看到过手（`FALLBACK_KEEP_S`，避免空画面时拖慢帧率）；
   - 做法：低阈值 IMAGE 识别器（0.15/0.15）+ 旋转帧（0°/180°/270°/90° 轮流优先，每帧最多 2 次推理 `FALLBACK_MAX_TRIES`），关键点映射回原帧坐标；
   - 只接受几何判定为 `two_finger` 的结果（低阈值误检不会移动鼠标/误触发静态手势）；
   - 统计写入 `dynamic_control_stats.json` 的 `detect_fallback`（calls / inferences / hits）。
3. 新增评测脚本 `mediapipe_demo/eval_down_poses.py`（静态 3 图 + 合成向下滑动 9 段，口径见脚本头注释）。

## 三、评测结果（`mediapipe_demo/outputs/down_poses_eval.json`）

静态：3 张 ×（orig / rot180 / flipH）= **9/9 PASS**（全 `two_finger`）。

合成“向下滑动”片段（960×540 真实背景，60 帧/段：静止 8 帧 → 下移 30 帧 → 停 22 帧）：

| 片段 | base 检出 | +回退 检出 | base raw=two | +回退 raw=two | base 下滑 | +回退 下滑 |
|---|---|---|---|---|---|---|
| down_01 · 200px | 32 | 60 | 31 | 59 | 3 | 8 |
| down_01 · 260px | 46 | 58 | 42 | 54 | 6 | 8 |
| down_01 · 320px | 50 | 57 | 47 | 54 | 5 | 3 |
| down_02 · 200px | 1 | 33 | 1 | 33 | 0 | 4 |
| down_02 · 260px | 14 | 21 | 14 | 21 | 1 | 2 |
| down_02 · 320px | 12 | 24 | 12 | 24 | 0 | 2 |
| down_03 · 200px | 8 | 17 | 8 | 17 | 0 | 2 |
| down_03 · 260px | 26 | 52 | 22 | 48 | 2 | 7 |
| down_03 · 320px | 53 | 60 | 34 | 41 | 6 | 1 |
| **合计 / 540 帧** | **242 (44.8%)** | **382 (70.7%)** | **211 (39.1%)** | **351 (65.0%)** | **23** | **37** |

- 检出帧数 242 → 382（+58%），下滑触发 23 → 37（+61%）。
- 唯一回退的片段是 down_03 · 320px（6→1）：手最大时主通路本来就几乎全程检出、滑得最完整；回退切入的帧关键点有轻微跳变，触发了“回拉暂停”，属于合成片段的个例。
- 实时开销：`assets/gesture_stream_input.mp4` 干跑 `zoom_in 14 / left_click 1 / static=Pointing_Up` 与改前一致，`fallback calls=0`（主通路全检出时不触发）；10s 手稀疏片段按真实帧率跑，fallback ON/OFF 都是 10.01s（300 帧@30fps），延迟均值 9.7ms vs 9.1ms。

## 四、回归（全部持平）

| 评测 | 结果 |
|---|---|
| `eval_two_fingers_more.py --media ..\gesture_media\user_clip --no-images --tag user_clip_tuned` | up10 / down13 / left10 / right4（不变） |
| `eval_two_fingers_more.py --tag user_tuned`（10 图 + 6 视频） | 10/10 图；01:0/0/34/0；02:14/31/0/0；03:8/44/0/0；04:9/3/0/3；05:13/4/1/1；06:3/6/0/2（全部不变） |
| `eval_two_fingers_direction.py --tag user_tuned` | 38/40（95.0%），up 9/10 down 9/10 left 10/10 right 10/10（不变） |
| `eval_gesture_media.py --tag user_tuned` | 图片 9/9（100%）；视频 pipeline 35.0% / macro 39.8%（不变） |
| `test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show` | 26 事件；scroll 15/15/15/15；swipe_triggers 5/5/5/5；moves 67 / 401.1px（不变） |
| `run_dynamic_control.py --source assets\gesture_stream_input.mp4 --no-show --fast --no-save` | zoom_in 14 / left_click 1 / static Pointing_Up（不变；fallback calls=0） |
| 离线回放（`TWO_STRONG_MID=1.45` 对 17 段缓存视频） | swipe 事件集合全部与基线一致；more_04 raw pinch 32→29、more_05 247→206（触控板视频的捏合噪声减少） |

## 五、复现

```powershell
cd D:\Dwork\quickefiger\mediapipe_demo
.\.venv\Scripts\python.exe eval_down_poses.py                 # 朝下专项 → outputs\down_poses_eval.json
.\.venv\Scripts\python.exe eval_two_fingers_more.py --media ..\gesture_media\user_clip --no-images --tag user_clip_tuned
.\.venv\Scripts\python.exe eval_two_fingers_more.py --tag user_tuned
.\.venv\Scripts\python.exe eval_two_fingers_direction.py --tag user_tuned
.\.venv\Scripts\python.exe eval_gesture_media.py --tag user_tuned
.\.venv\Scripts\python.exe test_field.py --source assets\dynamic_stream_input.mp4 --fast --no-show
.\.venv\Scripts\python.exe run_dynamic_control.py --source 0 --no-save --control
```

## 六、限制

- MediaPipe 预训练模型 `assets/gesture_recognizer.task` 没有本地重训入口，“拟合”= 状态机/阈值调优 + 检测回退，模型权重未变。
- 回退只在“最近 1.5s 内看到过手”时生效：如果冷启动第一下就是朝下姿态且主通路一次都没检出，仍会漏（主通路在这 3 张图上 22% 的检出率通常能在抬手/入画时抓到一帧）。
- 合成片段是“把截图贴到真实背景帧上平移”，与实机摄像头（曝光/运动模糊/背景变化）仍有差距，结论需要用户实机 `--control` 复核。
- 低阈值+旋转帧偶尔会把朝下姿态判成 pinch（例如 down_03@220px 在 0° 低阈值下），回退路径只接受 `two_finger`，这类帧按“漏检”处理，不会动鼠标。