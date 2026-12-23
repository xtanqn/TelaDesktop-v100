"""PyInstaller entry point."""

import os
import tempfile
import traceback

from app.main import main

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        # 窗口版没有控制台：把未捕获异常落到临时文件，便于诊断启动失败。
        try:
            crash_path = os.path.join(tempfile.gettempdir(), "TelaDesktop-crash.log")
            with open(crash_path, "w", encoding="utf-8") as crash:
                traceback.print_exc(file=crash)
        except Exception:
            pass
        raise
