# -*- coding: utf-8 -*-
"""实机验证 WinMouseBackend.win_tab()/win_d()（keybd_event 合成 Win+Tab / Win+D）是否真的生效。
每隔一步用 PIL.ImageGrab 截图留证；Win+Tab 后发 Esc 关闭任务视图；Win+D 发两次（第二次恢复窗口）。"""
import os, sys, time
sys.path.insert(0, r"D:\Dwork\quickefiger\mediapipe_demo")
import run_dynamic_control as dmc
from PIL import ImageGrab

HERE = os.path.dirname(os.path.abspath(__file__))
b = dmc.WinMouseBackend(debug=True)
u = b.user32


def grab(name):
    img = ImageGrab.grab(all_screens=False)
    img.save(os.path.join(HERE, name))
    print("saved", name, img.size, flush=True)


grab("hk_0_before.png")
b.win_tab()
time.sleep(2.0)
grab("hk_1_after_win_tab.png")
# 关闭任务视图：Esc
u.keybd_event(0x1B, 0, 0, None)
u.keybd_event(0x1B, 0, dmc.WinMouseBackend.KEYEVENTF_KEYUP, None)
time.sleep(1.5)
grab("hk_2_after_esc.png")
b.win_d()
time.sleep(1.8)
grab("hk_3_after_win_d.png")
b.win_d()
time.sleep(1.5)
grab("hk_4_after_win_d_restore.png")
print("counts:", dict(b.counts), flush=True)