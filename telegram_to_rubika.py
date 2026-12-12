#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Re-publisher: Telegram channel  ->  Telegram channel  +  Rubika channel
=======================================================================

این برنامه هر پست جدید کانال مبدأ (SOURCE) را می‌خواند، «امضای» کانال مبدأ را
حذف می‌کند، امضای خودمان را اضافه می‌کند و آن را در دو مقصد منتشر می‌کند:
  1) کانال تلگرام مقصد (TARGET_CHANNEL)
  2) کانال روبیکا (RUBIKA_CHANNEL_ID) از طریق API رسمی بات روبیکا

این فایل روی GitHub Actions با cron «*/5 * * * *» اجرا می‌شود.
هیچ سروری لازم نیست.

نکات مهم:
  * هیچ‌وقت «Forwarded from» ندارد؛ پست‌ها دوباره «ارسال» می‌شوند، نه «فوروارد».
  * دو مقصد کاملاً مستقل هستند؛ خطا در یکی، دیگری را متوقف نمی‌کند.
  * وضعیت در فایل state.json نگه داشته می‌شود (دو شمارنده مستقل).
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import aiohttp
from telethon import TelegramClient, errors, utils
from telethon.extensions.markdown import add_surrogate
from telethon.sessions import StringSession
from telethon.tl import types

# =============================================================================
# ۱) تنظیمات قابل ویرایش  (برای اکثر کاربران نیازی به تغییر چیزی نیست)
# =============================================================================

# --- امضای ثابت (متن ساده، بدون لینک و بدون فرمت) -----------------------------
# اگر متن امضا را عوض کردید، همین یک مقدار را تغییر دهید.
SIGNATURE = (
    "با ما همراه باشید ...\n"
    "\n"
    "📖 نهضت سواد رسانه ای انقلاب اسلامی (نسرا) استان اصفهان\n"
    "🆔 @nasra_esfahan"
)

# نشانه‌ی شروع «فوتر کانال مبدأ».
# ⚠️ فقط «🚩»ی که بلافاصله (با فاصله/نیم‌فاصله) قبل از «نهضت» باشد، فوتر حساب می‌شود.
# به این ترتیب اگر کانال مبدأ وسط متن از 🚩 استفاده کند (مثلاً «🚩 نکته مهم»)،
# متن پاک نمی‌شود.
FOOTER_PATTERN = re.compile(r"🚩[\s\u200c\u200e\u200f]*نهضت")

# --- وقفه بین ارسال‌ها (برای کاهش ریسک محدودیت اکانت) ---------------------------
TG_SEND_DELAY = float(os.getenv("TELEGRAM_SEND_DELAY", "2"))
RB_SEND_DELAY = float(os.getenv("RUBIKA_SEND_DELAY", "1.5"))

# بعد از این تعداد اجرای ناموفقِ پشت‌سرهم روی «یک پست»، آن پست رد می‌شود
# تا بقیه‌ی پست‌ها برای همیشه مسدود نمانند.
MAX_POST_FAILURES = 3

# --- محدودیت‌ها ----------------------------------------------------------------
TG_TEXT_LIMIT = 4096          # حداکثر طول یک پیام متنی تلگرام
TG_CAPTION_LIMIT = 1024       # حداکثر طول کپشن مدیا در تلگرام
TG_ALBUM_MAX = 10             # حداکثر تعداد آیتم در یک آلبوم تلگرام

RB_TEXT_LIMIT = 4000          # حداکثر طول پیام متنی روبیکا
RB_CAPTION_LIMIT = 1000       # کپشن روبیکا (محتاطانه؛ در صورت بیشتر شدن، متن جدا می‌رود)
RB_IMAGE_LIMIT = 10 * 1024 * 1024   # ۱۰ مگابایت برای تصویر
RB_FILE_LIMIT = 50 * 1024 * 1024    # ۵۰ مگابایت برای بقیه انواع
RB_METADATA_MAX_PARTS = 30    # حداکثر قطعه فرمت‌دهی که روبیکا می‌پذیرد

RB_RETRIES = 4                # تعداد تلاش برای خطاهای موقت روبیکا
# روبیکا درخواست‌های خارج از ایران را معمولاً بی‌پاسخ می‌گذارد (timeout).
# اگر سرور شما در ایران نیست، یک پروکسی/تانل با خروجی ایران اینجا بدهید:
#   RUBIKA_PROXY=http://127.0.0.1:8080        یا
#   RUBIKA_PROXY=socks5://127.0.0.1:1080      یا (با نام کاربری)
#   RUBIKA_PROXY=http://user:pass@host:port
RUBIKA_PROXY = os.getenv("RUBIKA_PROXY", "").strip()
TG_FLOOD_RETRIES = 3          # چند بار منتظر FloodWait بمانیم

FETCH_LIMIT = 100             # حداکثر پیام مبدأ در هر اجرا (برای جلوگیری از اجرای طولانی)
ALBUM_SETTLE_SECONDS = 120    # آلبومی که تازه ارسال شده ممکن است کامل نشده باشد؛ صبر می‌کنیم
MAX_RUNTIME_SECONDS = int(os.getenv("MAX_RUNTIME_SECONDS", "600"))

STATE_FILE = Path(__file__).resolve().parent / "state.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("reposter")


# =============================================================================
# ۲) توابع کمکی متن و Entity (UTF-16)
# =============================================================================
# تلگرام و روبیکا هر دو offset/length را بر حسب «واحد UTF-16» می‌شمارند.
# یعنی هر ایموجی که خارج از صفحه‌ی پایه (BMP) است ۲ واحد حساب می‌شود.
# اگر با ایندکس معمولی پایتون کار کنیم، متن فارسی + ایموجی خراب می‌شود.

def u16_len(text: str) -> int:
    """طول متن بر حسب واحد UTF-16 (همان چیزی که تلگرام/روبیکا می‌شمارند)."""
    return len(add_surrogate(text or ""))


def char_index_from_u16(text: str, u16_index: int) -> int:
    """تبدیل ایندکس UTF-16 به ایندکس معمولی پایتون (ایمن برای ایموجی)."""
    if u16_index <= 0:
        return 0
    total = 0
    for i, ch in enumerate(text):
        if total >= u16_index:
            return i
        total += 2 if ord(ch) > 0xFFFF else 1
    return len(text)


def substring_u16(text: str, start: int, length: int) -> str:
    """برش متن با offset/length بر حسب UTF-16."""
    a = char_index_from_u16(text, start)
    b = char_index_from_u16(text, start + length)
    return text[a:b]


def entity_range_u16(entity: Any) -> Tuple[int, int]:
    return int(entity.offset), int(entity.offset) + int(entity.length)


def _shift_entity(entity: Any, new_offset: int, new_length: int) -> Any:
    """یک کپی از Entity با offset/length جدید می‌سازد."""
    new_entity = copy.copy(entity)
    new_entity.offset = new_offset
    new_entity.length = new_length
    return new_entity


def clamp_entities(
    text: str,
    entities: Iterable[Any],
    *,
    hard_end_u16: Optional[int] = None,
) -> List[Any]:
    """
    Entityهای یک متن را «اصلاح» می‌کند:

      * Entityهایی که خارج از متن‌اند یا طول صفر دارند → حذف
      * Entityهایی که کمی از انتهای متن بیرون زده‌اند (مثلاً بولد روی «متن\\n»
        که با rstrip حذف شده) → **کوتاه** می‌شوند، نه حذف
      * ``hard_end_u16``: سقف مطلق (نقطه‌ی برش فوتر) — هر چیزی که از آن رد شود حذف می‌شود

    offsetها بر حسب UTF-16 هستند.
    """
    total = u16_len(text)
    limit = total if hard_end_u16 is None else min(total, hard_end_u16)

    result: List[Any] = []
    for e in entities:
        start, end = entity_range_u16(e)
        if start < 0 or end <= start:
            continue
        if hard_end_u16 is not None and end > hard_end_u16:
            continue  # Entity از محل برش عبور می‌کند → حذف
        if start >= limit:
            continue  # کاملاً بعد از انتهای متن است
        if end > limit:
            end = limit  # کوتاه کردن به‌جای حذف
        if end <= start:
            continue
        result.append(e if (start, end) == entity_range_u16(e) else _shift_entity(e, start, end - start))
    return result


def clean_caption(text: Optional[str], entities: Optional[Iterable[Any]]) -> Tuple[str, List[Any]]:
    """
    فوتر کانال مبدأ را حذف می‌کند:
      * از جایی که «🚩 ... نهضت» پیدا شود تا انتهای متن حذف می‌شود
        (اگر چنین الگویی نبود، متن دست‌نخورده می‌ماند)،
      * فاصله/خط جدید انتهایی حذف می‌شود،
      * Entityهای قبل از برش حفظ (و در صورت نیاز کوتاه) می‌شوند.

    offsetها UTF-16 هستند؛ بنابراین ایموجی و متن فارسی درست شمرده می‌شوند.
    """
    text = text or ""
    entities = list(entities or [])

    if not text:
        return "", []

    match = FOOTER_PATTERN.search(text)
    if match is None:
        # فوتر کانال مبدأ وجود ندارد: متن دست‌نخورده می‌ماند
        return text, clamp_entities(text, entities)

    cut_char_index = match.start()
    cut_u16 = u16_len(text[:cut_char_index])
    cleaned = text[:cut_char_index].rstrip()

    return cleaned, clamp_entities(cleaned, entities, hard_end_u16=cut_u16)


def with_signature(text: str) -> str:
    """
    امضا را به انتهای متن اضافه می‌کند.
      * اگر متن خالی باشد: فقط امضا (بدون خط خالی اول)
      * وگرنه: متن + یک خط خالی + امضا
    """
    if not (text or "").strip():
        return SIGNATURE
    return text.rstrip() + "\n\n" + SIGNATURE


@dataclass
class Caption:
    """متن نهایی + Entityهای همان متن (offsetها UTF-16 و بدون تغییر)."""
    text: str = ""
    entities: List[Any] = field(default_factory=list)
    # True یعنی متن اصلی پست فقط «فوتر کانال مبدأ» بود و بعد از پاک‌سازی خالی شد.
    had_only_footer: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


def caption_for_group(group: Sequence[Any]) -> Caption:
    """
    کپشن یک پست (یا آلبوم) را می‌سازد.
      * برای آلبوم، متن از همان پیامی گرفته می‌شود که متن دارد.
      * اگر هیچ متنی نبود (عکس بدون کپشن): کپشن = فقط امضا.
      * اگر متن «فقط فوتر کانال مبدأ» بود: کپشن = فقط امضا و
        ``had_only_footer=True`` تا اگر پست «فقط متن» باشد، کلاً ارسال نشود.
    """
    for msg in group:
        raw = getattr(msg, "raw_text", None)
        if raw:
            cleaned, ents = clean_caption(raw, getattr(msg, "entities", None))
            if not cleaned.strip():
                # کل متن، فوتر کانال مبدأ بود
                return Caption(SIGNATURE, [], had_only_footer=True)
            return Caption(with_signature(cleaned), ents)
    # هیچ متنی در این پست نیست (مثلاً عکس بدون کپشن) → امضا به‌عنوان کپشن
    return Caption(SIGNATURE, [])


