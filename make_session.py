#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ساخت SESSION_STRING برای اکانت تلگرام (یک‌بار برای همیشه)
==========================================================

این برنامه یک «سشن» می‌سازد که به برنامه‌ی اصلی اجازه می‌دهد بدون کد تأیید
(بدون ورود دستی) به حساب تلگرام شما وصل شود.

⚠️ مهم:
  * این کار را فقط روی کامپیوتر خودتان یا در Google Colab انجام دهید.
  * خروجی (SESSION_STRING) مثل رمز عبور است؛ آن را فقط در
    GitHub → Settings → Secrets → Actions قرار دهید.
  * هرگز آن را در چت، ایمیل، عکس یا کد منتشر نکنید.
  * حتماً از یک «اکانت دوم» تلگرام استفاده کنید، نه اکانت اصلی خودتان.

نحوه‌ی اجرا (ویندوز):
    1) Python را از python.org نصب کنید (تیک «Add Python to PATH» را بزنید).
    2) در پوشه‌ی پروژه، کلیک راست → Open in Terminal / PowerShell
    3) اجرا کنید:   py -m pip install telethon
    4) اجرا کنید:   py make_session.py

نحوه‌ی اجرا (لینوکس/مک):
    python3 -m pip install telethon
    python3 make_session.py
"""

import asyncio
import os
import sys

try:
    from telethon import TelegramClient
    from telethon.sessions import StringSession
except ImportError:  # pragma: no cover
    print("=" * 70)
    print("❌ کتابخانه‌ی telethon نصب نیست.")
    print("   این دستور را اجرا کنید:  py -m pip install telethon")
    print("   (در لینوکس/مک: python3 -m pip install telethon)")
    print("=" * 70)
    sys.exit(1)


def ask(prompt: str) -> str:
    """ورودی می‌گیرد و فاصله‌های اضافی را حذف می‌کند."""
    try:
        value = input(prompt)
    except (EOFError, KeyboardInterrupt):
        print("\nلغو شد.")
        sys.exit(1)
    return value.strip()


def banner() -> None:
    print("=" * 70)
    print("  ساخت SESSION_STRING تلگرام")
    print("=" * 70)
    print()
    print("  برای این کار به API_ID و API_HASH نیاز دارید.")
    print("  از اینجا بگیرید:  https://my.telegram.org  →  API development tools")
    print()
    print("  ⚠️ از اکانت دوم تلگرام استفاده کنید (نه اکانت اصلی).")
    print()


async def main() -> None:
    banner()

    api_id_raw = os.getenv("API_ID") or ask("1) API_ID (فقط عدد، مثلاً 1234567): ")
    api_hash = os.getenv("API_HASH") or ask("2) API_HASH (یک رشته‌ی ۳۲ حرفی): ")
    phone = os.getenv("PHONE") or ask("3) شماره‌ی تلگرام با کد کشور (مثلاً +989121234567): ")

    api_id_raw = api_id_raw.strip().replace(" ", "")
    if not api_id_raw.isdigit():
        print("❌ API_ID باید فقط عدد باشد.")
        sys.exit(1)

    if not phone.startswith("+"):
        print("ℹ️ شماره بهتر است با + شروع شود (مثلاً +989121234567).")
        phone = "+" + phone.lstrip("+")

    client = TelegramClient(StringSession(), int(api_id_raw), api_hash)
    print()
    print("📡 در حال اتصال به تلگرام...")
    await client.start(
        phone=lambda: phone,
        password=lambda: ask("   رمز دو مرحله‌ای (اگر ندارید فقط Enter بزنید): ") or None,
    )

    me = await client.get_me()
    session_string = client.session.save()
    await client.disconnect()

    print()
    print("=" * 70)
    print("✅ با موفقیت وارد شدید.")
    print("   نام:      ", getattr(me, "first_name", "") or "-")
    print("   یوزرنیم:  ", ("@" + me.username) if getattr(me, "username", None) else "-")
    print("   شناسه:    ", me.id)
    print("=" * 70)
    print()
    print("🔑 SESSION_STRING شما این است — همه‌ی متن زیر (یک خط طولانی) را کپی کنید:")
    print()

    # هم در فایل ذخیره می‌کنیم، هم روی صفحه چاپ می‌کنیم
    with open("session_string.txt", "w", encoding="utf-8") as handle:
        handle.write(session_string + "\n")

    print(session_string)
    print()
    print("=" * 70)
    print("📄 این رشته در فایل  session_string.txt  هم ذخیره شد.")
    print("🔐 آن را در GitHub به عنوان Secret با نام  SESSION_STRING  قرار دهید.")
    print("🧹 سپس فایل  session_string.txt  را پاک کنید.")
    print("=" * 70)
    print()
    print("⚠️ هر کسی این رشته را داشته باشد می‌تواند وارد اکانت شما شود!")
    print("   اگر فکر می‌کنید لو رفته: در تلگرام → Settings → Devices")
    print("   آن دستگاه (App) را Terminate کنید و SESSION_STRING جدید بسازید.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nلغو شد.")
    except Exception as exc:  # pragma: no cover
        print()
        print("=" * 70)
        print(f"❌ خطا: {exc.__class__.__name__}: {exc}")
        print()
        print("رایج‌ترین دلایل:")
        print("  • API_ID یا API_HASH اشتباه است.")
        print("  • شماره با فرمت درست نیست (باید با + و کد کشور شروع شود).")
        print("  • کد تأیید اشتباه وارد شده.")
        print("  • اینترنت شما به تلگرام دسترسی ندارد.")
        print("=" * 70)
        sys.exit(1)
