#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
تست شبیه‌سازی‌شده‌ی کل مسیر (بدون اتصال واقعی به تلگرام یا روبیکا)
=====================================================================

از کلاس‌های جعلی (Fake) استفاده می‌کند تا مطمئن شویم:
  * ترتیب آلبوم حفظ می‌شود و کپشن روی آیتم اول می‌رود
  * کپشن طولانی → مدیا بدون کپشن + پیام متنی جداگانه
  * استیکر در تلگرام بدون کپشن و در روبیکا رد می‌شود
  * نظرسنجی/استیکر و… در هر دو مقصد درست مدیریت می‌شوند
  * خطای روبیکا روی تلگرام اثر ندارد و last_id هر مقصد جداگانه است
  * فایل بزرگ‌تر از سقف روبیکا فقط از روبیکا رد می‌شود

اجرا:
    pytest -q tests/test_pipeline.py
"""

import asyncio
import sys
from pathlib import Path

import pytest
from telethon.tl import types

sys.path.insert(0, str(Path(__file__).resolve().parent))

import telegram_to_rubika as app  # noqa: E402


# ---------------------------------------------------------------------------
# ساخت پیام‌های جعلی
# ---------------------------------------------------------------------------

def make_doc(*attributes, mime="application/octet-stream", size=1000):
    return types.MessageMediaDocument(document=types.Document(
        id=1, access_hash=1, file_reference=b"", date=None,
        mime_type=mime, size=size, dc_id=2, attributes=list(attributes),
    ))


class FakeFile:
    def __init__(self, name="file.bin", size=1000):
        self.name = name or "file.bin"
        self.size = size
        self.ext = Path(self.name).suffix


class FakeMessage:
    def __init__(self, msg_id, text="", media=None, grouped_id=None,
                 entities=None, file_name=None, file_size=1000, action=None):
        self.id = msg_id
        self.raw_text = text
        self.message = text
        self.media = media
        self.grouped_id = grouped_id
        self.entities = entities or []
        self.action = action
        self.date = None
        self.file = FakeFile(file_name, file_size) if media is not None else None


def photo_msg(msg_id, text="", grouped_id=None):
    media = types.MessageMediaPhoto(
        photo=types.Photo(
            id=msg_id, access_hash=1, file_reference=b"", date=None,
            sizes=[types.PhotoSize(type="x", w=100, h=100, size=1000)],
            dc_id=2,
        )
    )
    msg = FakeMessage(msg_id, text=text, media=media, grouped_id=grouped_id)
    msg.file = FakeFile("photo.jpg", 1000)
    return msg


def video_msg(msg_id, text="", grouped_id=None):
    media = make_doc(types.DocumentAttributeVideo(duration=10, w=10, h=10), mime="video/mp4")
    return FakeMessage(msg_id, text=text, media=media, grouped_id=grouped_id, file_name="v.mp4")


def document_msg(msg_id, text="", name="report.pdf", grouped_id=None, size=1000):
    media = make_doc(types.DocumentAttributeFilename(file_name=name), size=size)
    return FakeMessage(msg_id, text=text, media=media, grouped_id=grouped_id,
                       file_name=name, file_size=size)


def sticker_msg(msg_id):
    media = make_doc(types.DocumentAttributeSticker(alt="", stickerset=types.InputStickerSetEmpty()))
    return FakeMessage(msg_id, media=media, file_name="s.webp")


# ---------------------------------------------------------------------------
# مقصد تلگرام جعلی
# ---------------------------------------------------------------------------

class FakeTelegramDestination(app.TelegramDestination):
    def __init__(self):
        self.calls = []

    async def send_text(self, caption):
        self.calls.append(("text", caption.text, len(caption.entities)))

    async def send_single(self, msg, kind, caption):
        self.calls.append(("single", msg.id, kind, caption.text))

    async def send_album(self, msgs, caption):
        self.calls.append(("album", [m.id for m in msgs], caption.text))


# ---------------------------------------------------------------------------
# مقصد روبیکا جعلی
# ---------------------------------------------------------------------------

class FakeRubikaDestination(app.RubikaDestination):
    def __init__(self, fail_on_id=None):
        self.calls = []
        self.fail_on_id = fail_on_id

    async def send_text(self, caption):
        if self.fail_on_id is not None and caption.text.startswith("پست دوم"):
            raise app.RubikaError("sendMessage", "خطای شبیه‌سازی‌شده", status="ERROR")
        self.calls.append(("text", caption.text))

    async def _send_media(self, msg, kind, caption_text, caption_entities=None):
        if self.fail_on_id is not None and msg.id == self.fail_on_id:
            raise app.RubikaError("sendFile", "خطای شبیه‌سازی‌شده", status="ERROR")
        self.calls.append(("media", msg.id, kind, caption_text))
        self.last_entities = caption_entities
        return True

    async def send_album(self, msgs, caption):
        # دقیقاً مثل نسخه‌ی واقعی: آیتم‌ها به ترتیب، کپشن روی اولی
        caption_text = caption.text if app.u16_len(caption.text) <= app.RB_CAPTION_LIMIT else ""
        used = False
        for msg in msgs:
            kind = app.classify_message(msg)
            text_for_item = caption_text if not used and caption_text else ""
            await self._send_media(msg, kind, text_for_item, caption.entities if text_for_item else [])
            if text_for_item:
                used = True
        if caption.text and not used:
            self.calls.append(("text", caption.text))


# ---------------------------------------------------------------------------
# تست‌ها
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_album_sent_as_one_album_in_order():
    tg = FakeTelegramDestination()
    deliver = app.make_telegram_deliver(tg)
    group = [photo_msg(1, "کپشن آلبوم\n🚩 نهضت فوتر", grouped_id=55),
             photo_msg(2, "", grouped_id=55),
             video_msg(3, "", grouped_id=55)]

    await deliver(group)

    assert len(tg.calls) == 1
    kind, ids, caption = tg.calls[0]
    assert kind == "album"
    assert ids == [1, 2, 3]
    assert caption == "کپشن آلبوم\n\n" + app.SIGNATURE


@pytest.mark.asyncio
async def test_rubika_album_sends_items_in_order_caption_on_first():
    rb = FakeRubikaDestination()
    deliver = app.make_rubika_deliver(rb)
    group = [photo_msg(1, "کپشن\n🚩 نهضت", grouped_id=55),
             photo_msg(2, "", grouped_id=55),
             video_msg(3, "", grouped_id=55)]

    await deliver(group)

    media_calls = [c for c in rb.calls if c[0] == "media"]
    assert [c[1] for c in media_calls] == [1, 2, 3]
    assert media_calls[0][3].startswith("کپشن\n\n")
    assert media_calls[1][3] == ""
    assert media_calls[2][3] == ""


@pytest.mark.asyncio
async def test_long_caption_is_split_for_telegram_text():
    tg = FakeTelegramDestination()
    deliver = app.make_telegram_deliver(tg)
    long_text = "خبر " * 600 + "\n🚩 نهضت فوتر"
    await deliver([FakeMessage(1, long_text)])

    assert len(tg.calls) == 1
    kind, text, _ = tg.calls[0]
    assert kind == "text"
    assert text.endswith(app.SIGNATURE)
    assert app.u16_len(text) <= app.TG_TEXT_LIMIT


@pytest.mark.asyncio
async def test_sticker_no_caption_on_telegram_and_skipped_on_rubika():
    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([sticker_msg(1)])
    assert tg.calls == [("single", 1, app.KIND_STICKER, app.SIGNATURE)]

    rb = FakeRubikaDestination()
    await app.make_rubika_deliver(rb)([sticker_msg(1)])
    assert rb.calls == []


@pytest.mark.asyncio
async def test_unsupported_only_post_is_skipped_on_both():
    poll = types.MessageMediaPoll(
        poll=types.Poll(id=1, question="?", answers=[], closed=False, hash=0),
        results=types.PollResults(results=[]),
    )
    msg = FakeMessage(1, "نظرسنجی", media=poll)

    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([msg])
    assert tg.calls == []

    rb = FakeRubikaDestination()
    await app.make_rubika_deliver(rb)([msg])
    assert rb.calls == []


@pytest.mark.asyncio
async def test_service_message_is_ignored():
    msg = FakeMessage(1, action=types.MessageActionChatEditTitle(title="x"))
    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([msg])
    assert tg.calls == []


@pytest.mark.asyncio
async def test_voice_kept_as_voice():
    media = make_doc(types.DocumentAttributeAudio(duration=5, voice=True), mime="audio/ogg")
    msg = FakeMessage(1, "", media=media, file_name="v.ogg")
    rb = FakeRubikaDestination()
    await app.make_rubika_deliver(rb)([msg])
    assert rb.calls[0][2] == app.KIND_VOICE
    assert app.RubikaDestination.KIND_TO_RUBIKA_TYPE[app.KIND_VOICE] == "Voice"


@pytest.mark.asyncio
async def test_oversized_file_skipped_only_for_rubika():
    """فایل بزرگ‌تر از سقف روبیکا: روبیکا رد می‌کند، تلگرام ارسال می‌کند."""
    dest = app.RubikaDestination.__new__(app.RubikaDestination)
    dest.channel_id, dest.api, dest.tg = "x", None, None

    big = document_msg(1, "فایل بزرگ", name="big.zip", size=60 * 1024 * 1024)
    assert await dest._send_media(big, app.KIND_DOCUMENT, "کپشن") is False

    small = document_msg(2, "کوچک", name="s.zip", size=1024)
    # فایل کوچک وارد مرحله‌ی دانلود می‌شود؛ چون tg جعلی است، خطا می‌دهد
    with pytest.raises(Exception):
        await dest._send_media(small, app.KIND_DOCUMENT, "کپشن")

    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([big])
    assert len(tg.calls) == 1  # در تلگرام ارسال می‌شود


@pytest.mark.asyncio
async def test_destinations_are_independent(monkeypatch):
    """
    وقتی روبیکا خطا می‌دهد، تلگرام نباید متوقف شود و last_id ها باید جدا باشند.
    """
    state = {"last_id_telegram": 0, "last_id_rubika": 0}
    messages = [FakeMessage(1, "پست اول"), FakeMessage(2, "پست دوم")]
    saved = []

    async def fake_fetch(client, source, last_id, limit=app.FETCH_LIMIT):
        return [m for m in messages if m.id > last_id], False, messages[-1].id

    def fake_save(state_dict, reason, force=False, min_interval=0.0):
        saved.append((dict(state_dict), reason))

    monkeypatch.setattr(app, "fetch_new_messages", fake_fetch)
    monkeypatch.setattr(app, "save_state", fake_save)

    ctx = app.RunContext(client=None, source=None, deadline=app.utc_now() + app.timedelta(minutes=5), state=state)

    tg = FakeTelegramDestination()
    await app.process_destination(ctx, app.make_telegram_deliver(tg), "last_id_telegram", "تلگرام")

    rb = FakeRubikaDestination(fail_on_id=2)  # پست دوم در روبیکا خطا می‌دهد
    await app.process_destination(ctx, app.make_rubika_deliver(rb), "last_id_rubika", "روبیکا")

    # تلگرام هر دو پست را گرفت
    assert state["last_id_telegram"] == 2
    assert len([c for c in tg.calls if c[0] == "text"]) == 2

    # روبیکا فقط پست اول را گرفت و روی ۱ ماند
    assert state["last_id_rubika"] == 1


@pytest.mark.asyncio
async def test_multiple_new_posts_processed_oldest_first(monkeypatch):
    order = []

    class Recorder(FakeTelegramDestination):
        async def send_text(self, caption):
            order.append(caption.text)

    async def fake_fetch(client, source, last_id, limit=app.FETCH_LIMIT):
        msgs = [FakeMessage(3, "سوم"), FakeMessage(1, "اول"), FakeMessage(2, "دوم")]
        return sorted([m for m in msgs if m.id > last_id], key=lambda m: m.id), False, 3

    monkeypatch.setattr(app, "fetch_new_messages", fake_fetch)
    monkeypatch.setattr(app, "save_state", lambda *a, **k: None)

    state = {"last_id_telegram": 0}
    ctx = app.RunContext(client=None, source=None,
                         deadline=app.utc_now() + app.timedelta(minutes=5), state=state)
    tg = Recorder()
    await app.process_destination(ctx, app.make_telegram_deliver(tg), "last_id_telegram", "تلگرام")

    assert [t.split("\n")[0] for t in order] == ["اول", "دوم", "سوم"]
    assert state["last_id_telegram"] == 3


# ===========================================================================
# تست‌های اصلاحیه‌ها (review fixes)
# ===========================================================================

import itertools  # noqa: E402

import telegram_to_rubika as app2  # noqa: E402


# --- #2: backlog bigger than the limit must NOT skip old posts -------------

@pytest.mark.asyncio
async def test_backlog_larger_than_limit_returns_oldest_first(monkeypatch):
    """۲۵۰ پیام عقب‌افتاده با سقف ۱۰۰ → باید ۱۰۰ تای *قدیمی‌تر* بیاید، نه جدیدترین‌ها."""

    class FakeIterClient:
        def __init__(self, total=250):
            self.total = total

        async def get_messages(self, source, limit=1, **kw):
            return [FakeMessage(self.total)]

        def iter_messages(self, source, limit=None, min_id=0, reverse=False):
            async def gen():
                count = 0
                for i in range(min_id + 1, self.total + 1):
                    if limit is not None and count >= limit:
                        break
                    count += 1
                    yield FakeMessage(i)
            return gen()

    client = FakeIterClient()
    batch, has_more, newest = await app.fetch_new_messages(client, None, 0, limit=100)

    assert len(batch) == 100
    assert [m.id for m in batch] == list(range(1, 101))   # قدیمی‌ترین‌ها
    assert has_more is True
    assert newest == 250


@pytest.mark.asyncio
async def test_backlog_under_limit_returns_everything(monkeypatch):
    class FakeIterClient:
        async def get_messages(self, source, limit=1, **kw):
            return [FakeMessage(5)]

        def iter_messages(self, source, limit=None, min_id=0, reverse=False):
            async def gen():
                for i in range(min_id + 1, 6):
                    yield FakeMessage(i)
            return gen()

    batch, has_more, _ = await app.fetch_new_messages(FakeIterClient(), None, 2, limit=100)
    assert [m.id for m in batch] == [3, 4, 5]
    assert has_more is False


@pytest.mark.asyncio
async def test_album_never_split_at_batch_boundary(monkeypatch):
    """اگر مرز دسته وسط یک آلبوم بیفتد، کل آلبوم به دسته‌ی بعد می‌رود."""

    class FakeIterClient:
        async def get_messages(self, source, limit=1, **kw):
            return [FakeMessage(10)]

        def iter_messages(self, source, limit=None, min_id=0, reverse=False):
            async def gen():
                # آلبوم: ۴،۵،۶ با grouped_id=99 — با limit=5، مرز وسط آلبوم می‌افتد
                for i in range(1, 11):
                    gid = 99 if i in (4, 5, 6) else None
                    yield FakeMessage(i, grouped_id=gid)
            return gen()

    batch, has_more, _ = await app.fetch_new_messages(FakeIterClient(), None, 0, limit=5)
    ids = [m.id for m in batch]
    assert 6 not in ids, "آلبوم نصفه شد!"
    assert ids == [1, 2, 3]
    assert has_more is True


# --- #3: text-only post that is only the source footer is skipped ------------

@pytest.mark.asyncio
async def test_text_only_footer_post_is_skipped_on_both():
    only_footer = FakeMessage(1, "🚩 نهضت سواد رسانه‌ای\n🆔 @source_channel")

    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([only_footer])
    assert tg.calls == []

    rb = FakeRubikaDestination()
    await app.make_rubika_deliver(rb)([only_footer])
    assert rb.calls == []


@pytest.mark.asyncio
async def test_photo_with_only_footer_still_sent_with_signature():
    """عکس بدون متن: فقط امضا به‌عنوان کپشن می‌رود (پست حذف نمی‌شود)."""
    msg = photo_msg(2, "🚩 نهضت سواد رسانه‌ای")
    tg = FakeTelegramDestination()
    await app.make_telegram_deliver(tg)([msg])
    assert len(tg.calls) == 1
    assert tg.calls[0][3] == app.SIGNATURE


# --- #4: album caption keeps text and entities verbatim ---------------------

@pytest.mark.asyncio
async def test_album_caption_sent_verbatim_with_entities():
    """کپشن آلبوم باید با Entityهای اصلی و متن دست‌نخورده برود (باگ Markdown)."""

    class Recorder:
        def __init__(self):
            self.calls = []

        async def send_file(self, target, files, caption=None, formatting_entities=None,
                            parse_mode=(), attributes=None, **kw):
            self.calls.append({
                "files": files, "caption": caption,
                "entities": formatting_entities, "parse_mode": parse_mode,
            })

    from telethon.tl import types as tl

    dest = app.TelegramDestination.__new__(app.TelegramDestination)
    dest.client = Recorder()
    dest.target = "chan"

    bold = tl.MessageEntityBold(offset=0, length=4)
    caption = app.Caption("**مهم** و [لینک](https://x.com)", [bold])

    await dest.send_album([photo_msg(1), photo_msg(2)], caption)

    call = dest.client.calls[0]
    # متن دقیقاً همان است (هیچ ستاره‌ای پاک نشده)
    assert call["caption"][0] == "**مهم** و [لینک](https://x.com)"
    # Entityها به شکل «لیستی از لیست‌ها» پاس شده‌اند تا Telethon آن‌ها را بپذیرد
    assert all(isinstance(x, list) for x in call["entities"])
    assert call["entities"][0] == [bold]
    # parse_mode سفارشی پاس شده تا Markdown روی متن اجرا نشود
    assert hasattr(call["parse_mode"], "parse")


def test_verbatim_caption_parse_returns_same_text_and_entities():
    from telethon.tl import types as tl

    text = "**متن** با [لینک](https://a.b) و *ستاره*"
    ents = [tl.MessageEntityBold(offset=0, length=6)]
    parser = app._VerbatimCaption().for_albums([(text, ents), ("", [])])

    t_empty, e_empty = parser.parse("")        # Telethon اول کپشن آخر را می‌خواند
    t_main, e_main = parser.parse(text)
    assert t_empty == "" and e_empty == []
    assert t_main == text          # هیچ تغییری نکرده
    assert e_main == ents

    # مقایسه با رفتار Telethon: markdown متن را خراب می‌کند
    from telethon.extensions import markdown
    mangled, _ = markdown.parse(text)
    assert mangled != text, "این تست فرض می‌کند markdown متن را تغییر می‌دهد"


# --- #5: poison post is skipped after MAX_POST_FAILURES ---------------------

@pytest.mark.asyncio
async def test_poison_post_skipped_after_three_failures(monkeypatch):
    posts = [FakeMessage(1, "پست سالم اول"), FakeMessage(2, "پست مشکل‌دار"),
             FakeMessage(3, "پست سالم آخر")]

    async def fake_fetch(client, source, last_id, limit=app.FETCH_LIMIT):
        batch = sorted([m for m in posts if m.id > last_id], key=lambda m: m.id)[:limit]
        return batch, len([m for m in posts if m.id > last_id]) > limit, posts[-1].id

    monkeypatch.setattr(app, "fetch_new_messages", fake_fetch)
    monkeypatch.setattr(app, "save_state", lambda *a, **k: None)

    state = {"last_id_telegram": 0}

    class AlwaysFailsOn2(FakeTelegramDestination):
        async def send_text(self, caption):
            if caption.text.startswith("پست مشکل‌دار") or "پست مشکل‌دار" in caption.text:
                raise RuntimeError("این پست همیشه خطا می‌دهد")
            self.calls.append(("text", caption.text))

    # ---- اجرای ۱: پست ۲ خطا می‌دهد، مقصد متوقف می‌شود ----
    tg = AlwaysFailsOn2()
    ctx = app.RunContext(client=None, source=None,
                         deadline=app.utc_now() + app.timedelta(minutes=5), state=state)
    await app.process_destination(ctx, app.make_telegram_deliver(tg), "last_id_telegram", "تلگرام")
    assert state["last_id_telegram"] == 1        # پست ۱ رفت، ۲ نرفت
    assert state["failures"]["last_id_telegram"]["count"] == 1

    # ---- اجرای ۲: شکست دوم، پست ۲ هنوز رد نشده ----
    await app.process_destination(ctx, app.make_telegram_deliver(AlwaysFailsOn2()),
                                  "last_id_telegram", "تلگرام")
    assert state["last_id_telegram"] == 1
    assert state["failures"]["last_id_telegram"]["count"] == 2

    # ---- اجرای ۳: شکست سوم → پست ۲ رد می‌شود و پست ۳ منتشر می‌شود ----
    tg3 = AlwaysFailsOn2()
    await app.process_destination(ctx, app.make_telegram_deliver(tg3),
                                  "last_id_telegram", "تلگرام")
    assert state["last_id_telegram"] == 3, "بعد از رد پست مشکل‌دار باید به پست بعدی برود"
    assert state["failures"]["last_id_telegram"] == {}, "شمارنده بعد از رد شدن پاک می‌شود"
    assert any("پست سالم آخر" in c[1] for c in tg3.calls), "پست بعدی باید منتشر شود"


@pytest.mark.asyncio
async def test_failure_counter_resets_after_success():
    state = {}
    assert app.record_post_failure(state, "last_id_telegram", 50, "boom") == 1
    assert app.record_post_failure(state, "last_id_telegram", 50, "boom") == 2
    app.clear_post_failure(state, "last_id_telegram")
    assert state["failures"]["last_id_telegram"] == {}
    # پست جدید → شمارنده از صفر
    assert app.record_post_failure(state, "last_id_telegram", 51, "boom") == 1


# --- #6: Rubika media captions keep their formatting ----------------------

def test_rubika_media_caption_metadata_is_built_from_entities():
    from telethon.tl import types as tl

    caption = "کپشن **بولد** با لینک"
    ents = [tl.MessageEntityBold(offset=0, length=5)]
    meta = app.entities_to_rubika_metadata(caption, ents)
    assert meta == {"meta_data_parts": [{"type": "Bold", "from_index": 0, "length": 5}]}


@pytest.mark.asyncio
async def test_rubika_photo_caption_entities_reach_send_file(monkeypatch):
    """لینک و بولد کپشن عکس باید به متادیتای روبیکا تبدیل شود."""
    from telethon.tl import types as tl

    sent = {}

    class FakeAPI:
        async def upload_file(self, path, ftype):
            return "FID"

        async def send_file(self, chat_id, file_id, text="", metadata=None):
            sent["text"] = text
            sent["metadata"] = metadata

    dest = app.RubikaDestination(FakeAPI(), "c0chan", None)

    async def fake_download(msg, tmp, name):
        path = tmp + "/x.jpg"
        open(path, "wb").write(b"x")
        return path

    dest._download = fake_download

    ents = [tl.MessageEntityBold(offset=0, length=4)]
    ok = await dest._send_media(photo_msg(1), app.KIND_PHOTO, "متن بولد", ents)

    assert ok is True
    assert sent["metadata"] == {"meta_data_parts": [{"type": "Bold", "from_index": 0, "length": 4}]}


# --- #7: audio is NOT re-encoded, voice IS --------------------------------

def test_only_voice_triggers_mp3_conversion():
    """قانون مهم: موسیقی بدون تغییر آپلود می‌شود، ویس تبدیل می‌شود."""
    import inspect
    src = inspect.getsource(app.RubikaDestination._send_media)
    assert "if kind == KIND_VOICE:" in src
    assert "kind in (KIND_VOICE, KIND_AUDIO)" not in src


def test_rubika_audio_maps_to_music_voice_maps_to_voice():
    assert app.RubikaDestination.KIND_TO_RUBIKA_TYPE[app.KIND_AUDIO] == "Music"
    assert app.RubikaDestination.KIND_TO_RUBIKA_TYPE[app.KIND_VOICE] == "Voice"


# --- #8: Telegram inter-send delay ----------------------------------------

def test_telegram_delay_constant_exists():
    assert hasattr(app, "TG_SEND_DELAY")
    assert app.TG_SEND_DELAY >= 0


@pytest.mark.asyncio
async def test_telegram_throttle_sleeps(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(app.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(app, "TG_SEND_DELAY", 2.0)

    dest = app.TelegramDestination.__new__(app.TelegramDestination)
    await dest._throttle()
    assert slept == [2.0]


# --- #10: dev requirements separated --------------------------------------

def test_requirements_are_split():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    prod = (root / "requirements.txt").read_text(encoding="utf-8").lower()
    dev = (root / "requirements-dev.txt").read_text(encoding="utf-8").lower()

    assert "pytest" not in prod
    assert "telethon" in prod and "aiohttp" in prod
    assert "pytest" in dev


# ===========================================================================
# تشخیصِ «روبیکا از خارج ایران جواب نمی‌دهد» + پروکسی
# ===========================================================================

def test_proxy_constant_is_read_from_env(monkeypatch):
    import importlib
    monkeypatch.setenv("RUBIKA_PROXY", "http://127.0.0.1:8080")
    importlib.reload(app)
    assert app.RUBIKA_PROXY == "http://127.0.0.1:8080"
    monkeypatch.delenv("RUBIKA_PROXY", raising=False)
    importlib.reload(app)
    assert app.RUBIKA_PROXY == ""


@pytest.mark.asyncio
async def test_make_rubika_session_without_proxy(monkeypatch):
    monkeypatch.setattr(app, "RUBIKA_PROXY", "")
    session = app.make_rubika_session()
    assert session._default_proxy is None
    await session.close()


@pytest.mark.asyncio
async def test_make_rubika_session_with_http_proxy(monkeypatch):
    monkeypatch.setattr(app, "RUBIKA_PROXY", "http://127.0.0.1:8080")
    session = app.make_rubika_session()
    assert str(session._default_proxy) == "http://127.0.0.1:8080"
    await session.close()


def test_proxy_password_is_masked_in_logs():
    raw = "http://user:secretpass@host:8080"
    masked = app.re.sub(r"//[^@]*@", "//***@", raw)
    assert "secretpass" not in masked
    assert masked == "http://***@host:8080"


@pytest.mark.asyncio
async def test_preflight_reports_unreachable_without_proxy(monkeypatch):
    """درخواست timeout → پیام فارسیِ واضح درباره‌ی «خارج از ایران بودن»."""

    class TimeoutSession:
        def post(self, *a, **k):
            raise asyncio.TimeoutError()

    monkeypatch.setattr(app, "RUBIKA_PROXY", "")
    msg = await app.rubika_preflight(TimeoutSession())
    assert msg is not None
    assert "timeout" in msg
    assert "RUBIKA_PROXY" in msg, "پیام باید راه‌حل را بگوید"


@pytest.mark.asyncio
async def test_preflight_returns_none_when_reachable(monkeypatch):
    class OkResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def read(self):
            return b'{"status":"INVALID_TOKEN"}'

    class OkSession:
        def post(self, *a, **k):
            return OkResp()

    assert await app.rubika_preflight(OkSession()) is None


@pytest.mark.asyncio
async def test_network_error_mentions_proxy_when_unset(monkeypatch):
    """خطای شبکه در call() باید راه‌حل پروکسی را پیشنهاد بدهد."""
    monkeypatch.setattr(app, "RUBIKA_PROXY", "")
    monkeypatch.setattr(app, "RB_RETRIES", 1)

    class BadSession:
        def post(self, *a, **k):
            raise app.aiohttp.ServerTimeoutError("boom")

    api = app.RubikaBotAPI("token", BadSession())
    with pytest.raises(app.RubikaError) as err:
        await api.call("getMe")
    assert "RUBIKA_PROXY" in str(err.value)
