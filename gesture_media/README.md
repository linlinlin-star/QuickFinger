# 手势素材（gesture_media）

为 `mediapipe_demo` 手势实验（静态手势分类 + 捏合 / 双指并拢 动态手势）整理的示例图片与视频。

- `images/`：9 种手势各 1 张实拍/写实手势图
- `videos/`：9 种手势各 1 段演示视频（5 段 Mixkit 720p 实拍 + 4 段 GIPHY 动图转 mp4）
- `two_fingers_more/`：**two_fingers 补充素材（10 张实拍双指图 + 6 段真实视频，共 8317 帧）**，含四向滑动评测与预览拼图，详见 [two_fingers_more/README.md](two_fingers_more/README.md)
- `user_clip/`：**用户自拍双指片段（16.6 s / 249 帧）的评测与状态机调参报告**（手短暂出画保留滑动原点 `TWO_ABSENT_KEEP_S=0.50`，四向全通 + 回归），详见 [user_clip/README.md](user_clip/README.md)
  - `user_clip/down_poses/`：**双指朝下专项**（用户 3 张朝下截图；检出回退 `FallbackHandDetector` + `TWO_STRONG_MID=1.45`；合成下滑 检出 44.8%→70.7%、下滑 23→37），详见 [user_clip/down_poses/README.md](user_clip/down_poses/README.md)
  - `user_clip/zoom_stop/`：**点赞/倒赞缩放停不下来修复**（每帧“内置标签 + 关键点几何”双校验，进入 2 帧 / 退出 3 帧；仿真停手后残留触发 18→0），详见 [user_clip/zoom_stop/README.md](user_clip/zoom_stop/README.md)
  - `user_clip/five_pinch/`：**五指捏合 = 左键按住 / 拖动选取**（五指聚拢几何判定 `t_spread/d4max/reach/t2m`，各向同性坐标；562 负样本 0 误触、12 项仿真全过），详见 [user_clip/five_pinch/README.md](user_clip/five_pinch/README.md)
  - `user_clip/iloveyou_right_click/`：**我爱你手势 ILoveYou = 鼠标右键单击**（`STATIC_CLICK` 加 ILoveYou→right，后端新增 `right_click()`；7 项仿真全过），详见 [user_clip/iloveyou_right_click/README.md](user_clip/iloveyou_right_click/README.md)
  - `user_clip/hold_hotkeys/`：**静态长按默认 3 秒 = 系统快捷键**（Open_Palm 按住 → Win+Tab 展示后台任务；Closed_Fist 按住 → Win+D 显示桌面；两个动作时长可在控制面板分别调整；状态机仿真 + 实机 `keybd_event` 截图验证），详见 [user_clip/hold_hotkeys/README.md](user_clip/hold_hotkeys/README.md)
  - `user_clip/victory_sensitivity/`：**剪刀手（Victory）= 左键单击灵敏度修复（方案 A）**（标签 None + V 几何补位、双指占位豁免 `VICTORY_TRUST_LABEL`、点击待发锁存；13 项仿真全过，44 分钟实机日志回放左键 55→80、Victory 保持段覆盖 45/82→60/82，双指滚动零回归），详见 [user_clip/victory_sensitivity/README.md](user_clip/victory_sensitivity/README.md)
  - `user_clip/pinch_release/`：**捏合松开后仍判“控制鼠标”修复**（保持期改用各向同性 `d48_iso` + `d48_iso≥0.55` 连续 2 帧二值退出，进入仍用原 `d48`；11 项仿真全过，gesture_media 9 图 + 9 视频 1676 帧逐项 0 回归），详见 [user_clip/pinch_release/README.md](user_clip/pinch_release/README.md)

## 一、手势与实验映射

| 手势 key | 中文 | 类型 | 实验中的用途（run_mouse_control / run_dynamic_control） |
|---|---|---|---|
| `pinch` | 捏合（拇指 + 食指） | 自定义（关键点几何判定） | 移动指针 / 按住拖拽 |
| `two_fingers` | 双指并拢（食指 + 中指） | 自定义（关键点几何判定） | 保持方向连续滚动 |
| `thumb_up` | 点赞（Thumb_Up） | 内置分类 | 按住放大 |
| `thumb_down` | 倒赞（Thumb_Down） | 内置分类 | 按住缩小 |
| `closed_fist` | 握拳（Closed_Fist） | 内置分类 | 左键单击 |
| `victory` | 剪刀手（Victory） | 内置分类 | 右键单击 |
| `pointing_up` | 食指向上指（Pointing_Up） | 内置分类 | 移动鼠标指针 |
| `open_palm` | 张开手掌（Open_Palm） | 内置分类 | 按住向上滚动 |
| `iloveyou` | 我爱你手势（ILoveYou） | 内置分类 | 按住向下滚动 |

## 二、图片清单（images/）