# --- بریدن متن‌های خیلی بلند (با حفظ Entityها) --------------------------------

def _find_cut(text: str, start_char: int, limit_u16: int) -> int:
    """نزدیک‌ترین نقطه‌ی برش «زیبا» (خط جدید یا فاصله) با رعایت سقف UTF-16."""
    total = 0
    i = start_char
    last_break: Optional[Tuple[int, int]] = None
    while i < len(text):
        ch = text[i]
        width = 2 if ord(ch) > 0xFFFF else 1
        if total + width > limit_u16:
            break
        total += width
        i += 1
        if ch in "\n .،؛:!؟)":
            last_break = (i, total)
    if i >= len(text):
        return len(text)
    if last_break and last_break[1] >= limit_u16 * 0.5:
        return last_break[0]
    return i


def split_text_with_entities(text: str, entities: Sequence[Any], limit_u16: int) -> List[Tuple[str, List[Any]]]:
    """
    متن بلندتر از سقف را به چند تکه می‌شکند و Entityهای هر تکه را بازمحاسبه می‌کند.
    """
    if u16_len(text) <= limit_u16:
        return [(text, list(entities))]

    chunks: List[Tuple[str, List[Any]]] = []
    start = 0
    text_len = len(text)
    while start < text_len:
        end = _find_cut(text, start, limit_u16)
        if end <= start:  # نباید رخ دهد، ولی برای اطمینان
            end = min(start + 1, text_len)
        chunk_text = text[start:end]
        chunk_u16 = u16_len(chunk_text)
        offset_u16 = u16_len(text[:start])

        chunk_entities = []
        for e in entities:
            e_start, e_end = entity_range_u16(e)
            if e_start >= offset_u16 and e_end <= offset_u16 + chunk_u16:
                chunk_entities.append(
                    _shift_entity(e, e_start - offset_u16, e_end - e_start)
                )
        chunks.append((chunk_text, chunk_entities))
        start = end
    return chunks


# =============================================================================
# ۳) تشخیص نوع محتوا
# =============================================================================

KIND_TEXT = "text"
KIND_PHOTO = "photo"
KIND_VIDEO = "video"
KIND_VIDEO_NOTE = "video_note"
KIND_ANIMATION = "animation"
KIND_VOICE = "voice"
KIND_AUDIO = "audio"
KIND_DOCUMENT = "document"
KIND_STICKER = "sticker"

UNSUPPORTED_LABELS = {
    "poll": "نظرسنجی (Poll)",
    "quiz": "نظرسنجی مسابقه‌ای (Quiz)",
    "dice": "تاس/بازی (Dice)",
    "location": "موقعیت مکانی (Location)",
    "venue": "مکان (Venue)",
    "geo_live": "موقعیت زنده (Live Location)",
    "contact": "مخاطب (Contact)",
    "game": "بازی (Game)",
    "giveaway": "قرعه‌کشی (Giveaway)",
    "paid_media": "محتوای پولی (Paid Media)",
}


def classify_message(msg: Any) -> str:
    """
    نوع یک پیام مبدأ را برمی‌گرداند:
    text / photo / video / video_note / animation / voice / audio /
    document / sticker / unsupported:<kind>
    """
    if getattr(msg, "action", None) is not None:
        return "service"

    media = getattr(msg, "media", None)
    if media is None:
        return KIND_TEXT
    if isinstance(media, types.MessageMediaWebPage):
        # متن با پیش‌نمایش لینک
        return KIND_TEXT
    if isinstance(media, types.MessageMediaEmpty):
        return KIND_TEXT

    if isinstance(media, types.MessageMediaPhoto):
        return KIND_PHOTO

    if isinstance(media, types.MessageMediaDocument):
        doc = getattr(media, "document", None)
        if not isinstance(doc, types.Document):
            return "unsupported:document"
        attributes = list(doc.attributes or [])
        if any(isinstance(a, types.DocumentAttributeSticker) for a in attributes):
            return KIND_STICKER
        if any(isinstance(a, types.DocumentAttributeAnimated) for a in attributes):
            return KIND_ANIMATION
        for attr in attributes:
            if isinstance(attr, types.DocumentAttributeVideo) and getattr(attr, "round_message", False):
                return KIND_VIDEO_NOTE
        if any(isinstance(a, types.DocumentAttributeVideo) for a in attributes):
            return KIND_VIDEO
        for attr in attributes:
            if isinstance(attr, types.DocumentAttributeAudio) and getattr(attr, "voice", False):
                return KIND_VOICE
        if any(isinstance(a, types.DocumentAttributeAudio) for a in attributes):
            return KIND_AUDIO
        return KIND_DOCUMENT

    if isinstance(media, types.MessageMediaPoll):
        poll = getattr(media, "poll", None)
        if poll is not None and getattr(poll, "quiz", False):
            return "unsupported:quiz"
        return "unsupported:poll"
    if isinstance(media, types.MessageMediaDice):
        return "unsupported:dice"
    if isinstance(media, types.MessageMediaGeoLive):
        return "unsupported:geo_live"
    if isinstance(media, types.MessageMediaGeo):
        return "unsupported:location"
    if isinstance(media, types.MessageMediaVenue):
        return "unsupported:venue"
    if isinstance(media, types.MessageMediaContact):
        return "unsupported:contact"
    if isinstance(media, types.MessageMediaGame):
        return "unsupported:game"
    if media.__class__.__name__ == "MessageMediaGiveaway":
        return "unsupported:giveaway"
    if media.__class__.__name__ == "MessageMediaPaidMedia":
        return "unsupported:paid_media"

    return "unsupported:other"


def unsupported_label(kind: str) -> str:
    key = kind.split(":", 1)[1] if ":" in kind else kind
    return UNSUPPORTED_LABELS.get(key, key)


def describe_kind(kind: str) -> str:
    return {
        KIND_TEXT: "متن",
        KIND_PHOTO: "عکس",
        KIND_VIDEO: "ویدیو",
        KIND_VIDEO_NOTE: "ویدیو مسیج (گرد)",
        KIND_ANIMATION: "گیف/انیمیشن",
        KIND_VOICE: "ویس",
        KIND_AUDIO: "موسیقی",
        KIND_DOCUMENT: "فایل/سند",
        KIND_STICKER: "استیکر",
        "service": "پیام سیستمی",
    }.get(kind, unsupported_label(kind))


# =============================================================================
# ۴) تنظیمات محیطی (Secrets)
# =============================================================================

MISSING = "—"


@dataclass
class Config:
    api_id: int
    api_hash: str
    session_string: str
    source: Any
    target: Any
    rubika_token: str
    rubika_channel: str


def normalize_telegram_channel(value: str) -> Any:
    """«@name»، «name»، «t.me/name»، «https://t.me/name» یا آیدی عددی را می‌پذیرد."""
    v = (value or "").strip()
    for prefix in ("https://", "http://"):
        if v.lower().startswith(prefix):
            v = v[len(prefix):]
    if v.lower().startswith("t.me/"):
        v = v[len("t.me/"):]
    if v.lower().startswith("telegram.me/"):
        v = v[len("telegram.me/"):]
    v = v.strip().strip("/")
    if not v:
        raise ValueError("مقدار خالی است")
    if v.lstrip("-").isdigit():
        return int(v)
    return v if v.startswith("@") else "@" + v


def load_config() -> Config:
    names = {
        "API_ID": os.getenv("API_ID", ""),
        "API_HASH": os.getenv("API_HASH", ""),
        "SESSION_STRING": os.getenv("SESSION_STRING", ""),
        "SOURCE_CHANNEL": os.getenv("SOURCE_CHANNEL", ""),
        "TARGET_CHANNEL": os.getenv("TARGET_CHANNEL", ""),
        "RUBIKA_BOT_TOKEN": os.getenv("RUBIKA_BOT_TOKEN", ""),
        "RUBIKA_CHANNEL_ID": os.getenv("RUBIKA_CHANNEL_ID", ""),
    }
    cleaned = {k: (v or "").strip() for k, v in names.items()}
    missing = [k for k, v in cleaned.items() if not v]
    if missing:
        log.error("❌ این Secretها تنظیم نشده‌اند: %s", ", ".join(missing))
        log.error("   مسیر: Settings → Secrets and variables → Actions → Repository secrets")
        raise SystemExit(2)

    try:
        api_id = int(cleaned["API_ID"])
    except ValueError:
        log.error("❌ API_ID باید فقط عدد باشد (مثلاً 1234567). مقدار فعلی عدد نیست.")
        raise SystemExit(2)

    return Config(
        api_id=api_id,
        api_hash=cleaned["API_HASH"],
        session_string="".join(cleaned["SESSION_STRING"].split()),
        source=normalize_telegram_channel(cleaned["SOURCE_CHANNEL"]),
        target=normalize_telegram_channel(cleaned["TARGET_CHANNEL"]),
        rubika_token="".join(cleaned["RUBIKA_BOT_TOKEN"].split()),
        rubika_channel="".join(cleaned["RUBIKA_CHANNEL_ID"].split()),
    )


def mask(value: str, keep: int = 4) -> str:
    """برای لاگ: مقدار حساس را پنهان می‌کند."""
    if not value:
        return MISSING
    if len(value) <= keep:
        return "***"
    return value[:keep] + "…" + value[-2:]


