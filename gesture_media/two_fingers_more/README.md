# two_fingers 补充素材（gesture_media/two_fingers_more）

> 2026-12-22　用途：为双指并拢（`two_finger`）及双指「上 / 下 / 左 / 右」滑动识别补充实拍素材，并做了一轮验证评测。

## 一句话结论

补充 **10 张双指并拢图片 + 6 段真实视频（共 8317 帧）**：

- 图片：**10/10** 单帧命中 `two_finger`（原本只有 `gesture_media/images/two_fingers.jpg` 1 张）；
- 视频：全帧跑 `LIVE_STREAM + DynamicMouseController` 链路，手部检出 **70.2%**（5836/8317）、原始双指 **53.8%**（4478）、稳定双指 **58.2%**（4842），并自然触发了上 45 / 下 96 / 左 34 / 右 5 次滑动事件；
- 四向方向测试（用 10 张新图各合成 上/下/左/右 平移视频，40 次）：**38/40（95.0%）**，其中 9 张近景图 **36/36**，唯一失败的是 1 张远景人物图（手太小，上/下未触发）。

## 目录结构

```
gesture_media/two_fingers_more/
├── README.md               本文件
├── preview_images.jpg      10 张图片拼图预览
├── preview_videos.jpg      6 段视频抽帧预览
├── images/                 10 张（two_fingers_01 ~ 10）
└── videos/                 6 段（two_fingers_01 ~ 06）
```

## 图片清单（10 张）

单帧口径：GestureRecognizer IMAGE 模式 + `DynamicMouseController.detect_pose`（宽 ≤ 960）。

| 文件 | 尺寸 | 画面 | 来源站点 | 手部 | 判定 | r8 | ring_ratio | sep_ratio | 检索图链 |
|---|---|---|---:|---:|---:|---:|---:|---|
| `two_fingers_01_side_right.jpg` | 454×340 | 侧视，食指中指并拢指向右 | PhotoAC | 1 | two_finger | 1.83 | 0.36 | 0.64 | https://aka.doubaocdn.com/l/qT4JLJHcRH |
| `two_fingers_02_palm_right.jpg` | 800×420 | 掌心朝前，两指并拢向右（带袖口） | Dreamstime | 1 | two_finger | 1.96 | 0.33 | 0.94 | https://aka.doubaocdn.com/l/oLhbAmL4HI |
| `two_fingers_03_back_up.jpg` | 746×900 | 手背朝前，两指并拢向上 | Dreamstime | 1 | two_finger | 1.71 | 0.50 | 0.53 | https://aka.doubaocdn.com/l/Uw9Azh1VSM |
| `two_fingers_04_palm_up_thumb_hold.jpg` | 350×1008 | 掌心朝前，拇指压住无名指小指，两指向上 | 熊猫办公 | 1 | two_finger | 2.03 | 0.26 | 0.90 | https://aka.doubaocdn.com/l/cxYaHuMyAQ |
| `two_fingers_05_palm_up.jpg` | 747×1023 | 掌心朝前，两指并拢向上 | 海能 | 1 | two_finger | 1.92 | 0.36 | 0.71 | https://aka.doubaocdn.com/l/1wOjBfUrmi |
| `two_fingers_06_male_right.jpg` | 1000×667 | 男性手，两指并拢向右（白底） | 图虫创意 | 1 | two_finger | 1.74 | 0.28 | 0.76 | https://aka.doubaocdn.com/l/CV8JR19tgn |
| `two_fingers_07_slight_gap_left.jpg` | 400×225 | 两指微张指向左（sep=1.48，临界通过） | Dreamstime | 1 | two_finger | 1.93 | 0.42 | 1.48 | https://aka.doubaocdn.com/l/PjnqDJSQ8A |
| `two_fingers_08_diagonal_up.jpg` | 639×360 | 两指并拢斜向上 | Adobe Stock | 1 | two_finger | 1.93 | 0.23 | 0.92 | https://aka.doubaocdn.com/l/S8tv57JuVb |
| `two_fingers_09_trackpad_scroll.jpg` | 1500×1000 | 触控板上双指上下滚动（带蓝色箭头） | Pechkin | 1 | two_finger | 2.03 | 0.50 | 0.97 | https://aka.doubaocdn.com/l/FqogOYJiQv |
| `two_fingers_10_scene_woman_right.jpg` | 901×600 | 人物场景，女子双指指向右（手部较小） | 699pic | 1 | two_finger | 1.98 | 0.45 | 0.18 | https://aka.doubaocdn.com/l/8LPJ2ZwuFP |

