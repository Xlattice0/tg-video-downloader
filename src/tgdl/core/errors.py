"""面向用户的错误与中文解释。"""

from __future__ import annotations

import asyncio

from telethon import errors as te

CONNECT_HINT = (
    "连接 Telegram 失败或超时。国内网络通常需要先打开能访问 Telegram 的 VPN，"
    "或在「设置 → 网络代理」里填写本地代理（Clash 常见 127.0.0.1:7891 / 7890，v2rayN 常见 10808）。"
)


class UserFacingError(Exception):
    """已经是中文、可以直接给用户看的错误。"""


class NeedPasswordError(Exception):
    """登录需要两步验证密码。"""


class StopRequested(Exception):
    """用户暂停/取消。"""


def explain(exc: BaseException) -> str:
    if isinstance(exc, UserFacingError):
        return str(exc)
    if isinstance(exc, (NeedPasswordError, te.SessionPasswordNeededError)):
        return "该账号开启了两步验证，请输入云密码。"
    if isinstance(exc, te.FloodWaitError):
        return f"请求过于频繁，Telegram 要求等待 {int(getattr(exc, 'seconds', 0) or 0)} 秒。"
    if isinstance(exc, te.PasswordHashInvalidError):
        return "两步验证密码不正确。"
    if isinstance(exc, te.PhoneCodeInvalidError):
        return "验证码不正确。"
    if isinstance(exc, te.PhoneCodeExpiredError):
        return "验证码已过期，请重新发送。"
    if isinstance(exc, te.PhoneNumberInvalidError):
        return "手机号无效，请带上国际区号（例如 +86）。"
    if isinstance(exc, te.PhoneNumberBannedError):
        return "该手机号已被 Telegram 限制登录。"
    if isinstance(exc, te.ApiIdInvalidError):
        return "当前 API 凭据无效，可切换其他内置预设，或到 my.telegram.org 核对自定义 api_id / api_hash。"
    if isinstance(exc, (te.SessionRevokedError, te.AuthKeyUnregisteredError, te.SessionExpiredError)):
        return "登录已失效（会话被撤销或过期），请重新登录。"
    if isinstance(exc, (te.ChannelPrivateError, te.ChatAdminRequiredError)):
        return "当前账号无权访问该对话（未加入，或频道限制了查看）。"
    if isinstance(exc, (te.UsernameNotOccupiedError, te.UsernameInvalidError)):
        return "找不到该用户名，请检查链接。"
    if isinstance(exc, (te.PeerIdInvalidError, te.ChatIdInvalidError, te.ChannelInvalidError, te.MessageIdInvalidError)):
        return "对话或消息无效，可能已被删除，或当前账号不在该对话中。"
    if isinstance(exc, te.FileReferenceExpiredError):
        return "文件引用已过期，请重试。"
    if isinstance(exc, PermissionError):
        return "没有写入权限，请更换保存目录。"
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
        return CONNECT_HINT
    if isinstance(exc, OSError):
        winerr = getattr(exc, "winerror", None)
        if exc.errno == 28 or winerr in (112, 39):
            return "磁盘空间不足，请清理空间或更换保存目录。"
        if winerr in (10060, 10061, 10065, 10051, 10053, 10054) or exc.errno in (110, 111, 113, 101, 104):
            return CONNECT_HINT
        return f"文件读写失败：{exc}"
    if isinstance(exc, ValueError) and "input entity" in str(exc).lower():
        return "无法识别该对话。请先在官方 Telegram 中打开一次该频道/群组，再回来下载。"
    if isinstance(exc, te.RPCError):
        return f"Telegram 返回错误：{exc.__class__.__name__}"
    msg = str(exc).strip() or exc.__class__.__name__
    return f"操作失败：{msg[:240]}"


def is_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, te.RPCError):
        return isinstance(exc, te.ServerError) or "Timeout" in exc.__class__.__name__ or "TimedOut" in exc.__class__.__name__
    if isinstance(exc, OSError) and not isinstance(exc, (PermissionError, FileNotFoundError)):
        winerr = getattr(exc, "winerror", None)
        return not (exc.errno == 28 or winerr in (112, 39))
    return False