# =============================================================================
# ۵) state.json  (دو شمارنده مستقل + keepalive)
# =============================================================================

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _run_git(args: Sequence[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(STATE_FILE.parent),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def git_commit_state(reason: str) -> None:
    """
    state.json را در مخزن کامیت و پوش می‌کند (فقط روی GitHub Actions).
    اگر طولانی شود یا خطا بدهد، اجرای اصلی متوقف نمی‌شود.
    """
    if os.getenv("GITHUB_ACTIONS") != "true":
        return
    try:
        _run_git(["add", "state.json"])
        diff = _run_git(["diff", "--cached", "--quiet"])
        if diff.returncode == 0:
            return  # چیزی تغییر نکرده

        branch = os.getenv("GITHUB_REF_NAME") or "main"
        commit = _run_git([
            "-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", f"state: {reason} [skip ci]",
        ])
        if commit.returncode != 0:
            log.warning("⚠️ کامیت state.json ناموفق بود: %s", (commit.stderr or "").strip()[:300])
            return

        for attempt in range(1, 4):
            push = _run_git(["push", "origin", f"HEAD:refs/heads/{branch}"])
            if push.returncode == 0:
                log.info("💾 state.json ذخیره شد (%s).", reason)
                return
            log.warning("⚠️ پوش state.json ناموفق بود (تلاش %s): %s", attempt, (push.stderr or "").strip()[:300])
            _run_git(["pull", "--rebase", "--autostash", "origin", branch])
            time.sleep(2)
        log.warning("⚠️ ذخیره‌ی state.json در گیت ناموفق ماند؛ اجرای بعدی ممکن است چند پست را تکرار کند.")
    except Exception:  # هرگز اجرای اصلی را نکشد
        log.warning("⚠️ خطا در ذخیره state.json:\n%s", traceback.format_exc(limit=2))


def load_state() -> Dict[str, Any]:
    if not STATE_FILE.exists():
        log.info("ℹ️ فایل state.json وجود ندارد → این «اولین اجرا» است.")
        return {}
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("state.json باید یک آبجکت JSON باشد")
        return raw
    except Exception as exc:
        log.warning("⚠️ state.json خوانده نشد (%s). از صفر شروع می‌کنیم.", exc)
        return {}


_last_commit_monotonic = 0.0


def save_state(state: Dict[str, Any], reason: str, force: bool = False, min_interval: float = 0.0) -> None:
    """
    state.json را روی دیسک می‌نویسد و (روی GitHub Actions) کامیت می‌کند.
    برای جلوگیری از کامیت‌های پشت‌سرهم، حداکثر هر `min_interval` ثانیه یک کامیت می‌زنیم
    (در پایان هر اجرا با force=True همه‌چیز نهایی ذخیره می‌شود).
    """
    global _last_commit_monotonic

    state["updated_at"] = utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    now = time.monotonic()
    if not force and min_interval and (now - _last_commit_monotonic) < min_interval:
        return
    git_commit_state(reason)
    _last_commit_monotonic = time.monotonic()


def keepalive_touch(state: Dict[str, Any]) -> bool:
    """
    اگر بیش از ۲۰ روز هیچ فعالیتی در مخزن نبوده، یک تاریخ به‌روز می‌کند تا
    GitHub Actions زمان‌بندی را بعد از ۶۰ روز غیرفعال نکند.
    """
    today = utc_now().date()
    last = state.get("last_keepalive")
    try:
        last_date = datetime.strptime(str(last), "%Y-%m-%d").date() if last else None
    except ValueError:
        last_date = None
    if last_date is None or (today - last_date).days >= 20:
        state["last_keepalive"] = today.strftime("%Y-%m-%d")
        return True
    return False


# =============================================================================
# ۶) خواندن پیام‌های جدید از کانال مبدأ + گروه‌بندی آلبوم‌ها
# =============================================================================

async def fetch_new_messages(
    client: TelegramClient,
    source: Any,
    last_id: int,
    limit: int = FETCH_LIMIT,
) -> Tuple[List[Any], bool, int]:
    """
    پیام‌های با شناسه بزرگ‌تر از last_id را برمی‌گرداند، به ترتیب قدیمی‌ترین → جدیدترین.

    ⚠️ اگر تعداد پست‌های عقب‌افتاده از ``limit`` بیشتر باشد، **قدیمی‌ترین‌ها**
    برگردانده می‌شوند (نه جدیدترین‌ها) تا هیچ پستی جا نیفتد و ترتیب حفظ شود.
    همیشه به‌اندازه‌ی ``scan_limit + 1`` پیام می‌خوانیم تا بدانیم «بیشتر هست یا نه».

    اگر مرز برش وسط یک آلبوم بیفتد، آن آلبوم **کامل به اجرای بعد** می‌رود
    (آلبوم هیچ‌وقت نصفه نمی‌شود).

    خروجی: (پیام‌ها، آیا عقب‌افتادگی بیشتری هست؟، بزرگ‌ترین شناسه‌ی کل کانال)
    """
    newest = await client.get_messages(source, limit=1)
    newest_id = newest[0].id if newest else 0
    if newest_id <= last_id:
        return [], False, newest_id

    # iterator خود Telethon از قدیمی‌ترین به جدیدترین می‌آید و در `min_id` متوقف می‌شود.
    scan_limit = max(limit, 1)
    unique: Dict[int, Any] = {}
    async for message in client.iter_messages(
        source, limit=scan_limit + 1, min_id=last_id, reverse=True
    ):
        unique[message.id] = message

    ordered = [unique[i] for i in sorted(unique)]          # قدیمی‌ترین → جدیدترین
    batch = ordered[:scan_limit]
    has_more = len(ordered) > scan_limit

    if has_more and batch:
        # اگر آخرین پیام این دسته با آلبومی ادامه دارد که در دسته‌ی بعد است،
        # کل آن آلبوم را به دسته‌ی بعد می‌فرستیم تا آلبوم نصفه نشود.
        last_grouped_id = getattr(batch[-1], "grouped_id", None)
        if last_grouped_id:
            while batch and getattr(batch[-1], "grouped_id", None) == last_grouped_id:
                batch.pop()
            log.info("ℹ️ مرز دسته وسط یک آلبوم افتاد؛ آن آلبوم کامل به اجرای بعد موکول شد.")

    return batch, has_more, newest_id


def group_messages(messages: Sequence[Any]) -> List[List[Any]]:
    """پیام‌هایی که grouped_id یکسان دارند در یک «آلبوم» قرار می‌گیرند."""
    groups: List[List[Any]] = []
    for msg in messages:
        grouped_id = getattr(msg, "grouped_id", None)
        if grouped_id and groups and getattr(groups[-1][-1], "grouped_id", None) == grouped_id:
            groups[-1].append(msg)
        else:
            groups.append([msg])
    return groups


def drop_incomplete_tail(groups: List[List[Any]]) -> List[List[Any]]:
    """
    اگر آخرین گروه آلبوم باشد و تازه ارسال شده باشد، ممکن است هنوز بقیه‌ی
    آیتم‌هایش منتشر نشده باشد. آن را به اجرای بعد می‌سپاریم تا آلبوم نصفه ارسال نشود.
    """
    if not groups:
        return groups
    last = groups[-1]
    if not getattr(last[-1], "grouped_id", None):
        return groups
    newest = max((getattr(m, "date", None) for m in last if getattr(m, "date", None)), default=None)
    if newest is None:
        return groups
    now = utc_now()
    age = (now - newest).total_seconds()
    if age < ALBUM_SETTLE_SECONDS:
        log.info(
            "⏳ آلبوم %s هنوز تازه است (%.0f ثانیه). به اجرای بعد موکول شد تا کامل باشد.",
            getattr(last[-1], "grouped_id", "?"), age,
        )
        return groups[:-1]
    return groups


# =============================================================================
# ۷) امضای «کپشن امن» برای لاگ‌ها
# =============================================================================

def short(text: str, limit: int = 90) -> str:
    one_line = " ".join((text or "").split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


# =============================================================================
# ۸) مقصد تلگرام
# =============================================================================

class _VerbatimCaption:
    """
    یک ``parse_mode`` سفارشی برای Telethon که متن و Entityها را **بدون هیچ تغییری**
    برمی‌گرداند.

    چرا لازم است؟
    -------------
    در Telethon، مسیر «آلبوم» (``send_file`` با لیست فایل‌ها) پارامتر
    ``formatting_entities`` را فقط وقتی به کار می‌برد که آن را «لیستی از لیست‌ها»
    ببیند؛ اگر یک لیست ساده (یا لیست خالی) بدهیم، به
    ``_parse_message_text(caption, parse_mode)`` می‌افتد و چون
    ``parse_mode=()`` به معنی «حالت پیش‌فرض کلاینت» است، **Markdown** روی کپشن
    اجرا می‌شود. نتیجه: نمادهای ``*`` و ``_`` و ``[متن](لینک)`` از متن حذف
    می‌شوند و Entityهای اصلی از دست می‌روند.

    راه‌حل مستند Telethon: یک ``parse_mode`` سفارشی با متد ``parse`` بسازیم که
    همان متن و همان Entityها را برگرداند. آن‌وقت متن کپشن **دقیقاً** همان چیزی
    می‌ماند که هست (هیچ ستاره‌ای پاک نمی‌شود) و لینک/بولد اصلی حفظ می‌شود.

    ارجاع: ``TelegramClient.send_file`` → ``_send_album`` → ``_parse_message_text``
    """

    def __init__(self) -> None:
        self._texts: List[str] = []
        self._entities: List[List[Any]] = []
        self._index = 0

    def for_albums(self, captions: Sequence[Tuple[str, Sequence[Any]]]) -> "_VerbatimCaption":
        """آماده‌سازی برای یک آلبوم: کپشن آیتم اول + کپشن‌های خالی بعدی."""
        self._texts = [text for text, _ in captions]
        self._entities = [list(ents) for _, ents in captions]
        self._index = 0
        return self

    def parse(self, text: str) -> Tuple[str, List[Any]]:
        index = self._index
        self._index += 1

        if index < len(self._texts) and self._texts[index] == text:
            return text, list(self._entities[index])

        # اگر متن با آنچه انتظار داشتیم یکی نبود، متن را سالم برمی‌گردانیم
        # ولی Entity نمی‌سازیم (بهتر از خراب کردن متن).
        for i, expected in enumerate(self._texts):
            if expected == text:
                return text, list(self._entities[i])
        return text, []

    def unparse(self, text: str, entities: Optional[Sequence[Any]] = None) -> str:
        return text


class TelegramDestination:
    """
    ارسال به کانال تلگرام.

    راه اصلی: ارسال «مرجع» مدیا (بدون آپلود مجدد).
    اگر تلگرام اجازه نداد (محتوای محافظت‌شده/محدود): دانلود و آپلود مجدد.
    """

    name = "تلگرام"
    state_key = "last_id_telegram"

    def __init__(self, client: TelegramClient, target: Any):
        self.client = client
        self.target = target

    async def _throttle(self) -> None:
        """وقفه‌ی کوتاه بین ارسال‌ها (کاهش ریسک محدودیت اکانت)."""
        if TG_SEND_DELAY > 0:
            await asyncio.sleep(TG_SEND_DELAY)

    # ---- متن ------------------------------------------------------------
    async def send_text(self, caption: Caption) -> None:
        for chunk_text, chunk_entities in split_text_with_entities(
            caption.text, caption.entities, TG_TEXT_LIMIT
        ):
            await self._throttle()
            await self.client.send_message(
                self.target,
                chunk_text,
                formatting_entities=chunk_entities,
                link_preview=True,
                # parse_mode=None → Telethon هرگز Markdown/HTML را روی متن اجرا نکند
                parse_mode=None,
            )

    # ---- تک‌مدیا --------------------------------------------------------
    async def send_single(self, msg: Any, kind: str, caption: Caption) -> None:
        if kind == KIND_STICKER:
            if not caption.is_empty:
                log.info("ℹ️ [تلگرام] استیکر بدون کپشن ارسال می‌شود (طبق تنظیمات).")
            await self._send_by_reference(msg.media)
            return

        # caption=None یعنی «هیچ کپشنی نفرست» (اگر خالی "" بفرستیم، تلگرام یک
        # کپشن خالی می‌سازد که پست را خراب می‌کند).
        caption_text = caption.text if caption.text else None

        if u16_len(caption.text) <= TG_CAPTION_LIMIT:
            await self._send_by_reference(msg.media, caption_text, caption.entities if caption_text else [])
        else:
            log.info(
                "ℹ️ [تلگرام] کپشن طولانی است (%s کاراکتر > %s). مدیا بدون کپشن و متن جداگانه ارسال می‌شود.",
                u16_len(caption.text), TG_CAPTION_LIMIT,
            )
            await self._send_by_reference(msg.media)
            await self.send_text(caption)

    async def _send_by_reference(self, media: Any, caption: Optional[str] = None, entities: Optional[List[Any]] = None) -> None:
        await self._throttle()
        try:
            await self.client.send_file(
                self.target,
                media,
                caption=caption,
                formatting_entities=list(entities or []),
                # مهم: بدون این، Telethon وقتی Entity خالی باشد متن را با
                # Markdown تفسیر می‌کند و ستاره/آندرلاین‌های کپشن پاک می‌شوند.
                parse_mode=None,
            )
        except errors.FloodWaitError:
            raise
        except Exception as exc:
            log.warning(
                "⚠️ [تلگرام] ارسال مستقیم مدیا ممکن نشد (%s: %s). تلاش با دانلود و آپلود مجدد...",
                exc.__class__.__name__, str(exc)[:180],
            )
            await self._send_by_upload([media], caption, entities or [])

    # ---- آلبوم ----------------------------------------------------------
    async def send_album(self, msgs: Sequence[Any], caption: Caption) -> None:
        files = [m.media for m in msgs]
        if u16_len(caption.text) <= TG_CAPTION_LIMIT:
            await self._album_with_fallback(files, caption.text or None, caption.entities if caption.text else [])
        else:
            log.info(
                "ℹ️ [تلگرام] کپشن آلبوم طولانی است (%s > %s). آلبوم بدون کپشن و متن جداگانه ارسال می‌شود.",
                u16_len(caption.text), TG_CAPTION_LIMIT,
            )
            await self._album_with_fallback(files, None, [])
            await self.send_text(caption)

    async def _album_with_fallback(self, files: Sequence[Any], caption: Optional[str], entities: List[Any]) -> None:
        try:
            await self._send_album_verbatim(list(files), caption, list(entities))
            return
        except errors.FloodWaitError:
            raise
        except Exception as exc:
            log.warning(
                "⚠️ [تلگرام] ارسال آلبوم مستقیم ممکن نشد (%s: %s). تلاش با دانلود و آپلود مجدد...",
                exc.__class__.__name__, str(exc)[:180],
            )
        await self._send_by_upload(list(files), caption, entities)

    async def _send_album_verbatim(self, files: Sequence[Any], caption: Optional[str], entities: List[Any]) -> None:
        """
        آلبوم را می‌فرستد و مطمئن می‌شود کپشن **بدون هیچ تغییری** برسد.

        چرا پارامترهای عجیب؟
        -------------------
        Telethon در ``send_file`` با لیست فایل‌ها، ``formatting_entities`` را
        فقط وقتی معتبر می‌داند که «لیستی از لیست‌ها» باشد. اگر یک لیست ساده بدهیم،
        به ``_parse_message_text(caption, parse_mode)`` می‌افتد و چون
        ``parse_mode=()`` یعنی «پیش‌فرض کلاینت» (Markdown)، نمادهای ``*``/``_``
        از کپشن پاک می‌شوند. پس:

          * ``formatting_entities`` را به شکل ``[[]]`` می‌دهیم (لیستِ لیست)،
          * و ``parse_mode`` را یک شیء با متد ``parse`` می‌دهیم که متن و
            Entityهای **اصلی** را عیناً برمی‌گرداند.

        نتیجه: لینک/بولد/ایتالیک کپشن آلبوم حفظ می‌شود و متن هرگز خراب نمی‌شود.
        """
        if caption:
            parser = _VerbatimCaption().for_albums([
                (caption, entities),
                ("", []),  # Telethon برای بقیه‌ی آیتم‌های آلبوم
            ])
            await self.client.send_file(
                self.target,
                list(files),
                caption=[caption, ""],
                formatting_entities=[list(entities), []],
                parse_mode=parser,
            )
        else:
            # آلبوم بدون کپشن: هیچ Entity و هیچ parse_mode لازم نیست
            await self.client.send_file(
                self.target,
                list(files),
                caption=None,
                parse_mode=None,
            )

    # ---- دانلود و آپلود مجدد --------------------------------------------
    async def _send_by_upload(self, medias: Sequence[Any], caption: Optional[str], entities: List[Any]) -> None:
        await self._throttle()
        with tempfile.TemporaryDirectory(prefix="tg_reupload_") as tmp:
            paths = []
            attributes_list: List[Optional[List[Any]]] = []
            for i, media in enumerate(medias):
                path = await self.client.download_media(media, file=os.path.join(tmp, f"item_{i}"))
                if not path:
                    raise RuntimeError("دانلود مدیا از تلگرام ناموفق بود (فایل در دسترس نیست).")
                paths.append(path)
                # ویژگی‌های اصلی (ویس/ویدیومسیج/گیف/نام فایل) را حفظ می‌کنیم
                doc = getattr(media, "document", None)
                attributes_list.append(list(doc.attributes) if doc is not None else None)

            if len(paths) == 1:
                await self.client.send_file(
                    self.target,
                    paths[0],
                    caption=caption,
                    formatting_entities=entities,
                    attributes=attributes_list[0],
                    parse_mode=None,
                )
                return

            # آلبوم: باید حتماً «یک آلبوم» برسد، پس همه را با هم می‌فرستیم.
            if caption:
                parser = _VerbatimCaption().for_albums([
                    (caption, entities),
                    ("", []),
                ])
                await self.client.send_file(
                    self.target,
                    paths,
                    caption=[caption, ""],
                    formatting_entities=[list(entities), []],
                    parse_mode=parser,
                )
            else:
                await self.client.send_file(
                    self.target,
                    paths,
                    caption=None,
                    parse_mode=None,
                )


# =============================================================================
# ۹) مقصد روبیکا (API رسمی بات روبیکا)
#     مستندات: https://rubika.ir/botapi   (فقط Endpointهای رسمی)
# =============================================================================

class RubikaError(Exception):
    def __init__(self, method: str, detail: str, *, status_code: Optional[int] = None,
                 status: str = "", transient: bool = False):
        super().__init__(detail)
        self.method = method
        self.detail = detail
        self.status_code = status_code
        self.status = status
        self.transient = transient

    def __str__(self) -> str:
        parts = [f"method={self.method}"]
        if self.status_code is not None:
            parts.append(f"http={self.status_code}")
        if self.status:
            parts.append(f"status={self.status}")
        parts.append(self.detail)
        return " | ".join(parts)


TRANSIENT_STATUS_CODES = {
    "TOO_REQUESTS", "TOO_MANY_REQUESTS", "TOO_REQUEST", "FLOOD", "RATE_LIMIT",
    "SERVER_ERROR", "INTERNAL_ERROR", "TRY_AGAIN", "TEMPORARY_ERROR",
}


def make_rubika_session() -> aiohttp.ClientSession:
    """
    یک ClientSession برای روبیکا می‌سازد (با پروکسی، اگر RUBIKA_PROXY تنظیم شده باشد).

    ⚠️ چرا پروکسی لازم می‌شود؟
    -------------
    سرورهای روبیکا معمولاً به درخواست‌هایی که از **خارج ایران** می‌آیند
    هیچ پاسخی نمی‌دهند: اتصال TCP برقرار می‌شود یا می‌شود و بعد
    ``ConnectionTimeoutError`` می‌گیریم. GitHub Actions در آمریکا/اروپا اجرا می‌شود،
    پس بدون یک «راه خروج ایرانی» (پروکسی/تانل) روبیکا جواب نمی‌دهد.

    پشتیبانی از http/https و socks5 (اگر ``aiohttp-socks`` نصب باشد).
    """
    if not RUBIKA_PROXY:
        return aiohttp.ClientSession()

    log.info("🌐 [روبیکا] استفاده از پروکسی: %s", re.sub(r"//[^@]*@", "//***@", RUBIKA_PROXY))

    if RUBIKA_PROXY.lower().startswith("socks"):
        try:
            from aiohttp_socks import ProxyConnector  # type: ignore
        except ImportError:  # pragma: no cover
            log.error(
                "❌ پروکسی socks نیاز به بسته‌ی aiohttp-socks دارد. "
                "یا از پروکسی http استفاده کنید یا aiohttp-socks را نصب کنید."
            )
            raise
        return aiohttp.ClientSession(connector=ProxyConnector.from_url(RUBIKA_PROXY))

    return aiohttp.ClientSession(proxy=RUBIKA_PROXY)


class RubikaBotAPI:
    """
    کلاینت کوچک برای API رسمی روبیکا.

    همه‌ی درخواست‌ها:  POST https://botapi.rubika.ir/v3/{token}/{method}
      * sendMessage  →  {chat_id, text, metadata?}
      * requestSendFile → {type: "Image"|"Video"|"Gif"|"Voice"|"Music"|"File"} → {upload_url}
      * upload (multipart/form-data با فیلد file) → {file_id}
      * sendFile → {chat_id, file_id, text?, metadata?}
    """

    BASE = "https://botapi.rubika.ir/v3"

    def __init__(self, token: str, session: aiohttp.ClientSession):
        self._token = token
        self._session = session

    # هرگز توکن را در لاگ‌ها چاپ نکنیم
    def __repr__(self) -> str:  # pragma: no cover
        return "RubikaBotAPI(token=***)"

    def _url(self, method: str) -> str:
        return f"{self.BASE}/{self._token}/{method}"

    async def call(self, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = payload or {}
        last_error: Optional[RubikaError] = None

        for attempt in range(1, RB_RETRIES + 1):
            try:
                timeout = aiohttp.ClientTimeout(total=180, connect=30)
                async with self._session.post(self._url(method), json=payload, timeout=timeout) as resp:
                    status_code = resp.status
                    raw = await resp.text()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                unreachable = isinstance(
                    exc, (asyncio.TimeoutError, aiohttp.ServerTimeoutError,
                          aiohttp.ConnectionTimeoutError, aiohttp.ClientConnectorError)
                    if hasattr(aiohttp, "ConnectionTimeoutError") else
                    (asyncio.TimeoutError, aiohttp.ServerTimeoutError)
                )
                detail = f"خطای شبکه: {exc.__class__.__name__}: {exc}"
                if unreachable and not RUBIKA_PROXY:
                    detail += (
                        " | ❗ سرور روبیکا به درخواست‌های خارج از ایران پاسخ نمی‌دهد. "
                        "اگر این برنامه روی GitHub Actions (خارج ایران) اجرا می‌شود، "
                        "باید RUBIKA_PROXY را روی یک پروکسی/تانل با خروجی ایران تنظیم کنید."
                    )
                last_error = RubikaError(method, detail, transient=True)
                log.warning("⚠️ [روبیکا] %s — تلاش %s/%s", last_error, attempt, RB_RETRIES)
                await asyncio.sleep(min(2 ** attempt, 20))
                continue

            body: Any
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = None

            if not isinstance(body, dict):
                last_error = RubikaError(
                    method, f"پاسخ غیر JSON: {raw[:200]!r}", status_code=status_code,
                    transient=(status_code >= 500),
                )
                if last_error.transient and attempt < RB_RETRIES:
                    await asyncio.sleep(min(2 ** attempt, 20))
                    continue
                raise last_error

            status = str(body.get("status") or "")
            status_det = str(body.get("status_det") or "")

            if status_code == 200 and status.upper() == "OK":
                data = body.get("data")
                return data if isinstance(data, dict) else {}

            transient = status_code == 429 or status_code >= 500 or status_det.upper() in TRANSIENT_STATUS_CODES
            last_error = RubikaError(
                method,
                f"پاسخ ناموفق: {json.dumps(body, ensure_ascii=False)[:400]}",
                status_code=status_code,
                status=status_det or status,
                transient=transient,
            )
            if transient and attempt < RB_RETRIES:
                delay = min(2 ** attempt, 30)
                log.warning("⚠️ [روبیکا] خطای موقت (%s). %.0f ثانیه صبر و تلاش دوباره...", status_det or status_code, delay)
                await asyncio.sleep(delay)
                continue
            raise last_error

        raise last_error or RubikaError(method, "نامشخص", transient=True)

    # ---- متدهای رسمی ----------------------------------------------------
    async def get_me(self) -> Dict[str, Any]:
        data = await self.call("getMe")
        bot = data.get("bot")
        return bot if isinstance(bot, dict) else data

    async def get_chat(self, chat_id: str) -> Dict[str, Any]:
        data = await self.call("getChat", {"chat_id": chat_id})
        chat = data.get("chat")
        return chat if isinstance(chat, dict) else data

    async def send_message(self, chat_id: str, text: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"chat_id": chat_id, "text": text}
        if metadata and metadata.get("meta_data_parts"):
            payload["metadata"] = metadata
        await self.call("sendMessage", payload)

    async def request_send_file(self, file_type: str) -> str:
        data = await self.call("requestSendFile", {"type": file_type})
        url = data.get("upload_url")
        if not url:
            raise RubikaError("requestSendFile", f"upload_url برنگشت: {data}")
        return str(url)

    async def upload_file(self, path: str, file_type: str) -> str:
        """مرحله‌ی آپلود: requestSendFile → POST multipart → file_id"""
        last_error: Optional[Exception] = None
        for attempt in range(1, 3):
            upload_url = await self.request_send_file(file_type)  # هر بار آدرس تازه
            filename = os.path.basename(path)
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            try:
                timeout = aiohttp.ClientTimeout(total=600, connect=30)
                # آدرس آپلود از خود روبیکا می‌آید؛ اگر پروکسی تنظیم شده باشد،
                # آپلود هم باید از همان مسیر (خروجی ایران) برود.
                proxy_kw = {} if not RUBIKA_PROXY or RUBIKA_PROXY.lower().startswith("socks") \
                    else {"proxy": RUBIKA_PROXY}
                with open(path, "rb") as fh:
                    form = aiohttp.FormData()
                    form.add_field("file", fh, filename=filename, content_type=content_type)
                    async with self._session.post(
                        upload_url, data=form, timeout=timeout, **proxy_kw
                    ) as resp:
                        status_code = resp.status
                        raw = await resp.text()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                last_error = RubikaError("uploadFile", f"خطای آپلود: {exc.__class__.__name__}: {exc}", transient=True)
                log.warning("⚠️ [روبیکا] آپلود ناموفق (تلاش %s/2): %s", attempt, last_error)
                await asyncio.sleep(3)
                continue

            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}

            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            file_id = data.get("file_id")
            if status_code == 200 and file_id:
                return str(file_id)

            last_error = RubikaError(
                "uploadFile",
                f"پاسخ ناموفق: {json.dumps(body, ensure_ascii=False)[:300]}",
                status_code=status_code,
                status=str(body.get("status_det") or body.get("status") or ""),
                transient=status_code >= 500 or status_code == 429,
            )
            log.warning("⚠️ [روبیکا] آپلود ناموفق (تلاش %s/2): %s", attempt, last_error)
            await asyncio.sleep(3)
        raise last_error or RubikaError("uploadFile", "نامشخص")

    async def send_file(self, chat_id: str, file_id: str, text: str = "",
                        metadata: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"chat_id": chat_id, "file_id": file_id}
        if text:
            payload["text"] = text
        if metadata and metadata.get("meta_data_parts"):
            payload["metadata"] = metadata
        await self.call("sendFile", payload)


# --- تبدیل Entityهای تلگرام به متادیتای روبیکا ---------------------------------

def entities_to_rubika_metadata(text: str, entities: Sequence[Any]) -> Optional[Dict[str, Any]]:
    """
    فرمت‌دهی تلگرام (بولد/ایتالیک/لینک/...) را به فرمت متادیتای رسمی روبیکا تبدیل می‌کند.

    ساختار: {"meta_data_parts": [{"type": "Bold", "from_index": .., "length": ..}, ...]}
    from_index/length بر حسب واحد UTF-16 است.

    هشتگ‌ها و منشن‌های متنی عمداً «متن ساده» می‌مانند (روبیکا معادل ندارد).
    """
    total = u16_len(text)
    parts: List[Dict[str, Any]] = []

    for e in entities:
        start, end = entity_range_u16(e)
        if start < 0 or end <= start or end > total:
            continue
        length = end - start
        part: Optional[Dict[str, Any]] = None

        if isinstance(e, types.MessageEntityBold):
            part = {"type": "Bold"}
        elif isinstance(e, types.MessageEntityItalic):
            part = {"type": "Italic"}
        elif isinstance(e, types.MessageEntityUnderline):
            part = {"type": "Underline"}
        elif isinstance(e, types.MessageEntityStrike):
            part = {"type": "Strike"}
        elif isinstance(e, types.MessageEntitySpoiler):
            part = {"type": "Spoiler"}
        elif isinstance(e, types.MessageEntityCode):
            part = {"type": "Mono"}
        elif isinstance(e, types.MessageEntityPre):
            part = {"type": "Pre"}
        elif isinstance(e, types.MessageEntityBlockquote):
            part = {"type": "Quote"}
        elif isinstance(e, types.MessageEntityTextUrl):
            url = (getattr(e, "url", "") or "").strip()
            if _is_allowed_link(url):
                part = {"type": "Link", "link_url": url}
        elif isinstance(e, types.MessageEntityUrl):
            url = substring_u16(text, start, length).strip()
            if _is_allowed_link(url):
                part = {"type": "Link", "link_url": url}
        # بقیه (هشتگ، منشن، ایمیل، شماره، ایموجی سفارشی، ...) → متن ساده

        if part is None:
            continue

        part["from_index"] = start
        part["length"] = length
        parts.append(part)

    if not parts:
        return None

    if len(parts) > RB_METADATA_MAX_PARTS:
        log.info("ℹ️ [روبیکا] تعداد قطعه‌های فرمت‌دهی زیاد است (%s)؛ %s قطعه‌ی اول ارسال می‌شود.",
                 len(parts), RB_METADATA_MAX_PARTS)
        parts = parts[:RB_METADATA_MAX_PARTS]

    return {"meta_data_parts": parts}


def _is_allowed_link(url: str) -> bool:
    lowered = url.lower()
    return lowered.startswith(("http://", "https://", "mailto:", "tel:", "rubika://"))


class RubikaDestination:
    """
    ارسال به کانال روبیکا.

    * متن: sendMessage
    * مدیا: دانلود از تلگرام → requestSendFile → upload → sendFile
    * آلبوم: روبیکا «آلبوم» واقعی ندارد؛ آیتم‌ها به ترتیب و جداگانه ارسال
      می‌شوند و کپشن فقط روی آیتم اول می‌رود.
    """

    name = "روبیکا"
    state_key = "last_id_rubika"

    KIND_TO_RUBIKA_TYPE = {
        KIND_PHOTO: "Image",
        KIND_VIDEO: "Video",
        KIND_VIDEO_NOTE: "Video",
        KIND_ANIMATION: "Gif",
        KIND_VOICE: "Voice",
        KIND_AUDIO: "Music",
        KIND_DOCUMENT: "File",
    }

    def __init__(self, api: RubikaBotAPI, channel_id: str, tg_client: TelegramClient):
        self.api = api
        self.channel_id = channel_id
        self.tg = tg_client

    # ---- متن ------------------------------------------------------------
    async def send_text(self, caption: Caption) -> None:
        for chunk_text, chunk_entities in split_text_with_entities(
            caption.text, caption.entities, RB_TEXT_LIMIT
        ):
            metadata = entities_to_rubika_metadata(chunk_text, chunk_entities)
            await self._throttle()
            await self.api.send_message(self.channel_id, chunk_text, metadata)

    async def _throttle(self) -> None:
        if RB_SEND_DELAY > 0:
            await asyncio.sleep(RB_SEND_DELAY)

    # ---- تک‌مدیا --------------------------------------------------------
    async def send_single(self, msg: Any, kind: str, caption: Caption) -> None:
        if kind == KIND_STICKER:
            log.info("ℹ️ [روبیکا] استیکر پشتیبانی نمی‌شود → رد شد (طبق تنظیمات).")
            return

        caption_text = caption.text if u16_len(caption.text) <= RB_CAPTION_LIMIT else ""
        if caption_text != caption.text:
            log.info(
                "ℹ️ [روبیکا] کپشن طولانی است (%s > %s). فایل بدون کپشن و متن جداگانه ارسال می‌شود.",
                u16_len(caption.text), RB_CAPTION_LIMIT,
            )

        sent = await self._send_media(msg, kind, caption_text, caption.entities)

        if sent and caption_text != caption.text:
            await self.send_text(caption)

    async def _send_media(
        self,
        msg: Any,
        kind: str,
        caption_text: str,
        caption_entities: Optional[Sequence[Any]] = None,
    ) -> bool:
        """
        یک فایل را در روبیکا می‌فرستد.
        اگر فایل از سقف روبیکا بزرگ‌تر باشد، فقط برای روبیکا رد می‌شود (False)
        و بقیه‌ی پست‌ها ادامه پیدا می‌کنند.
        """
        file_info = getattr(msg, "file", None)
        size = getattr(file_info, "size", None)
        original_name = (getattr(file_info, "name", None) or "").strip()
        rubika_type = self.KIND_TO_RUBIKA_TYPE.get(kind, "File")

        # نام نمایشی فایل (برای پیام‌های غیرسند، نام اصلی معمولاً وجود ندارد)
        if not original_name:
            original_name = f"{rubika_type.lower()}_{msg.id}"

        limit = RB_IMAGE_LIMIT if rubika_type == "Image" else RB_FILE_LIMIT
        if isinstance(size, int) and size > limit:
            log.warning(
                "⏭️ [روبیکا] فایل «%s» (%s) حجمش %.2f مگابایت است و از سقف %s مگابایتی روبیکا بیشتر است "
                "→ فقط برای روبیکا رد شد (در تلگرام ارسال شده است).",
                original_name, describe_kind(kind), size / 1024 / 1024, round(limit / 1024 / 1024),
            )
            return False

        with tempfile.TemporaryDirectory(prefix="rubika_") as tmp:
            actual_path = await self._download(msg, tmp, original_name)
            if not actual_path:
                raise RuntimeError("دانلود فایل از تلگرام ناموفق بود.")

            # نام فایل روی دیسک:
            #   * سند/فایل  → نام اصلی کاربر (با همان پسوند واقعی)
            #   * بقیه      → نامی که تلگرام بر اساس نوع واقعی محتوا انتخاب کرده
            upload_path = actual_path

            # فقط «ویس» به mp3 تبدیل می‌شود (تلگرام ویس را ogg/opus می‌فرستد و
            # روبیکا ویس را mp3 می‌خواهد).
            # موسیقی/فایل صوتی **بدون تغییر** آپلود می‌شود تا کیفیت، عنوان و
            # نام خواننده از دست نرود.
            if kind == KIND_VOICE:
                mp3_path = await _to_mp3(upload_path, tmp)
                if mp3_path:
                    upload_path = mp3_path
                    rubika_type = "Voice"

            try:
                file_id = await self.api.upload_file(upload_path, rubika_type)
            except RubikaError as exc:
                if rubika_type != "File":
                    log.warning(
                        "⚠️ [روبیکا] آپلود به‌عنوان «%s» ممکن نشد (%s). تلاش به‌عنوان «File»...",
                        rubika_type, str(exc)[:200],
                    )
                    file_id = await self.api.upload_file(upload_path, "File")
                else:
                    raise

            metadata = (
                entities_to_rubika_metadata(caption_text, caption_entities or [])
                if caption_text else None
            )
            await self._throttle()
            await self.api.send_file(self.channel_id, file_id, caption_text, metadata)
            return True

    async def _download(self, msg: Any, tmp: str, original_name: str) -> Optional[str]:
        """
        فایل را از تلگرام دانلود می‌کند.

        * برای «سند/فایل» نام اصلی کاربر را حفظ می‌کنیم (خواسته‌ی پروژه).
        * برای بقیه (عکس/ویدیو/ویس/…) مسیر «پوشه» می‌دهیم تا خودتلگرام
          نام و پسوند *واقعی* فایل را انتخاب کند (مثلاً jpg، mp4، ogg).
        """
        is_document = classify_message(msg) in (KIND_DOCUMENT,)
        if is_document and original_name:
            target: str = os.path.join(tmp, _safe_filename(original_name, original_name))
        else:
            target = tmp
        try:
            path = await self.tg.download_media(msg, file=target)
        except errors.FloodWaitError:
            raise
        except Exception as exc:
            log.error("❌ [روبیکا] دانلود رسانه‌ی پیام %s ناموفق بود: %s", msg.id, exc)
            return None
        return path

    # ---- آلبوم ----------------------------------------------------------
    async def send_album(self, msgs: Sequence[Any], caption: Caption) -> None:
        """
        روبیکا آلبوم واقعی ندارد. آیتم‌ها به ترتیب اصلی و پشت سر هم ارسال می‌شوند
        و کپشن فقط روی آیتم اول قرار می‌گیرد.
        """
        log.info("ℹ️ [روبیکا] این پست %s آیتم دارد؛ روبیکا آلبوم ندارد → تک‌تک و به ترتیب ارسال می‌شود.", len(msgs))

        caption_text = caption.text if u16_len(caption.text) <= RB_CAPTION_LIMIT else ""
        caption_used = False
        any_sent = False

        for msg in msgs:
            kind = classify_message(msg)
            if kind == KIND_STICKER:
                log.info("ℹ️ [روبیکا] استیکر داخل آلبوم پشتیبانی نمی‌شود → رد شد.")
                continue
            if kind.startswith("unsupported:"):
                log.info("⏭️ [روبیکا] آیتم %s پشتیبانی نمی‌شود (%s) → رد شد.", msg.id, unsupported_label(kind))
                continue

            text_for_item = ""
            entities_for_item: List[Any] = []
            if not caption_used and caption_text:
                text_for_item = caption_text
                entities_for_item = list(caption.entities)
            sent = await self._send_media(msg, kind, text_for_item, entities_for_item)
            any_sent = any_sent or sent
            if sent and text_for_item:
                caption_used = True

        # اگر کپشن روی هیچ آیتمی نرفت (مثلاً کپشن طولانی بود یا آیتم اول رد شد)
        if any_sent and caption.text and not caption_used:
            await self.send_text(caption)


def _safe_filename(name: str, fallback: str) -> str:
    """
    نام فایل را برای استفاده روی دیسک امن می‌کند (بدون مسیر/کاراکتر خطرناک).
    اگر name خالی یا نامعتبر بود، از fallback استفاده می‌شود.
    """
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"/\\|?*\x00')
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = os.path.basename((fallback or "").replace("\\", "/")) or "file"
        cleaned = "".join(ch for ch in cleaned if ch.isprintable() and ch not in '<>:"/\\|?*\x00')
        cleaned = cleaned.strip(" .") or "file"
    if len(cleaned) > 120:
        stem, ext = os.path.splitext(cleaned)
        cleaned = stem[:110] + ext[:10]
    return cleaned


async def _to_mp3(path: str, tmp: str) -> Optional[str]:
    """
    اگر فایل mp3 نیست و ffmpeg نصب است، آن را به mp3 تبدیل می‌کند.
    (ویس‌های تلگرام ogg/opus هستند و روبیکا ویس را mp3 می‌خواهد.)
    """
    if path.lower().endswith(".mp3"):
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.info("ℹ️ [روبیکا] ffmpeg نصب نیست؛ فایل صوتی بدون تبدیل ارسال می‌شود.")
        return None
    out_path = os.path.join(tmp, os.path.splitext(os.path.basename(path))[0] + ".mp3")

    def _convert() -> bool:
        result = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", path, "-vn", "-acodec", "libmp3lame", "-q:a", "4", out_path],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            log.warning("⚠️ [روبیکا] تبدیل به mp3 ناموفق بود: %s", (result.stderr or "")[:200])
            return False
        return True

    ok = await asyncio.to_thread(_convert)
    return out_path if ok else None


# =============================================================================
# ۱۰) منطق اصلی: پردازش مستقل هر مقصد
# =============================================================================

@dataclass
class RunContext:
    client: TelegramClient
    source: Any
    deadline: datetime
    state: Dict[str, Any]

    def time_left(self) -> float:
        return (self.deadline - utc_now()).total_seconds()


async def deliver_with_flood_wait(deliver, group: Sequence[Any], destination_name: str) -> None:
    """
    FloodWait تلگرام را مدیریت می‌کند: دقیقاً به اندازه‌ی لازم صبر می‌کنیم و
    دوباره تلاش می‌کنیم. اگر باز هم FloodWait بدهد، خطا بالا می‌رود.
    """
    while True:
        try:
            await deliver(group)
            return
        except errors.FloodWaitError as exc:
            wait_seconds = int(getattr(exc, "seconds", 0)) + 2
            if wait_seconds > MAX_RUNTIME_SECONDS // 2:
                log.error(
                    "⏳ [%s] تلگرام می‌گوید %s ثانیه صبر کنید؛ بیشتر از تحمل این اجرا است.",
                    destination_name, wait_seconds,
                )
                raise
            log.warning(
                "⏳ [%s] تلگرام FloodWait داد: %s ثانیه صبر می‌کنیم و دوباره تلاش می‌کنیم.",
                destination_name, wait_seconds,
            )
            await asyncio.sleep(wait_seconds)


def _failure_state_slot(state: Dict[str, Any], state_key: str) -> Dict[str, Any]:
    """
    «شمارنده‌ی شکست» مخصوص هر مقصد را از state.json می‌خواند.

    ساختار:
        "failures": {
            "last_id_telegram": {"post_id": 4821, "count": 2, "last_error": "..."},
            "last_id_rubika":   {"post_id": 4821, "count": 1, "last_error": "..."}
        }
    """
    failures = state.get("failures")
    if not isinstance(failures, dict):
        failures = {}
        state["failures"] = failures
    slot = failures.get(state_key)
    if not isinstance(slot, dict):
        slot = {}
        failures[state_key] = slot
    return slot


def record_post_failure(state: Dict[str, Any], state_key: str, post_id: int, error: str) -> int:
    """یک شکست برای پست جاری ثبت می‌کند و تعداد شکست‌های پشت‌سرهم را برمی‌گرداند."""
    slot = _failure_state_slot(state, state_key)
    if slot.get("post_id") != post_id:
        slot.clear()
        slot["post_id"] = post_id
        slot["count"] = 0
    slot["count"] = int(slot.get("count") or 0) + 1
    slot["last_error"] = str(error)[:300]
    return slot["count"]


def clear_post_failure(state: Dict[str, Any], state_key: str) -> None:
    """بعد از موفقیت، شمارنده‌ی شکست صفر می‌شود."""
    slot = _failure_state_slot(state, state_key)
    if slot:
        slot.clear()


async def process_destination(ctx: RunContext, deliver, state_key: str, name: str) -> int:
    """
    برای یک مقصد: پیام‌های جدید را می‌خواند و به ترتیب ارسال می‌کند.
    در صورت خطا، همان‌جا متوقف می‌شود و last_id روی آخرین پست موفق می‌ماند.
    """
    last_id = int(ctx.state.get(state_key) or 0)

    cursor = last_id  # آخرین شناسه‌ای که برای این مقصد «قطعی» شده است
    processed = 0
    has_more = True

    while has_more:
        if ctx.time_left() <= 30:
            log.warning("⏰ [%s] زمان اجرا به پایان نزدیک است؛ ادامه به اجرای بعد موکول شد.", name)
            break

        messages, has_more, _ = await fetch_new_messages(ctx.client, ctx.source, cursor)
        if not messages:
            if processed == 0:
                log.info("✅ [%s] پست جدیدی نیست (last_id=%s).", name, cursor)
            break

        groups = drop_incomplete_tail(group_messages(messages))
        if not groups:
            # تنها گروه موجود، یک آلبوم تازه بود که به اجرای بعد موکول شد.
            log.info("⏳ [%s] همه‌ی پست‌های جدید آلبومِ ناقص بودند؛ به اجرای بعد موکول شد.", name)
            break

        log.info(
            "📥 [%s] %s پست جدید پیدا شد (از پیام %s تا %s)%s.",
            name, len(groups), messages[0].id, messages[-1].id,
            " — بقیه در اجرای بعدی" if has_more else "",
        )

        stop = False
        for index, group in enumerate(groups, start=1):
            if ctx.time_left() <= 30:
                log.warning("⏰ [%s] زمان اجرا به پایان نزدیک است؛ ادامه به اجرای بعد موکول شد.", name)
                stop = True
                break

            group_last_id = max(m.id for m in group)
            kinds = [classify_message(m) for m in group]
            preview = caption_for_group(group)
            log.info(
                "📤 [%s] (پست %s) پیام %s | نوع: %s | متن: %s",
                name, index, group_last_id,
                " + ".join(sorted({describe_kind(k) for k in kinds})),
                short(preview.text) or "(بدون متن)",
            )

            if all(k == "service" for k in kinds):
                log.info("⏭️ [%s] پیام سیستمی است → رد شد.", name)
                cursor = group_last_id
                ctx.state[state_key] = cursor
                continue

            try:
                await deliver_with_flood_wait(deliver, group, name)
            except errors.FloodWaitError:
                log.error(
                    "❌ [%s] FloodWait طولانی؛ این مقصد در این اجرا متوقف شد. "
                    "پست %s در اجرای بعد دوباره تلاش می‌شود.", name, group_last_id,
                )
                stop = True
                break
            except Exception as exc:
                error_text = f"{exc.__class__.__name__}: {exc}"
                failures = record_post_failure(ctx.state, state_key, group_last_id, error_text)

                log.error("❌ [%s] ارسال پست %s ناموفق بود: %s", name, group_last_id, error_text)
                log.error("   متن خطا (برای پشتیبانی):\n%s", traceback.format_exc(limit=6))

                if failures < MAX_POST_FAILURES:
                    log.error(
                        "   ⛔ این مقصد در همین اجرا متوقف شد (شکست %s از %s). last_id روی %s می‌ماند؛ "
                        "اجرای بعدی از همین پست ادامه می‌دهد.",
                        failures, MAX_POST_FAILURES, cursor,
                    )
                    if group_last_id in (cursor + 1, cursor) or cursor == 0:
                        log.error(
                            "   💡 نکته: این خطا روی «اولین» پستِ جدید رخ داده؛ یعنی تا وقتی مشکل "
                            "حل نشود، این مقصد جلو نمی‌رود. متن خطا را بخوانید."
                        )
                    save_state(ctx.state, f"{name}: شکست پست {group_last_id}", force=True)
                    stop = True
                    break

                # ---- پست «مشکل‌دار»: بعد از MAX_POST_FAILURES بار، رد می‌شود ----
                log.error("=" * 70)
                log.error(
                    "🚫 [%s] پست %s در %s اجرای پشت‌سرهم ناموفق بود → برای همیشه رد می‌شود "
                    "تا بقیه‌ی پست‌ها منتشر شوند.",
                    name, group_last_id, MAX_POST_FAILURES,
                )
                log.error("   آخرین خطا: %s", error_text)
                log.error(
                    "   ℹ️ اگر می‌خواهید این پست بعداً دوباره تلاش شود: فایل state.json را باز کنید، "
                    "مقدار last_id_%s را به %s برگردانید و بخش failures را پاک کنید.",
                    "telegram" if state_key == "last_id_telegram" else "rubika",
                    group_last_id - 1,
                )
                log.error("=" * 70)

                clear_post_failure(ctx.state, state_key)
                cursor = group_last_id
                ctx.state[state_key] = cursor
                save_state(ctx.state, f"{name}: رد پست مشکل‌دار {cursor}", force=True)
                continue

            clear_post_failure(ctx.state, state_key)
            cursor = group_last_id
            ctx.state[state_key] = cursor
            processed += 1
            save_state(ctx.state, f"{name}: پست {cursor}", min_interval=30)
            log.info("✅ [%s] پست %s با موفقیت ارسال شد.", name, cursor)

        if stop:
            break

        # اگر cursor جلو نرفته باشد، حلقه‌ی بعدی همان پیام‌ها را می‌گیرد → حلقه‌ی بی‌پایان.
        # این حالت فقط وقتی رخ می‌دهد که هیچ گروهی در این دور پردازش نشده باشد.
        if cursor == last_id:
            break
        last_id = cursor

        # اگر در این دور فقط «پیام سیستمی/آلبوم ناقص» بود، has_more ممکن است true بماند
        # و دور بعدی از cursor جدید ادامه می‌دهد.

    return int(ctx.state.get(state_key) or 0)


def _usable_items(group: Sequence[Any], platform: str) -> List[Tuple[Any, str]]:
    """آیتم‌های قابل ارسال یک پست را جدا می‌کند و بقیه را لاگ می‌کند."""
    usable: List[Tuple[Any, str]] = []
    for msg in group:
        kind = classify_message(msg)
        if kind == "service":
            continue
        if kind.startswith("unsupported:"):
            log.info(
                "⏭️ [%s] پیام %s پشتیبانی نمی‌شود (%s) → رد شد.",
                platform, msg.id, unsupported_label(kind),
            )
            continue
        usable.append((msg, kind))
    return usable


def is_empty_text_only_post(usable: Sequence[Tuple[Any, str]], caption: Caption) -> bool:
    """
    آیا این پست «فقط متن» است و بعد از حذف فوتر کانال مبدأ خالی شده؟
    (یعنی پست صرفاً تبلیغ/امضای خود کانال مبدأ بود.)
    در این حالت پست در هیچ مقصدی ارسال نمی‌شود تا فقط امضای ما منتشر نشود.
    """
    if not usable:
        return False
    if any(kind != KIND_TEXT for _, kind in usable):
        return False
    return caption.had_only_footer or not caption.text.strip()


def make_telegram_deliver(dest: TelegramDestination):
    async def deliver(group: Sequence[Any]) -> None:
        usable = _usable_items(group, "تلگرام")
        if not usable:
            log.info("⏭️ [تلگرام] هیچ آیتم قابل ارسالی در این پست نبود → رد شد.")
            return

        caption = caption_for_group(group)

        if is_empty_text_only_post(usable, caption):
            log.info(
                "⏭️ [تلگرام] این پست فقط فوتر/امضای کانال مبدأ بود و بعد از پاک‌سازی خالی شد "
                "→ ارسال نشد (تا فقط امضای ما منتشر نشود)."
            )
            return

        # یک پیام تک
        if len(usable) == 1:
            msg, kind = usable[0]
            if kind == KIND_TEXT:
                await dest.send_text(caption)
            else:
                await dest.send_single(msg, kind, caption)
            return

        # چند آیتم → آلبوم  (آلبوم فقط رسانه می‌پذیرد: بدون استیکر و بدون متن)
        album_items = [(m, k) for m, k in usable if k not in (KIND_STICKER, KIND_TEXT)]
        stickers = [m for m, k in usable if k == KIND_STICKER]
        texts = [m for m, k in usable if k == KIND_TEXT]

        if texts:
            # در تلگرام آلبوم همیشه رسانه است؛ این حالت فقط برای اطمینان است.
            log.info("ℹ️ [تلگرام] %s پیام متنی در این گروه بود → جداگانه ارسال می‌شود.", len(texts))
            for text_msg in texts:
                await dest.send_text(caption_for_group([text_msg]))

        if len(album_items) > TG_ALBUM_MAX:
            log.info(
                "ℹ️ [تلگرام] آلبوم %s آیتم دارد؛ تلگرام حداکثر %s آیتم را در یک آلبوم می‌پذیرد → بقیه جداگانه ارسال می‌شوند.",
                len(album_items), TG_ALBUM_MAX,
            )

        main_chunks = [album_items[i:i + TG_ALBUM_MAX] for i in range(0, len(album_items), TG_ALBUM_MAX)]

        if main_chunks:
            first_chunk = main_chunks[0]
            if len(first_chunk) == 1:
                # بعد از حذف استیکرها فقط یک آیتم مانده
                msg, kind = first_chunk[0]
                await dest.send_single(msg, kind, caption)
            else:
                await dest.send_album([m for m, _ in first_chunk], caption)

            # بقیه‌ی تکه‌های آلبوم (فقط در آلبوم‌های خیلی بزرگ) بدون کپشن
            for chunk in main_chunks[1:]:
                if len(chunk) == 1:
                    msg, kind = chunk[0]
                    await dest.send_single(msg, kind, Caption("", []))
                else:
                    await dest.send_album([m for m, _ in chunk], Caption("", []))

        for sticker in stickers:
            await dest.send_single(sticker, KIND_STICKER, Caption("", []))

    return deliver


def make_rubika_deliver(dest: RubikaDestination):
    async def deliver(group: Sequence[Any]) -> None:
        usable = _usable_items(group, "روبیکا")
        if not usable:
            log.info("⏭️ [روبیکا] هیچ آیتم قابل ارسالی در این پست نبود → رد شد.")
            return

        caption = caption_for_group(group)

        if is_empty_text_only_post(usable, caption):
            log.info(
                "⏭️ [روبیکا] این پست فقط فوتر/امضای کانال مبدأ بود و بعد از پاک‌سازی خالی شد "
                "→ ارسال نشد (تا فقط امضای ما منتشر نشود)."
            )
            return

        if len(usable) == 1:
            msg, kind = usable[0]
            if kind == KIND_TEXT:
                await dest.send_text(caption)
            else:
                await dest.send_single(msg, kind, caption)
            return

        await dest.send_album([m for m, _ in usable], caption)

    return deliver


# =============================================================================
# ۱۱) خودآزمایی (self-test) — بدون ارسال هیچ پیامی
# =============================================================================

def _looks_unreachable(exc: BaseException) -> bool:
    """آیا این خطا یعنی «به سرور نرسیدیم» (نه اینکه سرور جواب رد داد)؟"""
    if isinstance(exc, asyncio.TimeoutError):
        return True
    unreachable_types = tuple(
        t for t in (
            getattr(aiohttp, "ServerTimeoutError", None),
            getattr(aiohttp, "ConnectionTimeoutError", None),
            getattr(aiohttp, "SocketTimeoutError", None),
            getattr(aiohttp, "ClientConnectorError", None),
        ) if t is not None
    )
    if isinstance(exc, unreachable_types):
        return True
    text = f"{exc.__class__.__name__}: {exc}".lower()
    return any(w in text for w in ("timeout", "timed out", "connection reset", "eof", "closed"))


async def rubika_preflight(session: aiohttp.ClientSession) -> Optional[str]:
    """
    قبل از هر کاری چک می‌کند که «آیا اصلاً می‌شود به botapi.rubika.ir وصل شد؟»

    اگر نه (مثلاً سرور خارج از ایران است)، پیام فارسیِ روشن برمی‌گرداند تا
    کاربر بداند مشکل «توکن» نیست، بلکه «مسیر شبکه» است.

    این کار باعث می‌شود self-test در چند ثانیه شکست بخورد، نه ۵ دقیقه.
    """
    timeout = aiohttp.ClientTimeout(total=15, connect=10)
    try:
        async with session.post(
            f"{RubikaBotAPI.BASE}/preflight/getMe", json={}, timeout=timeout
        ) as resp:
            await resp.read()
            return None
    except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
        # فقط «نرسیدن به سرور» را گزارش می‌کنیم؛ خطاهای دیگر (مثلاً توکن)
        # را می‌گذاریم مرحله‌ی بعد با پیام دقیق‌تر نشان بدهد.
        if not _looks_unreachable(exc):
            return None
    except Exception:
        return None

    return (
        "به سرور روبیکا (botapi.rubika.ir) دسترسی نداریم: درخواست‌ها timeout می‌شوند. "
        "این یعنی سروری که برنامه روی آن اجرا می‌شود نمی‌تواند به روبیکا وصل شود "
        "(روبیکا به IPهای خارج از ایران پاسخ نمی‌دهد). "
        "توکن و کانال شما احتمالاً درست هستند. "
        "راه‌حل: یک پروکسی/تانل با خروجی ایران بسازید و RUBIKA_PROXY را تنظیم کنید."
    )


async def run_self_test(cfg: Config) -> int:
    log.info("🔍 شروع خودآزمایی (هیچ پیامی ارسال نمی‌شود)...")
    problems = 0

    client = TelegramClient(StringSession(cfg.session_string), cfg.api_id, cfg.api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            log.error("❌ SESSION_STRING معتبر نیست یا منقضی شده. باید دوباره ساخته شود.")
            return 1
        me = await client.get_me()
        log.info("✅ تلگرام: با حساب %s (@%s) وارد شدیم.", getattr(me, "first_name", "?"), getattr(me, "username", "-"))

        try:
            source = await client.get_entity(cfg.source)
            log.info("✅ تلگرام: کانال مبدأ پیدا شد: %s (id=%s)", utils.get_display_name(source), source.id)
            last = await client.get_messages(source, limit=1)
            if last:
                log.info("   آخرین پیام کانال مبدأ: id=%s", last[0].id)
        except Exception as exc:
            problems += 1
            log.error("❌ تلگرام: دسترسی به کانال مبدأ ممکن نشد (%s). مطمئن شوید حساب کاربری عضو کانال است.", exc)

        try:
            target = await client.get_entity(cfg.target)
            log.info("✅ تلگرام: کانال مقصد پیدا شد: %s (id=%s)", utils.get_display_name(target), target.id)
        except Exception as exc:
            problems += 1
            log.error("❌ تلگرام: دسترسی به کانال مقصد ممکن نشد (%s). مطمئن شوید اکانت ادمین کانال است.", exc)
    finally:
        await client.disconnect()

    async with make_rubika_session() as session:
        reachable = await rubika_preflight(session)
        if reachable:
            problems += 1
            log.error("=" * 78)
            log.error("❌ روبیکا: %s", reachable)
            log.error("=" * 78)
            log.error("⚠️ خودآزمایی با %s مشکل تمام شد. پیام‌های بالا را بخوانید.", problems)
            return 1

        api = RubikaBotAPI(cfg.rubika_token, session)
        try:
            me = await api.get_me()
            log.info("✅ روبیکا: توکن بات درست است. نام بات: %s (@%s)", me.get("bot_title", "?"), me.get("username", "-"))
        except Exception as exc:
            problems += 1
            log.error("❌ روبیکا: توکن بات یا اتصال به API مشکل دارد: %s", exc)

        try:
            chat = await api.get_chat(cfg.rubika_channel)
            log.info("✅ روبیکا: کانال پیدا شد: %s", chat.get("chat_title") or chat.get("title") or chat)
        except Exception as exc:
            problems += 1
            log.error(
                "❌ روبیکا: کانال با شناسه‌ی %s پیدا نشد (%s). "
                "مطمئن شوید بات ادمین کانال است و RUBIKA_CHANNEL_ID درست است.",
                mask(cfg.rubika_channel), exc,
            )

    if problems:
        log.error("⚠️ خودآزمایی با %s مشکل تمام شد. پیام‌های بالا را بخوانید.", problems)
        return 1
    log.info("🎉 خودآزمایی موفق بود. همه‌چیز آماده است.")
    return 0


# =============================================================================
# ۱۲) main
# =============================================================================

async def amain() -> int:
    started_at = utc_now()
    cfg = load_config()
    self_test = "--self-test" in sys.argv

    log.info("=" * 78)
    log.info("🚀 شروع اجرا | %s", started_at.strftime("%Y-%m-%d %H:%M:%S UTC"))
    log.info("   مبدأ: %s", cfg.source)
    log.info("   مقصد تلگرام: %s", cfg.target)
    log.info("   مقصد روبیکا: %s", mask(str(cfg.rubika_channel)))
    log.info("   توکن روبیکا: %s (پنهان)", mask(cfg.rubika_token))
    log.info("=" * 78)

    if self_test:
        return await run_self_test(cfg)

    state = load_state()
    if keepalive_touch(state):
        save_state(state, "keepalive", force=True)
        log.info("💓 keepalive به‌روز شد (برای جلوگیری از غیرفعال شدن زمان‌بندی).")

    client = TelegramClient(StringSession(cfg.session_string), cfg.api_id, cfg.api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            log.error("❌ SESSION_STRING معتبر نیست. لطفاً با make_session.py یک SESSION_STRING جدید بسازید.")
            return 2

        try:
            source = await client.get_entity(cfg.source)
        except Exception as exc:
            log.error("❌ دسترسی به کانال مبدأ ممکن نشد: %s", exc)
            log.error("   بررسی کنید: نام کانال درست است؟ اکانت کاربری عضو کانال است؟")
            return 2

        # ---- اولین اجرا (برای هر مقصد جداگانه): فقط «نقطه شروع» ثبت می‌شود و
        #      پست‌های قدیمی کپی نمی‌شوند. این کار باعث می‌شود اگر مقصد روبیکا
        #      در اولین اجرا مشکل داشته باشد، هیچ پستی برای آن از دست نرود.
        fresh_telegram = state.get("last_id_telegram") is None
        fresh_rubika = state.get("last_id_rubika") is None
        if fresh_telegram or fresh_rubika:
            latest = await client.get_messages(source, limit=1)
            latest_id = latest[0].id if latest else 0
            if fresh_telegram:
                state["last_id_telegram"] = latest_id
            if fresh_rubika:
                state["last_id_rubika"] = latest_id
            save_state(state, "ثبت نقطه شروع", force=True)
            log.info(
                "🆕 اولین اجرا برای: %s → نقطه شروع روی پیام %s ثبت شد. "
                "پست‌های قدیمی کپی نمی‌شوند؛ از این به بعد فقط پست‌های جدید ارسال می‌شوند.",
                " و ".join(
                    n for n, f in (("تلگرام", fresh_telegram), ("روبیکا", fresh_rubika)) if f
                ),
                latest_id,
            )
            if fresh_telegram and fresh_rubika:
                await client.disconnect()
                log.info("✅ اجرای اول تمام شد. حالا یک پست تستی در کانال مبدأ بگذارید.")
                return 0

        ctx = RunContext(
            client=client,
            source=source,
            deadline=started_at + timedelta(seconds=MAX_RUNTIME_SECONDS),
            state=state,
        )

        tg_dest = TelegramDestination(client, cfg.target)
        tg_deliver = make_telegram_deliver(tg_dest)

        results: Dict[str, str] = {}

        # --- مقصد ۱: تلگرام -------------------------------------------------
        try:
            new_id = await process_destination(
                ctx, tg_deliver, "last_id_telegram", "تلگرام"
            )
            results["تلگرام"] = f"آخرین پست ارسال‌شده: {new_id}"
        except Exception as exc:
            log.error("❌ [تلگرام] خطای غیرمنتظره: %s: %s", exc.__class__.__name__, exc)
            log.error("%s", traceback.format_exc(limit=6))
            results["تلگرام"] = f"خطا (last_id={state.get('last_id_telegram')})"

        # --- مقصد ۲: روبیکا --------------------------------------------------
        try:
            async with make_rubika_session() as session:
                api = RubikaBotAPI(cfg.rubika_token, session)
                rb_dest = RubikaDestination(api, cfg.rubika_channel, client)
                rb_deliver = make_rubika_deliver(rb_dest)
                new_id = await process_destination(
                    ctx, rb_deliver, "last_id_rubika", "روبیکا"
                )
                results["روبیکا"] = f"آخرین پست ارسال‌شده: {new_id}"
        except Exception as exc:
            log.error("❌ [روبیکا] خطای غیرمنتظره: %s: %s", exc.__class__.__name__, exc)
            log.error("%s", traceback.format_exc(limit=6))
            results["روبیکا"] = f"خطا (last_id={state.get('last_id_rubika')})"

        save_state(state, "پایان اجرا", force=True)

        log.info("-" * 78)
        log.info("📋 خلاصه‌ی اجرا:")
        for name, text in results.items():
            log.info("   • %s → %s", name, text)
        log.info("   ⏱️ مدت اجرا: %.1f ثانیه", (utc_now() - started_at).total_seconds())
        log.info("-" * 78)
        return 0
    finally:
        await client.disconnect()


def main() -> None:
    try:
        code = asyncio.run(amain())
    except KeyboardInterrupt:
        code = 130
    except SystemExit:
        raise
    except Exception:
        log.error("❌ خطای پیش‌بینی‌نشده:\n%s", traceback.format_exc())
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
