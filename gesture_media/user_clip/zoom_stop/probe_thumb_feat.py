# -*- coding: utf-8 -*-
"""采集 thumb 相关视频逐帧关键点特征，供设计“点赞/倒赞”几何校验用。"""
import os, sys, json, math
import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

ROOT = r"D:\Dwork\quickefiger\mediapipe_demo"
MEDIA = r"D:\Dwork\quickefiger\gesture_media"
MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "thumb_feat.json")

VIDEOS = [
    ("thumb_up", os.path.join(MEDIA, "videos", "thumb_up.mp4")),
    ("thumb_down", os.path.join(MEDIA, "videos", "thumb_down.mp4")),
    ("closed_fist", os.path.join(MEDIA, "videos", "closed_fist.mp4")),
    ("open_palm", os.path.join(MEDIA, "videos", "open_palm.mp4")),
    ("pointing_up", os.path.join(MEDIA, "videos", "pointing_up.mp4")),
    ("victory", os.path.join(MEDIA, "videos", "victory.mp4")),
    ("iloveyou", os.path.join(MEDIA, "videos", "iloveyou.mp4")),
    ("pinch", os.path.join(MEDIA, "videos", "pinch.mp4")),
    ("user_two", os.path.join(MEDIA, "user_clip", "videos", "user_two_fingers_20261222.mp4")),
]


def d(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def feats(lms):
    # lms: 21 x 3 list
    p = d(lms[0], lms[9])
    if p < 1e-6:
        return None
    f = {"palm": p}
    for idx in (4, 8, 12, 16, 20):
        f[f"r{idx}"] = d(lms[0], lms[idx]) / p
    f["d45"] = d(lms[4], lms[5]) / p
    f["d49"] = d(lms[4], lms[9]) / p
    f["d4_13"] = d(lms[4], lms[13]) / p
    f["d4_17"] = d(lms[4], lms[17]) / p
    f["d48"] = d(lms[4], lms[8]) / p
    f["d412"] = d(lms[4], lms[12]) / p
    # 拇指相对手掌的方向（关键点坐标 y 向下）：(tip4 - wrist) 归一化
    vx, vy = (lms[4][0] - lms[0][0]) / p, (lms[4][1] - lms[0][1]) / p
    n = math.hypot(vx, vy) or 1.0
    f["t_dx"], f["t_dy"] = vx / n, vy / n
    # 拇指与“腕->中指根”方向的夹角 cos
    mx, my = (lms[9][0] - lms[0][0]) / p, (lms[9][1] - lms[0][1]) / p
    mn = math.hypot(mx, my) or 1.0
    f["t_cos"] = (vx * mx + vy * my) / (n * mn)
    # 拇指尖相对全手的极值：y 最小(最上)/最大(最下) 的 landmark 是 4 吗？
    ys = [l[1] for l in lms]
    f["tip4_is_top"] = 1 if lms[4][1] <= min(ys) + 1e-9 else 0
    f["tip4_is_bottom"] = 1 if lms[4][1] >= max(ys) - 1e-9 else 0
    # 四指平均伸展度
    f["f4mean"] = (f["r8"] + f["r12"] + f["r16"] + f["r20"]) / 4.0
    f["f4max"] = max(f["r8"], f["r12"], f["r16"], f["r20"])
    return f


def main():
    opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
    rec = vision.GestureRecognizer.create_from_options(opts)
    out = []
    for name, path in VIDEOS:
        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        i = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if i % 2 == 0:  # 隔一帧采
                h, w = frame.shape[:2]
                if w > 960:
                    frame = cv2.resize(frame, (960, int(round(h * 960 / w))), interpolation=cv2.INTER_AREA)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if res.hand_landmarks:
                    lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
                    g, sc = "None", 0.0
                    if res.gestures and res.gestures[0]:
                        g = res.gestures[0][0].category_name or "None"
                        sc = float(res.gestures[0][0].score)
                    f = feats(lms)
                    if f:
                        f.update({"video": name, "frame": i, "t": round(i / fps, 3), "gesture": g, "score": round(sc, 3)})
                        out.append(f)
            i += 1
        cap.release()
        print(name, "frames:", i, flush=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("saved", OUT, len(out))


if __name__ == "__main__":
    main()