> 检索图链是图片搜索工具返回的 CDN 地址（非图库永久页）；站点名为搜索结果标注的来源图库。全部仅作本地实验/学习使用。

## 视频清单（6 段）

全帧口径：`eval_two_fingers_more.py`（LIVE_STREAM 逐帧，`num_hands=1`、conf 0.5/0.5、宽 ≤960，喂给 `DynamicMouseController.update()` 状态机）。

| 文件 | 来源 | 时长 / 帧率 / 帧数 | 内容 | 手部检出 | 原始 two | 稳定 two | 触发滑动 上/下/左/右 |
|---|---|---|---|---:|---:|---:|---|
| `two_fingers_01_man_up_pexels_8484821.mp4` | Pexels（video 8484821） | 10.0s / 25fps / 249 | 男子竖屏正面，双指并拢朝上，手从画面右侧缓慢左移 | 100.0% | 100.0% | 99.6% | 0 / 0 / **34** / 0 |
| `two_fingers_02_stand_up_douyin_7715977094236548986.mp4` | 抖音 7715977094236548986 | 22.9s / 56.2fps / 1284 | “双指立起”手指操：食指中指并拢立起、其余手指收拢，反复起落 | 93.0% | 87.3% | 87.6% | 14 / 31 / 0 / 0 |
| `two_fingers_03_finger_exercise_douyin_7431722868058148148.mp4` | 抖音 7431722868058148148 | 28.7s / 30fps / 861 | “金刚立掌固”手指操：拇指压无名指小指，食指中指并拢 | 89.5% | 81.5% | 87.7% | 8 / 44 / 0 / 0 |
| `two_fingers_04_trackpad_mac_douyin_7608506847016756729.mp4` | 抖音 7608506847016756729 | 61.3s / 30fps / 1838 | MacBook 触控板手势：单指 / 双指 / 上下滚动 / 左右滑动 | 87.7% | 79.1% | 83.2% | 7 / 14 / 0 / 3 |
| `two_fingers_05_trackpad_huawei_douyin_7268461970171514164.mp4` | 抖音 7268461970171514164 | 68.3s / 30fps / 2049 | 华为笔记本触控板：双指上下滑动等 | 59.5% | 34.2% | 41.4% | 13 / 1 / 0 / 0 |
| `two_fingers_06_trackpad_mac_teach_douyin_7569414463821024550.mp4` | 抖音 7569414463821024550 | 68.0s / 30fps / 2036 | Mac 触控板手势教学（双指上下 / 左右滑动） | 38.8% | 12.4% | 16.6% | 3 / 6 / 0 / 2 |
| **合计** | | **175.2s / 8317 帧** | | **70.2%**（5836） | **53.8%**（4478） | **58.2%**（4842） | **45 / 96 / 34 / 5** |

视频来源页：Pexels `https://www.pexels.com/video/8484821/`；抖音 `https://www.iesdouyin.com/share/video/<视频ID>`。

## 方向（上下左右）识别验证

### 1) 受控四向平移测试（`eval_two_fingers_direction.py`）

把每张新图在原背景上按缓动曲线平移，合成 1280×720@30fps 测试片段（纵向 240px、横向 260px，与 `make_dynamic_stream_input.py` 的既有合成参数一致），走线上同款 LIVE_STREAM + 状态机，取**第一次触发的 swipe 方向**与期望方向比较：

| 方向 | 通过 / 总数 | 说明 |
|---|---|---|
| 上 | 9 / 10 | 1 张失败：`two_fingers_10_scene_woman_right.jpg`（未触发） |
| 下 | 9 / 10 | 同上 |
| 左 | 10 / 10 | 全部命中 |
| 右 | 10 / 10 | 全部命中 |
| **合计** | **38 / 40（95.0%）** | **9 张近景图 36/36 全对**；0 次方向判反 |

失败原因（已排查）：`two_fingers_10_scene_woman_right.jpg` 是全身人物场景图，缩到 430 高度后手部只有约 50px，上/下平移过程中关键点抖动导致 `two_finger` 状态不稳定（该片段 raw two 仅 7/61 帧），左/右两向正常；属于素材远景手太小，不是方向判定逻辑错误。

### 2) 真实视频里自然触发的滑动（无需合成）

