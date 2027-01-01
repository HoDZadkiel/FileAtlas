"""HTTP 伺服器的監聽與連線：每個 HTTP 入口（serve、api、mcp、worker 的 /metrics）都用這裡的 run。"""

from __future__ import annotations

import errno
import socket
import sys

import uvicorn
from starlette.types import ASGIApp
from uvicorn.protocols.http.h11_impl import H11Protocol

HEADER_SECONDS = 15  # 連線後多久內要送完一個請求的標頭；做完一個請求後，30 秒內要送出下一個
MAX_PER_SOURCE = 256  # 同一個來源的連線數；這台電腦（127.*）算一個來源
MAX_CONNECTIONS = 1024  # 全部的連線數，只用來拒絕其他電腦：它們占滿時，這台電腦仍連得上


def _source(client: tuple[str, int] | None) -> str:
    host = client[0] if client else ""
    return "127" if host.startswith("127.") else host


class Protocol(H11Protocol):
    """限制連線數，並關閉遲遲不送請求的連線：uvicorn 對這兩者都沒有上限，每個連線都占用記憶體。"""

    _watch = None

    def connection_made(self, transport) -> None:  # noqa: ANN001
        super().connection_made(transport)
        source = _source(self.client)
        if (sum(_source(c.client) == source for c in self.connections) > MAX_PER_SOURCE
                or source != "127" and len(self.connections) > MAX_CONNECTIONS):
            return transport.abort()
        self._last = None  # 上次檢查時已經做完的請求；None＝還沒有任何請求
        self._watch = self.loop.call_later(HEADER_SECONDS, self._check)

    def _check(self) -> None:
        waiting = self.cycle is None or self.cycle.response_complete
        if waiting and self.cycle is self._last:
            return self.transport.abort()
        self._last = self.cycle if waiting else self  # 處理中：不等於任何請求
        self._watch = self.loop.call_later(HEADER_SECONDS, self._check)

    def connection_lost(self, exc: Exception | None) -> None:
        if self._watch is not None:
            self._watch.cancel()
        super().connection_lost(exc)


def bind(host: str, port: int) -> list[socket.socket]:
    """開始監聽；埠已被使用時引發 OSError。

    Windows 預設允許兩個程式分別監聽 0.0.0.0 與 127.0.0.1 的同一個埠，本機的連線會交給後者：要求獨占，
    其中一個位址已被使用時就啟動失敗，啟動後別的程式也不能再監聽。"""
    socks: list[socket.socket] = []
    try:
        for family, kind, proto, _, addr in dict.fromkeys(socket.getaddrinfo(
                host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)):
            sock = socket.socket(family, kind, proto)
            socks.append(sock)
            if sys.platform == "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:  # 剛關閉的連線（TIME_WAIT）不算被使用
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            try:
                sock.bind(addr)
            except OSError as exc:
                if family != socket.AF_INET6 or exc.errno != errno.EADDRNOTAVAIL:
                    raise
                socks.remove(sock)  # localhost 也會解析成 ::1，但這台電腦沒有啟用 IPv6
                sock.close()
        if not socks:
            raise OSError(errno.EADDRNOTAVAIL, f"沒有可以監聽的位址：{host}")
    except OSError:
        for sock in socks:
            sock.close()
        raise
    return socks


def server(app: ASGIApp, host: str, port: int, **kwargs) -> uvicorn.Server:  # noqa: ANN003
    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, http=Protocol, **kwargs))
