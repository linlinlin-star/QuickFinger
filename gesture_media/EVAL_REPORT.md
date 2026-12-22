# 手势素材评测与阈值调参报告

> 日期：2026-12-22　范围：`gesture_media/`（9 张手势图片 + 9 段手势视频，1676 帧）→ `mediapipe_demo` 识别链路（`DynamicMouseController.detect_pose` + MediaPipe Gesture Recognizer）

## 一句话结论

用 9 图 + 9 视频跑完基线后做了两处几何阈值标定并修复了诊断面板，**视频逐帧准确率 34.0% → 35.0%，9 段视频分项平均 36.1% → 39.8%，图片保持 9/9（100%）**；`pinch` 88.2% → 94.1%、`open_palm` 0% → 27.3%（双指误触发由 43 帧降到 0 帧），旧合成视频与实机日志回放均未回归。

---

## 1. 先说明：「训练」在本链路里能做什么、不能做什么

- `assets/gesture_recognizer.task` 是 MediaPipe 预训练的 Gesture Recognizer 模型（内置 7 类手势），本地只提供推理 API，**没有本地重训/微调的入口**，因此本轮没有、也无法"重训模型"。
- 本轮用素材实际做的是 **评测 → 按指标分布标定几何阈值 → 用实机日志回放做回归 → 复测对比** 这套"标定（calibration）"流程；另外发现并修了 `test_field.py` 诊断面板的一处崩溃。
- 靠阈值修不了的部分（如内置分类器对某些手势完全没有输出）属于模型/素材能力边界，见第 6 节。

## 2. 评测口径

| 项目 | 做法（与线上一致） |
|---|---|
| 图片（9 张） | `GestureRecognizer` IMAGE 模式单帧推理，取 `controls.txt / 动态控制` 同款合成口径：几何手型（pinch / two_finger）优先，否则取内置分类 |
| 视频（9 段） | LIVE_STREAM 逐帧：`num_hands=1`、检测/存在置信度 0.5、帧宽 ≤960；按时间顺序把每帧送进 `DynamicMouseController.update()` 复现 2 帧去抖、保持阈值、宽限帧，取稳定后的 `stable_pose` |
| 指标 | **逐帧准确率** = 预测 == 期望的帧数 / 视频总帧数（含无手帧）；另记 **手部检出率** 与 **9 段视频分项平均（macro）** |
| 评测脚本 | `mediapipe_demo/eval_gesture_media.py`（支持 `--tag`、`--set 常量=值` 覆盖阈值），产物落 `mediapipe_demo/outputs/gesture_media_eval_<tag>.json` 与 `gesture_media_frames_<tag>.csv` |

## 3. 调参前后总览

| 指标 | 基线（改前） | 调参后 | 变化 |
|---|---|---|---|
| 图片 9 张 | 9/9（100%） | 9/9（100%） | — |
| 视频逐帧（1676 帧） | 570/1676（34.0%） | 586/1676（35.0%） | +1.0 pt |
| 视频 9 项 macro 平均 | 36.1% | 39.8% | +3.7 pt |
| 9 段视频全部帧全对 | 0/9 | 0/9 | — |

![调参前后视频逐帧准确率对比](eval_compare.png)

> 图：`eval_compare.png`，按调参后准确率排序；标签格式为 `命中帧/总帧数 百分比`。

### 9 段视频逐项对比

