#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
تست‌های سریع و آفلاین برای منطق اصلی (بدون نیاز به تلگرام/روبیکا).

اجرا:
    pip install telethon aiohttp pytest
    pytest -q

این تست‌ها فقط «پاک‌سازی متن»، «امضا»، «UTF-16» و «تبدیل فرمت» را بررسی می‌کنند.
"""

import sys
from pathlib import Path

from telethon.tl import types

sys.path.insert(0, str(Path(__file__).resolve().parent))

import telegram_to_rubika as app  # noqa: E402


# ---------------------------------------------------------------------------
# UTF-16 helpers
# ---------------------------------------------------------------------------

def test_u16_len_counts_emoji_as_two():
    assert app.u16_len("abc") == 3
    assert app.u16_len("🚩") == 2
    assert app.u16_len("سلام") == 4
    # ایموجی + متن فارسی
    assert app.u16_len("الف🚩ب") == 3 + 2 + 1


def test_char_index_from_u16_handles_emoji():
    text = "الف🚩ب"
    assert app.char_index_from_u16(text, 0) == 0
    assert app.char_index_from_u16(text, 3) == 3
    assert app.char_index_from_u16(text, 5) == 4
    assert app.char_index_from_u16(text, 999) == len(text)


def test_substring_u16():
    text = "A🚩B"
    assert app.substring_u16(text, 0, 1) == "A"
    assert app.substring_u16(text, 1, 2) == "🚩"
    assert app.substring_u16(text, 3, 1) == "B"


# ---------------------------------------------------------------------------
# پاک‌سازی فوتر
# ---------------------------------------------------------------------------

def test_clean_removes_everything_from_marker():
    text = "خبر مهم امروز\nخط دوم   \n🚩 نهضت سواد رسانه‌ای کانال ما\n@source"
    cleaned, ents = app.clean_caption(text, [])
    assert cleaned == "خبر مهم امروز\nخط دوم"
    assert ents == []


def test_clean_ignores_flag_used_mid_text():
    """🚩 وسط متن (بدون «نهضت») نباید باعث حذف متن شود."""
    text = "🚩 نکته مهم: این خبر را از دست ندهید\nخط دوم"
    cleaned, _ = app.clean_caption(text, [])
    assert cleaned == text


def test_clean_accepts_zwnj_and_spaces_after_flag():
    for marker in ("🚩 نهضت", "🚩نهضت", "🚩\u200cنهضت", "🚩\u200f نهضت", "🚩   \nنهضت"):
        text = "خبر\n" + marker + " بقیه فوتر"
        cleaned, _ = app.clean_caption(text, [])
        assert cleaned == "خبر", f"pattern failed for {marker!r}"


def test_clean_only_footer_becomes_empty():
    text = "🚩 نهضت سواد رسانه‌ای\n🆔 @source"
    cleaned, ents = app.clean_caption(text, [])
    assert cleaned == ""
    assert ents == []


def test_clean_without_marker_keeps_text():
    text = "متن بدون فوتر"
    cleaned, ents = app.clean_caption(text, [])
    assert cleaned == text


def test_clean_keeps_a_lone_flag():
    """یک 🚩 تنها (مثل «خبر مهم 🚩») نباید چیزی را حذف کند."""
    text = "خبر مهم 🚩"
    cleaned, _ = app.clean_caption(text, [])
    assert cleaned == text


def test_clean_keeps_only_entities_before_cut():
    # "سلام دنیا"  →  سلام = offset 0, len 4 ; دنیا = offset 5, len 4
    text = "سلام دنیا 🚩 نهضت فوتر"
    bold_first = types.MessageEntityBold(offset=0, length=4)
    italic_second = types.MessageEntityItalic(offset=5, length=4)
    # این Entity روی خودِ «🚩» است → باید حذف شود
    strike_marker = types.MessageEntityStrike(offset=10, length=2)

    cleaned, ents = app.clean_caption(text, [bold_first, italic_second, strike_marker])
    assert cleaned == "سلام دنیا"
    assert ents == [bold_first, italic_second]


def test_clean_entity_offsets_are_utf16_not_python():
    # ایموجی اول متن باعث می‌شود ایندکس پایتون و UTF-16 یکی نباشند
    text = "🎉 خبر\n🚩 نهضت فوتر"
    # «خبر» در UTF-16 از offset 3 شروع می‌شود (🎉=2 + فاصله=1)
    entity = types.MessageEntityBold(offset=3, length=3)
    cleaned, ents = app.clean_caption(text, [entity])
    assert cleaned == "🎉 خبر"
    assert ents == [entity]


def test_clean_trims_trailing_whitespace_before_marker():
    text = "خط اول\n\n\n🚩 نهضت"
    cleaned, _ = app.clean_caption(text, [])
    assert cleaned == "خط اول"


def test_clean_clamps_entity_instead_of_dropping_it():
    """
    بولد روی «متن\n» که انتهایش با rstrip حذف می‌شود باید «کوتاه» شود، نه حذف.
    """
    text = "متن مهم\n\n\n🚩 نهضت"
    bold = types.MessageEntityBold(offset=0, length=8)  # «متن مهم» + ۱ خط جدید
    cleaned, ents = app.clean_caption(text, [bold])
    assert cleaned == "متن مهم"
    assert len(ents) == 1
    assert ents[0].length == len("متن مهم")  # کوتاه شده، حذف نشده


def test_clamp_entities_drops_out_of_range_only():
    text = "کوتاه"
    entities = [
        types.MessageEntityBold(offset=0, length=3),   # معتبر
        types.MessageEntityItalic(offset=99, length=3),  # خارج از متن
    ]
    kept = app.clamp_entities(text, entities)
    assert kept == [entities[0]]


# ---------------------------------------------------------------------------
# امضا
# ---------------------------------------------------------------------------

def test_signature_appended_after_blank_line():
    result = app.with_signature("متن خبر")
    assert result.startswith("متن خبر\n\n")
    assert result.endswith(app.SIGNATURE)


def test_signature_only_when_empty():
    assert app.with_signature("") == app.SIGNATURE
    assert app.with_signature("   \n ") == app.SIGNATURE


def test_signature_exact_content():
    assert app.SIGNATURE == (
        "با ما همراه باشید ...\n"
        "\n"
        "📖 نهضت سواد رسانه ای انقلاب اسلامی (نسرا) استان اصفهان\n"
        "🆔 @nasra_esfahan"
    )
    # خط 📖 و خط 🆔 باید پشت‌سرهم باشند (بدون خط خالی بین‌شان)
    assert "استان اصفهان\n\n🆔" not in app.SIGNATURE


def test_caption_for_group_picks_text_from_album_member():
    class FakeMsg:
        def __init__(self, raw_text, entities=None):
            self.raw_text = raw_text
            self.entities = entities or []

    group = [FakeMsg(""), FakeMsg("", []), FakeMsg("کپشن آلبوم\n🚩 نهضت فوتر")]
    caption = app.caption_for_group(group)
    assert caption.text == "کپشن آلبوم\n\n" + app.SIGNATURE


def test_caption_for_group_without_text_is_signature_only():
    class FakeMsg:
        raw_text = ""
        entities = []

    caption = app.caption_for_group([FakeMsg()])
    assert caption.text == app.SIGNATURE


# ---------------------------------------------------------------------------
# شکستن متن‌های طولانی
# ---------------------------------------------------------------------------

def test_split_short_text_is_untouched():
    assert app.split_text_with_entities("متن", [], 100) == [("متن", [])]


def test_split_long_text_under_limit():
    text = "کلمه " * 200
    chunks = app.split_text_with_entities(text, [], 100)
    assert len(chunks) > 1
    for chunk, _ in chunks:
        assert app.u16_len(chunk) <= 100
    assert "".join(c for c, _ in chunks) == text


def test_split_with_trailing_signature_keeps_it():
    text = "خبر " * 100 + "\n\n" + app.SIGNATURE
    chunks = app.split_text_with_entities(text, [], 120)
    joined = "".join(c for c, _ in chunks)
    assert joined == text
    assert app.SIGNATURE in joined


# ---------------------------------------------------------------------------
# تبدیل فرمت تلگرام → متادیتای روبیکا
# ---------------------------------------------------------------------------

def test_metadata_bold_and_link():
    text = "سلام دنیا"
    entities = [
        types.MessageEntityBold(offset=0, length=4),
        types.MessageEntityTextUrl(offset=5, length=4, url="https://example.com"),
    ]
    metadata = app.entities_to_rubika_metadata(text, entities)
    assert metadata == {
        "meta_data_parts": [
            {"type": "Bold", "from_index": 0, "length": 4},
            {"type": "Link", "from_index": 5, "length": 4, "link_url": "https://example.com"},
        ]
    }


def test_metadata_hashtag_stays_plain():
    text = "#خبر مهم"
    entities = [types.MessageEntityHashtag(offset=0, length=5)]
    assert app.entities_to_rubika_metadata(text, entities) is None


def test_metadata_utf16_offsets():
    text = "🎉 خبر"
    entities = [types.MessageEntityBold(offset=3, length=3)]
    metadata = app.entities_to_rubika_metadata(text, entities)
    assert metadata["meta_data_parts"][0]["from_index"] == 3


def test_metadata_drops_invalid_entities():
    text = "کوتاه"
    entities = [types.MessageEntityBold(offset=0, length=99)]
    assert app.entities_to_rubika_metadata(text, entities) is None


def test_metadata_respects_part_limit():
    text = "a" * 200
    entities = [types.MessageEntityBold(offset=i, length=1) for i in range(50)]
    metadata = app.entities_to_rubika_metadata(text, entities)
    assert len(metadata["meta_data_parts"]) == app.RB_METADATA_MAX_PARTS


# ---------------------------------------------------------------------------
# تشخیص نوع محتوا
# ---------------------------------------------------------------------------

class FakeMedia:
    pass


def make_doc(*attributes):
    return types.MessageMediaDocument(document=types.Document(
        id=1, access_hash=1, file_reference=b"", date=None,
        mime_type="audio/ogg", size=100, dc_id=2, attributes=list(attributes),
    ))


class FakeMessage:
    def __init__(self, media=None, action=None, grouped_id=None, msg_id=1):
        self.media = media
        self.action = action
        self.grouped_id = grouped_id
        self.id = msg_id


def test_classify_text():
    assert app.classify_message(FakeMessage()) == app.KIND_TEXT


def test_classify_voice():
    media = make_doc(types.DocumentAttributeAudio(duration=3, voice=True))
    assert app.classify_message(FakeMessage(media)) == app.KIND_VOICE


def test_classify_audio():
    media = make_doc(types.DocumentAttributeAudio(duration=200, title="t", performer="p"))
    assert app.classify_message(FakeMessage(media)) == app.KIND_AUDIO


def test_classify_video_and_note():
    video = make_doc(types.DocumentAttributeVideo(duration=10, w=1, h=1))
    note = make_doc(types.DocumentAttributeVideo(duration=10, w=1, h=1, round_message=True))
    assert app.classify_message(FakeMessage(video)) == app.KIND_VIDEO
    assert app.classify_message(FakeMessage(note)) == app.KIND_VIDEO_NOTE


def test_classify_animation_and_sticker():
    gif = make_doc(types.DocumentAttributeAnimated())
    sticker = make_doc(types.DocumentAttributeSticker(
        alt="", stickerset=types.InputStickerSetEmpty()))
    assert app.classify_message(FakeMessage(gif)) == app.KIND_ANIMATION
    assert app.classify_message(FakeMessage(sticker)) == app.KIND_STICKER


def test_classify_document_and_poll():
    doc = make_doc(types.DocumentAttributeFilename(file_name="a.pdf"))
    assert app.classify_message(FakeMessage(doc)) == app.KIND_DOCUMENT

    poll = types.MessageMediaPoll(
        poll=types.Poll(id=1, question="?", answers=[], closed=False, hash=0),
        results=types.PollResults(results=[]),
    )
    assert app.classify_message(FakeMessage(poll)) == "unsupported:poll"


# ---------------------------------------------------------------------------
# گروه‌بندی آلبوم
# ---------------------------------------------------------------------------

def test_group_messages_builds_albums_in_order():
    msgs = [
        FakeMessage(grouped_id=77, msg_id=1),
        FakeMessage(grouped_id=77, msg_id=2),
        FakeMessage(grouped_id=None, msg_id=3),
        FakeMessage(grouped_id=88, msg_id=4),
        FakeMessage(grouped_id=88, msg_id=5),
    ]
    groups = app.group_messages(msgs)
    assert [len(g) for g in groups] == [2, 1, 2]


def test_drop_incomplete_tail_keeps_fresh_album():
    from datetime import datetime, timezone

    fresh = FakeMessage(grouped_id=9, msg_id=5)
    fresh.date = datetime.now(timezone.utc)
    groups = app.drop_incomplete_tail([[fresh]])
    assert groups == []


def test_normalize_telegram_channel_forms():
    assert app.normalize_telegram_channel("@nasra_esfahan") == "@nasra_esfahan"
    assert app.normalize_telegram_channel("nasra_esfahan") == "@nasra_esfahan"
    assert app.normalize_telegram_channel("https://t.me/nasra_esfahan") == "@nasra_esfahan"
    assert app.normalize_telegram_channel("t.me/nasra_esfahan/") == "@nasra_esfahan"
    assert app.normalize_telegram_channel("-1001234567890") == -1001234567890
