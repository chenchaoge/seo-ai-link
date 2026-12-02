"""
给浏览器递一次发外链密码（菜单 11）：密码只经过程序，不在屏幕、对话里出现
- 在本机 127.0.0.1 开一个一次性网址：端口由系统挑空闲的，路径是随机暗号
- 暗号对的请求拿到一次密码网址就关；没人来取，HANDOFF_SECONDS 秒后自己关
- 屏幕上只打印网址，不打印密码；AI 在浏览器工具里用 page.request 取到后直接填进密码框（用法见 references/accounts.md）
- 防别的网站借浏览器来读：Host 必须是本机地址；网页里发来的请求（带 Sec-Fetch-Site 且不是 none）一律不给
"""

import hmac
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from config import HANDOFF_SECONDS, WEB_HOST


class HandoffServer(HTTPServer):
    """一次性网址：记着密码和暗号，递出去一次就算完"""

    def __init__(self, password: str):
        super().__init__((WEB_HOST, 0), HandoffHandler)  # 端口 0 = 系统挑一个空闲端口
        self.password = password
        self.token = secrets.token_urlsafe(24)
        self.handed = False

    @property
    def url(self) -> str:
        return f"http://{WEB_HOST}:{self.server_address[1]}/{self.token}"


class HandoffHandler(BaseHTTPRequestHandler):
    """暗号、Host、来源都对才给密码，否则 404"""

    def log_message(self, format, *args):
        """不在屏幕上刷请求（请求行里有暗号）"""

    def _allowed(self) -> bool:
        server = self.server
        port = server.server_address[1]
        if self.headers.get('Host') not in {f'{WEB_HOST}:{port}', f'localhost:{port}'}:
            return False
        if self.headers.get('Sec-Fetch-Site', 'none') != 'none':
            return False
        return hmac.compare_digest(self.path.encode(), f'/{server.token}'.encode())

    def do_GET(self):
        ok = not self.server.handed and self._allowed()
        body = self.server.password.encode('utf-8') if ok else b''
        self.send_response(200 if ok else 404)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)
        if ok:
            self.server.handed = True


def hand_over(password: str) -> bool:
    """
    开一次性网址等浏览器来取密码，取走一次或到时间就关

    Returns:
        bool: 密码递出去了没有
    """
    server = HandoffServer(password)
    print(f"一次性网址（{HANDOFF_SECONDS} 秒内取一次有效）: {server.url}", flush=True)  # 后台跑时要立刻写出来，AI 才看得到
    deadline = time.monotonic() + HANDOFF_SECONDS
    try:
        while not server.handed and time.monotonic() < deadline:
            server.timeout = max(0.1, deadline - time.monotonic())
            server.handle_request()
    finally:
        server.server_close()
    return server.handed
