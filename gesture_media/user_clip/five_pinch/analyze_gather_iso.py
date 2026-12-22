# -*- coding: utf-8 -*-
"""分析 gather_iso_feat.json（各向同性坐标）：正样本 pinch.jpg，负样本其余 562 帧。"""
import json, os, collections

HERE = os.path.dirname(os.path.abspath(__file__))
D = json.load(open(os.path.join(HERE, "gather_iso_feat.json"), encoding="utf-8"))
KEYS = ["t_spread", "t_rad", "d4max", "reach", "reach_min", "reach_max", "t2m"]
pos = [r for r in D if r["src"] == "pinch.jpg"]
neg = [r for r in D if r["src"] != "pinch.jpg"]


def q(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, max(0, int(round(p * (len(v) - 1)))))]


print("POS pinch.jpg:", json.dumps(pos, ensure_ascii=False))
print("\nNEG (n=%d) 各指标全量分位:" % len(neg))
for k in KEYS:
    v = [r[k] for r in neg]
    print(f"  {k:9s} min={min(v):.3f} p1={q(v,.01):.3f} p5={q(v,.05):.3f} p25={q(v,.25):.3f} "
          f"p50={q(v,.5):.3f} p95={q(v,.95):.3f} max={max(v):.3f}")

print("\n负样本里各指标最“像聚拢”的 15 帧（按 t_spread 最小）:")
for r in sorted(neg, key=lambda r: r["t_spread"])[:15]:
    print(f"  {r['src']:14s} f{r['frame']:<4d} {r['gesture']:11s} sp={r['t_spread']:.3f} rad={r['t_rad']:.3f} "
          f"d4max={r['d4max']:.3f} reach={r['reach']:.3f} t2m={r['t2m']:.3f}")

print("\n候选规则（正=pinch.jpg 通过? / 负=误触数）:")
cands = [
    (0.50, 0.55, 1.05, 0.60),
    (0.45, 0.55, 1.05, 0.60),
    (0.45, 0.50, 1.15, 0.70),
    (0.45, 0.55, 1.15, 0.70),
    (0.42, 0.50, 1.20, 0.75),
    (0.50, 0.60, 1.15, 0.70),
    (0.45, 0.50, 1.20, 0.80),
    (0.40, 0.45, 1.20, 0.70),
    (0.48, 0.55, 1.10, 0.70),
]
for sp, d4, rc, t2m in cands:
    rule = lambda r: r["t_spread"] <= sp and r["d4max"] <= d4 and r["reach"] >= rc and r["t2m"] >= t2m
    ok_pos = all(rule(r) for r in pos)
    hits = [r for r in neg if rule(r)]
    print(f"  spread<={sp} d4max<={d4} reach>={rc} t2m>={t2m}: POS={'PASS' if ok_pos else 'FAIL'} "
          f"FP={len(hits)} src={dict(collections.Counter(r['src'] for r in hits))}")
    for r in hits[:6]:
        print(f"      fp: {r['src']} f{r['frame']} {r['gesture']} sp={r['t_spread']:.3f} d4max={r['d4max']:.3f} "
              f"reach={r['reach']:.3f} t2m={r['t2m']:.3f}")

print("\n静态图（各向同性向量）:")
for r in D:
    if r["kind"] == "image":
        print(f"  {r['src']:18s} asp={r['aspect']:.2f} {r['gesture']:11s} sp={r['t_spread']:.3f} rad={r['t_rad']:.3f} "
              f"d4max={r['d4max']:.3f} reach={r['reach']:.3f} t2m={r['t2m']:.3f}")