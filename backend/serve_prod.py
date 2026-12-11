"""生产启动入口（任务计划程序 FQT_Web_Server 调用）：默认仅本机 127.0.0.1:8000 纯 API 模式，统一由驾驶舱 :8200 代理。

与 run.py（开发态 127.0.0.1 + reload）并存但同端口不可同时起——开发调试先停任务：
  MSYS_NO_PATHCONV=1 schtasks /end /tn FQT_Web_Server
环境变量覆盖（调试旧独立前端时可显式指定）：
  FQT_HOST=0.0.0.0 FQT_API_ONLY=0 python serve_prod.py
访问日志落 data/logs/access.log（滚动 2MB×3）：排障时可立刻判断请求是否到达服务器。
"""
import logging
import logging.handlers
import os
from pathlib import Path

import uvicorn

LOG_DIR = Path(__file__).resolve().parents[1] / "data" / "logs"
LOG_DIR.mkdir(exist_ok=True)
_handler = logging.handlers.RotatingFileHandler(
    LOG_DIR / "access.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
_acc = logging.getLogger("uvicorn.access")
_acc.setLevel(logging.INFO)  # log_config=None 时不再由 dictConfig 设级别，须自设（否则继承 root WARNING，INFO 全被滤掉）
_acc.handlers = [_handler]
_acc.propagate = False

if __name__ == "__main__":
    os.environ.setdefault("FQT_API_ONLY", "1")
    host = os.environ.get("FQT_HOST", "127.0.0.1")
    uvicorn.run("app.main:app", host=host, port=8000, reload=False,
               access_log=True, log_config=None)  # log_config=None：不覆盖上面的 access 落盘 handler
