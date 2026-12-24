# -*- coding: utf-8 -*-
"""QuickFinger 打包专用入口（PyInstaller --windowed 构建使用 app_entry.py）。

为什么需要独立入口：
  - PyInstaller GUI（--windowed）引导器在“模块顶层 import 阶段”遇到未捕获异常（如缺包 ImportError）时，
    会弹出模态错误消息框等待点击；无人值守（自更新后自动拉起）时进程会以 0% CPU 无限挂起，
    既无法使用，也会让自更新健康检查误判“进程仍存活”而不回滚。
  - 本入口把整个 `import run_dynamic_control`（覆盖全部顶层 import）与 `main()` 运行阶段都包进 try，
    任何异常都写入用户数据目录 last_crash.log，并立即 os._exit(1) 非零退出，绝不挂弹窗。
  - 用户直接 `python run_dynamic_control.py` 运行的开发方式不受影响。
"""
import os
import sys
import time
import traceback


def _crash_log_dir() -> str:
    override = os.environ.get("QUICKFINGER_CRASH_DIR", "").strip()
    if override:
        return override
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "QuickFinger")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")


def _write_crash_log(exc_text: str):
    try:
        log_dir = _crash_log_dir()
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "last_crash.log")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(f"QuickFinger fatal error at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"frozen={getattr(sys, 'frozen', False)} argv={sys.argv}\n")
            f.write(exc_text)
            f.write("\n")
    except Exception:
        pass


try:
    import run_dynamic_control as _app
except Exception:
    tb = traceback.format_exc()
    _write_crash_log(tb)
    try:
        if sys.stderr is not None:
            sys.stderr.write(tb)
            sys.stderr.flush()
    except Exception:
        pass
    os._exit(1)


def main():
    try:
        _app.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        os._exit(code)
    except Exception:
        tb = traceback.format_exc()
        _write_crash_log(tb)
        try:
            if sys.stderr is not None:
                sys.stderr.write(tb)
                sys.stderr.flush()
        except Exception:
            pass
        os._exit(1)
    # 正常返回兜底退出（run() 内部成功路径本身也会 os._exit(0)）
    os._exit(0)


if __name__ == "__main__":
    main()