- `two_fingers_01_man_up_pexels`：手在画面中向左平移 0.22 画高（0.463→0.246），识别为 `left` 保持触发 34 次，**方向与画面一致**。
- `two_fingers_04_trackpad_mac`：依次出现 `down`、`up`、`right` 方向触发；`two_fingers_06_trackpad_mac_teach` 出现 `down`、`right`、`up`；`two_fingers_02/03` 手指操起落对应 `down`/`up`。教学视频有剪辑与字幕、没有逐帧真值，**这些数字用于鲁棒性/误触压力测试，不宜直接当准确率**。

### 3) 重要观察（供下一轮调阈值参考，本轮未改任何线上阈值）

触控板俯拍视频（04/05/06）里“**手掌平放 / 四指搭在触控板**”的帧也会被判成 `two_finger`（例如 04 视频 4.2~4.5s 字幕是“单指轻点就是鼠标左键”，手是四指平放，却稳定判双指并触发了 7 次 `down`）。原因是俯拍视角下无名指/小指显得短：

| 样本 | r16/r12（无名指伸直比） | r20/r12 | `ring_ratio = min(r16,r20)/r12` |
|---|---|---|---|
| 10 张标准双指图片 | 0.28 ~ **0.61** | 0.24 ~ 0.50 | 0.23 ~ 0.50 |
| 旧 `assets/two_fingers.jpg` | 0.53 | 0.53 | 0.53 |
| 触控板平放手（04 视频 4~6s 中位） | **0.82 ~ 0.83** | 0.61 ~ 0.62 | 0.60 ~ 0.61 |

→ 两者在 `r16/r12` 上有间隔（≤0.61 vs ≥0.79），后续可尝试加一条如 `r16/r12 < 0.70` 的约束压掉“平放手被当双指”，但需在旧素材与实机日志上回归后再动。（截至 2026-12-22 仍未实施；同日 `user_clip/` 轮只修了“手短暂出画保留滑动原点”，`r16/r12` 约束未动。）

## 素材使用建议

- **单帧/静态回归**：`images/01~09`（近景、清晰、角度多样：正面掌心、手背、侧视、白底、触控板）；`10` 是远景人物图，可当“小目标难例”。
- **双指正样本视频**：`videos/02`（双指立起手指操，手大且双指并拢稳定 87.6%）、`videos/03`（金刚立掌固，87.7%）、`videos/01`（Pexels，99.6%，含真实左移）。
- **触控板场景鲁棒性/误触测试**：`videos/04 / 05 / 06`（含真实上/下/左/右滑动，也含平放手误判现象）。
- 这批素材解决的是“补充双指样本、验证四向方向逻辑”，不是重训模型（`gesture_recognizer.task` 仍为预训练模型，无本地训练入口）。

## 未采用候选（如实记录）

| 候选 | 原因 |
|---|---|
| 图片 ASUS 触控板双指图（480×480） | 两指张开，`sep_ratio=1.847 > 1.75`，raw=None，未收录 |
| 图片 AnyViewer 触控板红箭头图（540×360） | 未检出手部，未收录 |
| 抖音 7498254429473312040（触摸板手势自定义设置） | 全片 two 覆盖仅约 8%，多为设置界面，未收录 |
| 抖音 7668247365937122560（笔记本触摸板正确用法） | two 覆盖约 7%，未收录 |
| 抖音 7623725251994179250（Mac 触控板手势详解） | two 覆盖约 12% 且集中局部，未收录 |
| GIPHY `6KLewM3hVbvEgfv3af` / `i6SC5LdIPUI2HdESIh` / `JRCcAP2u8WUSVOPGHH` | 手部检出 5.6% / 0% / 35.4%（且 sep 中位 1.97），未收录 |
| Pexels 4629656（霓虹 V 字，指张开）、8819026（黏土手） | 非实拍手 / 两指张开，未收录 |

## 复现命令

```powershell
cd D:\Dwork\quickefiger\mediapipe_demo
.\.venv\Scripts\python.exe eval_two_fingers_more.py        # 图片+视频全帧评测 -> outputs/two_fingers_more_eval.json / _frames.csv
.\.venv\Scripts\python.exe eval_two_fingers_direction.py   # 四向合成测试 -> outputs/two_fingers_direction_eval.json
```

新增脚本：`mediapipe_demo/eval_two_fingers_more.py`、`mediapipe_demo/eval_two_fingers_direction.py`；本目录与旧 `gesture_media/`（9 图 9 视频）互不影响。

## 版权说明

素材均来自公开可访问的图库 / 视频平台（Pexels、抖音、PhotoAC、Dreamstime、熊猫办公、海能、图虫创意、Adobe Stock、Pechkin、699pic），仅用于本地实验、算法评测与学习，**请勿二次分发或商用**；如需公开使用请回源站确认授权。