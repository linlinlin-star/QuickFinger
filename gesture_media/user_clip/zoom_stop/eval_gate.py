# -*- coding: utf-8 -*-
"""评估“点赞/倒赞几何校验”门限在已采集特征上的召回/误放情况。"""
import json, os, collections

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "thumb_feat.json")
rows = json.load(open(P, encoding="utf-8"))


def gate(r, r4_min=1.60, f4max_max=1.30, d48_min=0.60, dir_min=0.25):
    if r["r4"] < r4_min:
        return False
    if r["f4max"] > f4max_max:
        return False
    if r["d48"] < d48_min:
        return False
    if r["gesture"] == "Thumb_Up" and r["t_dy"] > -dir_min:
        return False
    if r["gesture"] == "Thumb_Down" and r["t_dy"] < dir_min:
        return False
    return True


def geo_only(r):  # 不看方向，只看“拇指伸出 + 四指蜷起 + 不捏合”
    return r["r4"] >= 1.60 and r["f4max"] <= 1.30 and r["d48"] >= 0.60


pos = [r for r in rows if r["gesture"] in ("Thumb_Up", "Thumb_Down")]
neg = [r for r in rows if r["gesture"] not in ("Thumb_Up", "Thumb_Down")]

print(f"阈值: r4>=1.60 f4max<=1.30 d48>=0.60 dir>=0.25")
print(f"正样本(标签为 Thumb_Up/Down) {len(pos)}: 通过 {sum(gate(r) for r in pos)} "
      f"(UP {sum(gate(r) for r in pos if r['gesture']=='Thumb_Up')}/{sum(1 for r in pos if r['gesture']=='Thumb_Up')}, "
      f"DOWN {sum(gate(r) for r in pos if r['gesture']=='Thumb_Down')}/{sum(1 for r in pos if r['gesture']=='Thumb_Down')})")
print(f"负样本(标签为其他) {len(neg)}: 几何通过 {sum(gate(r) for r in neg)}  (仅几何不看方向 {sum(geo_only(r) for r in neg)})")

# 漏掉的负样本明细（哪些视频/帧在几何上也像 thumb）
print("\n== 几何通过的非 thumb 帧 ==")
for r in neg:
    if gate(r):
        print(f"  {r['video']:12s} f={r['frame']:3d} t={r['t']:6.2f} g={r['gesture']:12s} r4={r['r4']:.2f} f4max={r['f4max']:.2f} d48={r['d48']:.2f} t_dy={r['t_dy']:+.2f} score={r['score']}")

print("\n== 未通过的正样本 ==")
for r in pos:
    if not gate(r):
        print(f"  {r['video']:12s} f={r['frame']:3d} t={r['t']:6.2f} g={r['gesture']:12s} r4={r['r4']:.2f} f4max={r['f4max']:.2f} d48={r['d48']:.2f} t_dy={r['t_dy']:+.2f} score={r['score']}")

# 对负样本逐视频统计“几何像 thumb 的帧占比”
print("\n== 各视频中几何通过(不看标签)的帧数/总帧数 ==")
by = collections.defaultdict(lambda: [0, 0])
for r in rows:
    k = (r["video"], r["gesture"])
    by[k][1] += 1
    if gate(r):
        by[k][0] += 1
for k, (a, b) in sorted(by.items()):
    print(f"  {k[0]:12s} {k[1]:12s} {a}/{b}")

# 不同阈值组合的召回/误放
print("\n== 阈值扫描 (正样本通过率 / 负样本通过数) ==")
for r4m in (1.50, 1.55, 1.60, 1.65, 1.70):
    for f4m in (1.15, 1.25, 1.30, 1.40):
        for d48m in (0.50, 0.60, 0.70):
            tp = sum(gate(r, r4m, f4m, d48m) for r in pos)
            fp = sum(gate(r, r4m, f4m, d48m) for r in neg)
            print(f"  r4>={r4m:.2f} f4max<={f4m:.2f} d48>={d48m:.2f} -> pos {tp}/{len(pos)}  neg_pass {fp}")