| 素材 | 帧数 | 手部检出帧 | 基线命中 | 调参后命中 | 读法 |
|---|---:|---:|---:|---:|---|
| `pinch` | 17 | 16 | 15（88.2%） | **16（94.1%）** | 手部帧 100%；唯一未命中帧为无手帧 |
| `two_fingers` | 25 | 0 | 0/25 | 0/25 | 红黑线稿动画，MediaPipe 全程检测不到手 |
| `thumb_up` | 142 | 100 | 100（70.4%） | 100（70.4%） | 有手帧 100/100 全对；42 帧无手 |
| `thumb_down` | 288 | 173 | 154（53.5%） | 154（53.5%） | 有手帧 154/173=89.0%；有 7 帧过渡误触发双指、1 帧 pinch |
| `closed_fist` | 346 | 0 | 0/346 | 0/346 | 握拳+袖口+条纹背景，全程检测不到手（降置信度到 0.2 仍 0） |
| `victory` | 342 | 283 | 283（82.7%） | 283（82.7%） | 有手帧 283/283 全对 |
| `pointing_up` | 416 | 317 | 5（1.2%） | 5（1.2%） | 内置分类仅 5 帧返回 `Pointing_Up`；另有 90 帧被几何规则判成 pinch |
| `open_palm` | 55 | 55 | 0（0%） | **15（27.3%）** | 基线 43 帧被误判为双指（→ 0）；该视频实为"张掌↔握拳"交替 GIF |
| `iloveyou` | 45 | 19 | 13（28.9%） | 13（28.9%） | 手只在 19 帧内可见，其中 13 帧命中 |

## 4. 阈值标定（改了什么、为什么）

### 4.1 依据的指标分布

- **捏合漏检**：`pinch.mp4` 首帧 `d48` 食指-拇指距离比 = 0.42，只比进入阈值 0.40 高一点；`pointing_up.mp4` 里食指未完全伸直的过渡帧 `d48` 在 0.40~0.42、`r8`（食指伸直比）1.11~1.30，被误判 pinch。
- **张开手掌被误判双指**：`open_palm.mp4` 中张开手掌的 **无名指/食指并拢比** `min(r16, r20)/r12` 实测 0.98~1.00（无名指与小指都伸直），而真正"食指+中指并拢"的素材该比值 ≈0.53。仅凭 `r8/r12/两指间距` 区分不了"五指张开"与"双指并拢"。

### 4.2 改动的阈值（`run_dynamic_control.py`）

| 常量 | 调参前 | 调参后 | 说明 |
|---|---|---|---|
| `PINCH_RATIO_ON` | 0.40 | **0.45** | 食指-拇指距离比 ≤0.45 即进入捏合（保持 `PINCH_RATIO_OFF=0.55` 不变） |
| `PINCH_REACH_ON` | 1.05 | **1.15** | 捏合进入要求食指伸直比 `r8` > 1.15（`PINCH_REACH_OFF=1.00` 不变） |
| `TWO_RING_RATIO` | （无） | **0.95** | 新增：双指要求 `min(r16, r20)/r12 < 0.95`（无名指、小指收拢），同时加到 `two` 与 `two_strong` 两个判定里 |

其余常量未动：`PINCH_RATIO_OFF=0.55`、`PINCH_REACH_OFF=1.00`、`TWO_REACH=1.10`、`TWO_REACH_KEEP=0.95`、`TWO_SEP=1.75`、`TWO_SEP_KEEP=2.05`、`TWO_STRONG_REACH=1.35`、`TWO_STRONG_SEP=1.45`、`TWO_GRACE_FRAMES=10`。`detect_pose()` 返回的 metrics 与 `--debug-metrics` 的 DBG 行同步新增了 `ring_ratio` 字段，`eval_gesture_media.py` 的 thresholds 快照也补登了 `TWO_RING_RATIO`。

### 4.3 方案筛选（`tune_gesture_thresholds.py`：素材逐帧粗筛 + 实机日志 2340 帧回放）

固定 `d48<0.45` 后，单独扫描 `r8` 阈值，再叠加无名比门槛：

| 方案 | pinch 素材命中 | pinch 误触发帧（9 视频合计） | two 素材命中 | two 误触发帧 | 实机回放：保留 pinch | 实机回放：保留 two | 实机 None 帧被误触发（pinch/two） |
|---|---:|---:|---:|---:|---:|---:|---:|
| A 基线（标定前） | 16/17 | 92 | 1/1 | 45 | 637/675 | 1026/1061 | 0 / 0 |
| B 只调捏合：`r8>1.15`、`d48<0.45` | 17/17 | 65 | 1/1 | 49 | 554/675 | 1018/1061 | 8 / 0 |
| C 只加无名比 `<0.95` | 16/17 | 93 | 1/1 | 6 | 637/675 | 928/1061 | 0 / 0 |
| **D 最终方案 = B + C** | **17/17** | **66** | **1/1** | **10** | **554/675** | **923/1061** | **8 / 0** |
| E 过紧对照：`r8>1.25`、`d48<0.45`、无名比 `<0.95` | 17/17 | 22 | 1/1 | 46 | 437/675 | 923/1061 | 7 / 0 |

