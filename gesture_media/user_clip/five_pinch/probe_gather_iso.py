# -*- coding: utf-8 -*-
"""采集“五指聚拢”几何指标（各向同性坐标：x * (w/h)，单位=画面高度），重做正/负样本标定。

上一版（gather_feat.json）直接用归一化坐标算距离：x 按画面宽归一化、y 按画面高归一化，
16:9 画面下 x 方向被压缩 0.5625 倍；而正样本 pinch.jpg 是 280x360 竖图（宽高比 0.78），
坐标系不一致 → 换成各向同性坐标后正/负样本才可比。
"""
import os, json, math
import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

ROOT = r"D:\Dwork\quickefiger\mediapipe_demo"
MEDIA = r"D:\Dwork\quickefiger\gesture_media"
MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "gather_iso_feat.json")

VIDEOS = [
    ("victory", os.path.join(MEDIA, "videos", "victory.mp4")),
    ("two_fingers", os.path.join(MEDIA, "videos", "two_fingers.mp4")),
    ("thumb_up", os.path.join(MEDIA, "videos", "thumb_up.mp4")),
    ("thumb_down", os.path.join(MEDIA, "videos", "thumb_down.mp4")),
    ("closed_fist", os.path.join(MEDIA, "videos", "closed_fist.mp4")),
    ("open_palm", os.path.join(MEDIA, "videos", "open_palm.mp4")),
    ("pointing_up", os.path.join(MEDIA, "videos", "pointing_up.mp4")),
    ("iloveyou", os.path.join(MEDIA, "videos", "iloveyou.mp4")),
    ("pinch", os.path.join(MEDIA, "videos", "pinch.mp4")),
    ("user_two", os.path.join(MEDIA, "user_clip", "videos", "user_two_fingers_20261222.mp4")),
]
IMG_DIR = os.path.join(MEDIA, "images")
TIPS = (4, 8, 12, 16, 20)


def feats(lms, aspect):
    def d(a, b):
        return math.hypot((a[0] - b[0]) * aspect, a[1] - b[1])
    p = d(lms[0], lms[9])
    if p < 1e-6:
        return None
    tips = [lms[k] for k in TIPS]
    cx = sum(t[0] for t in tips) / 5.0
    cy = sum(t[1] for t in tips) / 5.0
    t_spread = max(d(tips[i], tips[j]) for i in range(5) for j in range(i + 1, 5)) / p
    t_rad = max(d(t, (cx, cy)) for t in tips) / p
    d4max = max(d(lms[4], lms[k]) for k in (8, 12, 16, 20)) / p
    reach = sum(d(lms[0], t) for t in tips) / 5.0 / p
    reach_min = min(d(lms[0], t) for t in tips) / p
    reach_max = max(d(lms[0], t) for t in tips) / p
    t2m = sum(d(lms[t], lms[m]) for t, m in ((8, 5), (12, 9), (16, 13), (20, 17))) / 4.0 / p
    return {"t_spread": round(t_spread, 4), "t_rad": round(t_rad, 4), "d4max": round(d4max, 4),
            "reach": round(reach, 4), "reach_min": round(reach_min, 4), "reach_max": round(reach_max, 4),
            "t2m": round(t2m, 4)}


def rec_opts():
    return vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)


def main():
    rec = vision.GestureRecognizer.create_from_options(rec_opts())
    out = []
    for name, path in VIDEOS:
        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        i = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if i % 2 == 0:
                h, w = frame.shape[:2]
                if w > 960:
                    frame = cv2.resize(frame, (960, int(round(h * 960 / w))), interpolation=cv2.INTER_AREA)
                h, w = frame.shape[:2]
                aspect = w / float(h)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if res.hand_landmarks:
                    lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
                    g, sc = "None", 0.0
                    if res.gestures and res.gestures[0]:
                        g = res.gestures[0][0].category_name or "None"
                        sc = float(res.gestures[0][0].score)
                    f = feats(lms, aspect)
                    if f:
                        f.update({"src": name, "kind": "video", "aspect": round(aspect, 3), "frame": i,
                                  "t": round(i / fps, 3), "gesture": g, "score": round(sc, 3)})
                        out.append(f)
            i += 1
        cap.release()
        print(name, "frames:", i, flush=True)
    for fn in sorted(os.listdir(IMG_DIR)):
        if not fn.lower().endswith((".jpg", ".jpeg", ".png")):
            continue
        img = cv2.imread(os.path.join(IMG_DIR, fn))
        if img is None:
            continue
        h, w = img.shape[:2]
        aspect = w / float(h)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        if res.hand_landmarks:
            lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
            g, sc = "None", 0.0
            if res.gestures and res.gestures[0]:
                g = res.gestures[0][0].category_name or "None"
                sc = float(res.gestures[0][0].score)
            f = feats(lms, aspect)
            if f:
                f.update({"src": fn, "kind": "image", "aspect": round(aspect, 3), "frame": 0, "t": 0.0,
                          "gesture": g, "score": round(sc, 3)})
                out.append(f)
            print("image", fn, f"{w}x{h}", "aspect", round(aspect, 3), "->", g, flush=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("saved", OUT, len(out))


if __name__ == "__main__":
    main()