"""统一日志配置。

提供 get_logger(name) 获取带标准格式的 logger。
- 输出到 stdout（配合 systemd/journalctl 收集）；
- 级别可通过环境变量 LOG_LEVEL 控制，默认 INFO。
"""
import logging
import os

_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_configured = False


def _configure_root():
    global _configured
    if _configured:
        return
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format=_FORMAT)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    _configure_root()
    return logging.getLogger(name)
