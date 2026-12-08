"""Telegram 链接解析与批量提取测试。"""

from __future__ import annotations

import pytest

from tgdl.core.errors import UserFacingError
from tgdl.core.links import find_links, looks_like_post_link, parse_link


def test_parse_public_links() -> None:
    p = parse_link("https://t.me/durov/256")
    assert p.entity == "durov"
    assert p.message_id == 256
    assert p.comment_id is None
    assert not p.single

    p2 = parse_link("t.me/s/my_channel_01/999?comment=1234&single")
    assert p2.entity == "my_channel_01"
    assert p2.message_id == 999
    assert p2.comment_id == 1234
    assert p2.single


def test_parse_private_and_topic_links() -> None:
    p = parse_link("https://t.me/c/2675509620/6815")
    assert p.entity == -1002675509620
    assert p.message_id == 6815

    # 论坛带 topic ID 的三段式链接：/c/<channel>/<topic>/<msg_id>
    p_topic = parse_link("https://t.me/c/2675509620/12/6815")
    assert p_topic.entity == -1002675509620
    assert p_topic.message_id == 6815


def test_parse_tg_protocol() -> None:
    p = parse_link("tg://privatepost?channel=1234567&post=88&comment=99")
    assert p.entity == -1001234567
    assert p.message_id == 88
    assert p.comment_id == 99

    p2 = parse_link("tg://resolve?domain=telegram&post=42")
    assert p2.entity == "telegram"
    assert p2.message_id == 42


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "https://example.com/durov/12",
        "https://t.me/+AbCdEfGhIjK",
        "https://t.me/joinchat/AbCdEf",
        "https://t.me/durov",
        "https://t.me/c/12345",
    ],
)
def test_invalid_links_rejected(bad: str) -> None:
    with pytest.raises(UserFacingError):
        parse_link(bad)
    assert not looks_like_post_link(bad)


def test_find_links_from_mixed_chinese_text() -> None:
    raw = "看看这个视频 https://t.me/c/123456/789，还有公开的 t.me/telegram/100。邀请 t.me/+invite 忽略；重复 https://t.me/c/123456/789"
    found = find_links(raw)
    valid = [u for u in found if looks_like_post_link(u)]
    assert valid == ["https://t.me/c/123456/789", "t.me/telegram/100"]