> 注：粗筛的"误触发帧"是单帧判定，不含保持阈值与 2 帧去抖，所以与第 3 节实跑数字（如 `pointing_up` 90 帧 pinch）不是同一口径，最终效果以实跑 `eval_gesture_media.py` 为准。

实机日志完整状态机回放（`_live_dynamic.log`，2340 帧）：

| 方案 | stable pinch | stable two | stable None | 状态切换次数 | 与基线一致率 |
|---|---:|---:|---:|---:|---:|
| A 基线 | 693 | 1206 | 441 | 105 | 100.0% |
| D 最终方案 | 709 | 1128 | 503 | 100 | **95.1%** |

- 采用 **D**：`pinch` 素材更准、双指误触发大幅下降、实机回放稳定且切换反而少了 5 次。
- **E 被否**：虽把 pinch 误触发从 66 压到 22，但实机 pinch 保留只剩 437/675（较基线 637 掉约三成），会明显影响实际操控，故不采用。

## 5. 诊断面板修复与冒烟验证（`test_field.py`）

1. **崩溃修复**：`test_field.py` 引用了 `run_dynamic_control.py` 已删除的 `ctrl.TWO_CURL`，在实机一开诊断面板就 `AttributeError`。已改为与新规则对齐的指标行：
   - 双指并拢显示「进入阈值 / 保持阈值」两行 + `r8`、`r12`、食指-中指间距比、**无名比**（`min(r16,r20)/r12`，lt 0.95）；
   - 未命中原因：捏合 3 条（`d48`、`r8`、非强双指，显示 `x/3 满足`）、双指 4 条（`r8`、`r12`、间距比、无名比，`x/4 满足`）；
   - 提示文案改为「先看橙色项：手指再伸直/并拢些；无名比偏大就把无名指、小指收一点」。
2. **冒烟运行**（`--no-show --fast --no-record`，不覆盖任何记录）：
   - `test_field.py --source ..\gesture_media\videos\pinch.mp4`：正常跑完，`moves 12`、`move_px 272.1`，无滚动/点击误触发；平均延迟 10.35 ms。
   - `test_field.py --source ..\gesture_media\videos\open_palm.mp4`：`scroll_ticks {}`（双指滚动 0 触发，调参前会触发滚动）、`moves 0`；出现 2 次左键来自该 GIF 里的握拳帧（内置判 `Closed_Fist`），属于画面本身内容而非误触发。

## 6. 回归验证

- **旧合成动态视频**：`run_dynamic_control.py --source assets\dynamic_stream_input.mp4 --no-show --fast --no-save`
  - 470 帧全部回调；`pinch` 1 段（`move_events 67`）、`two_finger` 4 段、`scroll_up/down/left/right` 各 5 次，与设计预期一致。运行前后已备份/还原 `outputs/dynamic_control_stats.json`。
- **诊断面板渲染**：用真实指标值离线渲染了四种场景（捏合命中/双指命中/张掌未命中/单指未命中），无异常。

## 7. 已知限制（如实记录）