| 文件 | 手势 | 分辨率 | 来源 |
|---|---|---|---|
| `pinch.jpg` | 捏合 | 280×360 | https://aka.doubaocdn.com/l/Pa2oUVTJIy |
| `two_fingers.jpg` | 双指并拢 | 626×626 | https://aka.doubaocdn.com/l/oM4Ba4UFBZ |
| `thumb_up.jpg` | 点赞 | 789×540 | https://aka.doubaocdn.com/l/VlFfRh1JGp |
| `thumb_down.jpg` | 倒赞 | 997×1000 | https://aka.doubaocdn.com/l/vfNXXqsEJV |
| `closed_fist.jpg` | 握拳 | 819×581 | https://aka.doubaocdn.com/l/2ja26PUiO0 |
| `victory.jpg` | 剪刀手 | 661×360 | https://aka.doubaocdn.com/l/sj2UOLCrqa |
| `pointing_up.jpg` | 食指向上指 | 980×980 | https://aka.doubaocdn.com/l/iyWfcBRsfp （Vecteezy 免费 PNG，页面标注 AI 生成） |
| `open_palm.jpg` | 张开手掌 | 1023×682 | https://aka.doubaocdn.com/l/FzfT3t3k5k |
| `iloveyou.jpg` | 我爱你手势 | 630×360 | https://aka.doubaocdn.com/l/2Oc0ZBuEyk |

## 三、视频清单（videos/）

| 文件 | 手势 | 分辨率 · 时长 | 来源 |
|---|---|---|---|
| `pinch.mp4` | 捏合 | 480×268 · 1.9s | GIPHY 「Little Bit GIF by Much」 https://giphy.com/gifs/much-little-small-3ohzdQDcPFbBI3MhAk |
| `two_fingers.mp4` | 双指并拢 | 480×480 · 5.0s | GIPHY 「Peace Sign Fingers GIF by Nice Moves MN」 https://giphy.com/gifs/n4cKW6BPXEUXVQuWpb |
| `thumb_up.mp4` | 点赞 | 1280×720 · 5.9s | Mixkit #24665 「Thumbs up against a dark background」 https://assets.mixkit.co/videos/24665/24665-720.mp4 |
| `thumb_down.mp4` | 倒赞 | 1280×720 · 11.5s | Mixkit #13136 「A young woman showing thumb down as a sign of dislike」 https://assets.mixkit.co/videos/13136/13136-720.mp4 |
| `closed_fist.mp4` | 握拳 | 1280×720 · 13.8s | Mixkit #46485 「Closed fist raised in front of a steel door」 https://assets.mixkit.co/videos/46485/46485-720.mp4 |
| `victory.mp4` | 剪刀手 | 1280×720 · 13.7s | Mixkit #46264 「Smiling Doctor making the sign of love and peace with his hand」 https://assets.mixkit.co/videos/46264/46264-720.mp4 |
| `pointing_up.mp4` | 食指向上指 | 1280×720 · 8.3s | Mixkit #47367 「Pointing hand on grey cheker board background」 https://assets.mixkit.co/videos/47367/47367-720.mp4 |
| `open_palm.mp4` | 张开手掌 | 270×480 · 4.4s | GIPHY 「Open Palm Hands GIF by JCAdigital」 https://giphy.com/gifs/hands-counting-tendance-6uWwdkVIpCgONRAhWN |
| `iloveyou.mp4` | 我爱你手势 | 480×270 · 3.0s | GIPHY 「I Love You GIF by Invest In Access」 https://giphy.com/gifs/Invest-In-Access-R5cxgBSnaDBAI0XSf6 |

## 四、用实验自带模型做的对应性校验

用 `mediapipe_demo/assets/gesture_recognizer.task`（IMAGE 模式，Top-1）对图片做了识别，捏合/双指并拢则按
`run_dynamic_control.py` 中 `detect_pose` 的几何阈值（PINCH_RATIO_ON=0.40、PINCH_REACH_ON=1.05；TWO_REACH=1.10、TWO_CURL=1.60、TWO_SEP=1.75）判定：

| 手势 | 图片校验结果 |
|---|---|
| pinch | 命中 pinch 规则（d48=0.13，r8=1.54） |
| two_fingers | 命中 two_finger 规则（r8=2.50、r12=2.64、r16=1.40、r20=1.40、sep_ratio=0.71） |
| thumb_up | Thumb_Up（0.64） |
| thumb_down | Thumb_Down（0.86） |
| closed_fist | Closed_Fist（0.76） |
| victory | Victory（0.80） |
| pointing_up | Pointing_Up（0.77） |
| open_palm | Open_Palm（0.61） |
| iloveyou | ILoveYou（0.86） |

视频抽 12 帧抽检：thumb_up 9/12 帧、thumb_down 7/12、victory 10/12、open_palm 3/12、iloveyou 4/12 被识别为对应内置手势；
pinch 8/12 帧命中几何规则；pointing_up 手臂较远仅 1/12 帧被检出；closed_fist（逆光拳头）和 two_fingers（线稿动画）模型未检出，画面内容本身正确。

## 五、说明

- 图片来自网络图片搜索（CDN 链接见上表）；视频来自 Mixkit（Mixkit Free License）与 GIPHY（版权归各作者）。
- 以上素材仅用于本实验的本地演示 / 测试 / 文档配图；如需公开发布，请自行确认授权或替换为自有素材。
- 命名与脚本中的手势 key 保持一致，可直接按文件名对应。