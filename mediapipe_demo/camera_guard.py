# -*- coding: utf-8 -*-
"""摄像头掉线 / 打开失败自动重连状态机（纯逻辑，不依赖 OpenCV，便于离线单元测试）。

策略：
  - 偶发一两帧读不出来（瞬时卡顿）不判掉线，继续读；
  - 连续失败超过 fail_grace_s（默认 2 秒）判定掉线 → 释放旧句柄并进入退避重连；
  - 重连失败按 1s → 2s → 5s 退避间隔重试（超过最后一档后保持最后一档间隔）；
  - 重连成功复位全部状态，并返回 True 让调用方提示“摄像头已恢复”；
  - 用户主动取消接管时调用 reset()：停止后台重连且不弹“已恢复”通知。
"""

from __future__ import annotations


class CameraGuard:
    DEFAULT_BACKOFF_S = (1.0, 2.0, 5.0)

    def __init__(self, fail_grace_s: float = 2.0, backoff_s=None):
        self.fail_grace_s = float(fail_grace_s)
        self.backoff_s = tuple(float(x) for x in (backoff_s if backoff_s is not None else self.DEFAULT_BACKOFF_S))
        if not self.backoff_s:
            self.backoff_s = (1.0,)
        self.reset()

    def reset(self):
        self.offline = False           # True = 摄像头暂时不可用，等待/正在重连
        self._fail_since = None        # 连续读帧失败开始时间戳
        self._next_attempt = 0.0       # 下次允许尝试重连的时间戳
        self._attempt_failures = 0     # 已进入重连后累计打开失败次数（决定退避档位）

    def note_frame_ok(self, now: float) -> bool:
        """一帧读取成功。返回 True 表示此前处于已报告的掉线状态（即本次为掉线恢复）。"""
        was_reported = bool(self.offline)
        self.reset()
        return was_reported

    def note_frame_fail(self, now: float) -> str:
        """一帧读取失败，返回 'wait'（偶发失败，跳过本帧继续读）或 'dropped'（已判掉线）。"""
        now = float(now)
        if self.offline:
            return "dropped"
        if self._fail_since is None:
            self._fail_since = now
        if (now - self._fail_since) < self.fail_grace_s:
            return "wait"
        self.offline = True
        self._fail_since = None
        self._attempt_failures = 0
        self._next_attempt = now   # 掉线后立即尝试第一次重连
        return "dropped"

    def mark_offline(self, now: float, delay_s: float = 0.0):
        """启动即打不开或恢复接管时打不开：直接进入离线重连模式。"""
        self.offline = True
        self._fail_since = None
        self._attempt_failures = 0
        self._next_attempt = float(now) + max(0.0, float(delay_s))

    def should_attempt(self, now: float) -> bool:
        """当前时间是否到达下一次允许重试打开摄像头的时刻。"""
        return bool(self.offline and float(now) >= self._next_attempt)

    def on_attempt_failed(self, now: float) -> float:
        """重连打开失败：按 1s / 2s / 5s 档位安排下次重试，返回本次退避间隔秒数。"""
        now = float(now)
        idx = min(self._attempt_failures, len(self.backoff_s) - 1)
        delay = float(self.backoff_s[idx])
        self._attempt_failures += 1
        self.offline = True
        self._next_attempt = now + delay
        return delay