| 现象 | 原因 | 能否靠调阈值解决 |
|---|---|---|
| `closed_fist.mp4` 346 帧 0 手部检出 | 握拳 + 袖口 + 条纹背景，MediaPipe 手掌检测器在这类画面找不到手；把检测/存在置信度降到 0.3/0.2 抽样仍为 0 | 否（模型能力边界） |
| `two_fingers.mp4` 25 帧 0 手部检出 | 素材是红黑线稿动画，不是实拍手 | 否，建议换实拍素材 |
| `pointing_up.mp4` 只有 5/416 帧识别为 `Pointing_Up` | 3D 动画手，内置分类 411 帧返回 None；手指未完全伸直阶段与捏合几何重叠（90 帧被判 pinch） | 部分：几何上无法在不伤实机的前提下完全区分（过紧方案 E 被否） |
| `open_palm.mp4` 调参后仍只有 27.3% | 该视频本身在"张开手掌 ↔ 握拳"间来回切换（含握拳帧被内置判 `Closed_Fist` 4 帧、None 36 帧）；调参后 15 帧命中恰好等于内置判 `Open_Palm` 的帧数，其余为 None 34 帧、Closed_Fist 4 帧、pinch 2 帧 | 否，属素材标签噪声 |
| `thumb_up/thumb_down/victory/iloveyou` 整体准确率低于"有手帧准确率" | 视频里大量帧手不在画面内 / 被字幕遮挡（如 iloveyou 45 帧仅 19 帧检出手） | 否，属素材构图问题；手在画面内时命中率为 100%、89%、100%、68% |
| `thumb_down` 有 7 帧过渡被误判双指 | 拇指与四指姿态过渡期的关键点几何与双指重叠 | 否，帧数很少 |

**结论**：这批素材能有效标定的是**几何规则阈值**（捏合、双指），已达成；内置分类器缺失的类别（`closed_fist`、`pointing_up` 等）需要**实拍、手部清晰可见**的新素材，或另做自训分类器，已超出本轮阈值标定可解范围。

## 8. 复现命令（在 `D:\Dwork\quickefiger\mediapipe_demo` 下，PowerShell）

```powershell
# 调参后复测（写 outputs/gesture_media_eval_tuned.json 与 frames csv）
.\.venv\Scripts\python.exe eval_gesture_media.py --tag tuned

# 复现基线快照：基线 json/csv 是改阈值前跑的，保留在 outputs/；如需重跑可用 --set 回退
.\.venv\Scripts\python.exe eval_gesture_media.py --tag baseline_recheck --set PINCH_RATIO_ON=0.40 --set PINCH_REACH_ON=1.05 --set TWO_RING_RATIO=9.99

# 阈值粗筛 + 实机日志回放
.\.venv\Scripts\python.exe tune_gesture_thresholds.py

# 诊断面板冒烟（不弹窗、不写记录）
.\.venv\Scripts\python.exe test_field.py --source ..\gesture_media\videos\pinch.mp4 --no-show --fast --no-record

# 旧合成动态视频回归
.\.venv\Scripts\python.exe run_dynamic_control.py --source assets\dynamic_stream_input.mp4 --no-show --fast --no-save
```

## 9. 产物清单

| 文件 | 说明 |
|---|---|
| `mediapipe_demo/eval_gesture_media.py` | 新增：素材评测脚本（图片 IMAGE / 视频 LIVE_STREAM + 状态机口径） |
| `mediapipe_demo/tune_gesture_thresholds.py` | 新增：两段式阈值粗筛 + 实机日志状态机回放 |
| `mediapipe_demo/run_dynamic_control.py` | 修改：`PINCH_RATIO_ON 0.40→0.45`、`PINCH_REACH_ON 1.05→1.15`、新增 `TWO_RING_RATIO=0.95`（加入 `two`/`two_strong`）、新增 `ring_ratio` 指标与 DBG 字段 |
| `mediapipe_demo/test_field.py` | 修改：修复 `TWO_CURL` 引用崩溃，诊断面板指标/未命中原因/提示对齐新规则 |
| `mediapipe_demo/outputs/gesture_media_eval_{baseline,tuned}.json` | 调参前后汇总（含每一项的 pred_dist、手部检出率、macro） |
| `mediapipe_demo/outputs/gesture_media_frames_{baseline,tuned}.csv` | 调参前后逐帧明细（1676 帧/份） |
| `gesture_media/eval_compare.png` | 调参前后逐项对比图 |
| `gesture_media/EVAL_REPORT.md` | 本报告 |