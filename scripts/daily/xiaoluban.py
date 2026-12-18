import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from notification_channels import XIAOLUBAN
from notification_message import render

session = Path(sys.argv[1])
token = os.environ.get("UCM_XIAOLUBAN_TOKEN", "").strip()
receiver = os.environ.get("UCM_XIAOLUBAN_RECEIVER", "").strip()
if not token or not receiver:
    raise SystemExit("未配置小鲁班 Token 或接收人")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

request = urllib.request.Request(
    XIAOLUBAN,
    data=json.dumps({"content": render(session, sys.argv[2]), "receiver": receiver, "auth": token},
                    ensure_ascii=False).encode("utf-8"),
    headers={"Content-Type": "application/json; charset=utf-8"},
    method="POST",
)
try:
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        status = response.status
        body = response.read(65536)
except urllib.error.HTTPError as error:
    raise SystemExit(f"小鲁班 HTTP 请求失败：{error.code}") from None
except (OSError, urllib.error.URLError):
    raise SystemExit("小鲁班连接失败或超时") from None

try:
    reply = json.loads(body)
except ValueError:
    reply = None
if not isinstance(reply, dict) or reply.get("success") is not True:
    raise SystemExit(f"HTTP {status}，响应未明确确认发送成功")
print(f"HTTP {status}，小鲁班接口确认发送成功")
