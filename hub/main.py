#!/usr/bin/python3
"""Entry point for AI Account Hub (native desktop shell or headless loopback server)."""

from __future__ import annotations

import argparse
import os
import signal
import sys

from .server import HubController, HubHTTPServer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI 账号中枢 · 多平台 AI 账号与调度桌面管理软件")
    parser.add_argument("--minimized", action="store_true", help="启动后最小化到系统托盘")
    parser.add_argument("--headless", action="store_true", help="仅运行本机回环 HTTP 服务（无图形窗口，用于测试或检查）")
    parser.add_argument("--port", type=int, default=0, help="指定回环监听端口（默认随机空闲端口）")
    args = parser.parse_args(argv)

    os.umask(0o077)

    if args.headless:
        controller = HubController()
        controller.start_polling()
        port = args.port or 47890
        server = HubHTTPServer(("127.0.0.1", port), controller)
        bound = server.server_address[1]
        print(f"http://127.0.0.1:{bound}", flush=True)

        def _stop(_sig: int, _frame: object) -> None:
            controller.stop_polling()
            server.shutdown()

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        try:
            server.serve_forever()
        finally:
            controller.stop_polling()
            server.server_close()
        return 0

    from .desktop import run_desktop

    return run_desktop(start_minimized=args.minimized, port=args.port)


if __name__ == "__main__":
    raise SystemExit(main())
