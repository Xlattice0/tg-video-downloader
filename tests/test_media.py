"""媒体分类、清晰度匹配、文件命名模板与路径防冲突测试。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from telethon.tl.types import (
    DocumentAttributeFilename,
    DocumentAttributeSticker,
    DocumentAttributeVideo,
    MessageMediaDocument,
    MessageMediaWebPage,
)

from tgdl.core import media as M


def _fake_doc(doc_id: int, w: int, h: int, size: int, dur: int = 45, fname: str = "clip.mp4",
              mime: str = "video/mp4", round_msg: bool = False, extra_attrs=()):
    attrs = [DocumentAttributeVideo(duration=dur, w=w, h=h, round_message=round_msg)]
    if fname:
        attrs.append(DocumentAttributeFilename(file_name=fname))
    attrs.extend(extra_attrs)
    return SimpleNamespace(id=doc_id, mime_type=mime, size=size, attributes=attrs, thumbs=[])


def test_classify_multi_quality_and_pick() -> None:
    d1080 = _fake_doc(101, 1920, 1080, 50_000_000)
    d720 = _fake_doc(102, 1280, 720, 22_000_000)
    d360 = _fake_doc(103, 640, 358, 8_000_000)  # 非标 358 应吸附为 360p
    media = MessageMediaDocument(document=d1080, alt_documents=[d720, d360])
    msg = SimpleNamespace(id=55, chat_id=-100999, peer_id=None, date=datetime(2026, 5, 1, tzinfo=timezone.utc),
                          message="测试多清晰度视频\n第二行", media=media, grouped_id=None)

    info = M.classify(msg)
    assert info is not None and info.downloadable
    assert [q.label for q in info.qualities] == ["1080p", "720p", "360p"]
    assert info.doc_ids == {101, 102, 103}
    assert info.title == "测试多清晰度视频"

    assert M.pick_quality(info.qualities, "highest").doc_id == 101
    assert M.pick_quality(info.qualities, "720").doc_id == 102
    # 请求 480p 但只有 1080/720/360 时，向下取不超过偏好的最高档 360p
    assert M.pick_quality(info.qualities, "480").doc_id == 103


def test_stickers_and_web_embeds() -> None:
    sticker_doc = _fake_doc(201, 512, 512, 10000, mime="video/webm",
                            extra_attrs=[DocumentAttributeSticker(alt="😀", stickerset=None)])
    msg_sticker = SimpleNamespace(id=1, chat_id=1, peer_id=None, date=None, message="",
                                  media=SimpleNamespace(document=sticker_doc, alt_documents=[]))
    assert M.classify(msg_sticker) is None

    web = SimpleNamespace(type="video", embed_type="iframe", embed_url="https://www.youtube.com/embed/xyz", document=None)
    msg_web = SimpleNamespace(id=2, chat_id=1, peer_id=None, date=None, message="外链",
                              media=MessageMediaWebPage(webpage=web))
    # MessageMediaWebPage 可能对非 TLObject webpage 抛类型限制，兼容两种构造
    info = M.classify(msg_web)
    assert info is not None
    assert info.kind == "webpage"
    assert not info.downloadable
    assert "youtube.com" in info.note


def test_render_name_and_unique_path(tmp_path: Path) -> None:
    dt = datetime(2026, 6, 15, 9, 5, tzinfo=timezone.utc)
    name = M.render_name(
        "{date}_{chat}_{msg_id}_{name}_{quality}",
        chat='频道: <测试>|"非法字符"',
        message_id=888,
        date=dt,
        filename="my/video?.mp4",
        caption="备用文案",
        quality="1080p",
        doc_id=555,
        ext=".mp4",
    )
    assert name.endswith("_1080p.mp4")
    assert all(ch not in name for ch in '<>:"/\\|?*')

    p1 = M.unique_path(tmp_path, "video.mp4")
    p1.write_bytes(b"1")
    # 存在 .part 时也必须避让
    (tmp_path / "video_2.mp4.part").write_bytes(b"partial")
    p3 = M.unique_path(tmp_path, "video.mp4")
    assert p3.name == "video_3.mp4"
