#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
پیدا کردن شناسه‌ی کانال روبیکا (RUBIKA_CHANNEL_ID) و تست توکن ربات
====================================================================

روبیکا به‌جای «آیدی» از یک شناسه‌ی طولانی استفاده می‌کند که با حرف‌هایی مثل
«c0» شروع می‌شود. این برنامه ۳ کار می‌کند:

  1) توکن ربات را تست می‌کند (getMe).
  2) شناسه‌ی کانال را تست می‌کند (getChat).
  3) اگر شناسه را ندادید، پیام‌های جدید ربات را می‌خواند (getUpdates) و
     هر chat_id ای که پیدا کند را نشان می‌دهد — از جمله شناسه‌ی کانال وقتی
     یک پیام در کانال می‌گذارید یا ربات را ادمین می‌کنید.

روش‌های اجرا:
  الف) روی کامپیوتر خودتان:
      py -m pip install requests
      py find_rubika_channel_id.py
  ب) در Google Colab:
      !pip install requests
      !python find_rubika_channel_id.py
  ج) بدون نصب چیزی (لینوکس/مک):  python3 find_rubika_channel_id.py

⚠️ توکن ربات را فقط در همین برنامه وارد کنید و در چت/عکس/کد منتشر نکنید.
"""

import json
import os
import sys
import time

try:
    import requests
except ImportError:  # pragma: no cover
    print("❌ کتابخانه‌ی requests نصب نیست.")
    print("   اجرا کنید:  py -m pip install requests")
    print("   (لینوکس/مک: python3 -m pip install requests)")
    sys.exit(1)

API_BASE = "https://botapi.rubika.ir/v3"


def mask(value: str) -> str:
    if not value:
        return "—"
    if len(value) <= 8:
        return "***"
    return value[:6] + "…" + value[-4:]


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print("\nلغو شد.")
        sys.exit(1)


def call(token: str, method: str, payload: dict | None = None) -> dict:
    """یک درخواست POST به API رسمی روبیکا می‌فرستد و JSON برمی‌گرداند."""
    url = f"{API_BASE}/{token}/{method}"
    try:
        response = requests.post(url, json=payload or {}, timeout=45)
    except requests.RequestException as exc:
        print(f"❌ خطای شبکه در {method}: {exc}")
        return {}
    try:
        return response.json()
    except ValueError:
        print(f"❌ پاسخ غیرمنتظره از {method} (HTTP {response.status_code}): {response.text[:300]}")
        return {}


def is_ok(body: dict) -> bool:
    return str(body.get("status", "")).upper() == "OK"


def show_get_me(token: str) -> bool:
    print("\n🔍 مرحله ۱: تست توکن ربات (getMe)...")
    body = call(token, "getMe")
    if not is_ok(body):
        print("❌ توکن ربات معتبر نیست یا اتصال به API روبیکا برقرار نشد.")
        print("   پاسخ سرور:", json.dumps(body, ensure_ascii=False)[:400])
        print("   • توکن را کامل و بدون فاصله کپی کرده‌اید؟")
        print("   • توکن را از @BotFather رسمی روبیکا گرفته‌اید؟")
        return False

    bot = (body.get("data") or {}).get("bot") or {}
    print("✅ توکن ربات درست است.")
    print("   نام ربات: ", bot.get("bot_title") or "—")
    print("   یوزرنیم:  ", ("@" + bot.get("username")) if bot.get("username") else "—")
    print("   شناسه:    ", bot.get("bot_id") or "—")
    return True


def show_chat(token: str, chat_id: str) -> bool:
    print(f"\n🔍 تست شناسه‌ی کانال: {mask(chat_id)}")
    body = call(token, "getChat", {"chat_id": chat_id})
    if not is_ok(body):
        print("❌ با این شناسه کانال پیدا نشد.")
        print("   پاسخ سرور:", json.dumps(body, ensure_ascii=False)[:400])
        print("   • مطمئن شوید ربات «ادمین» کانال است.")
        print("   • شناسه را کامل کپی کرده‌اید؟ (معمولاً با c0 شروع می‌شود)")
        return False

    chat = (body.get("data") or {}).get("chat") or {}
    title = chat.get("chat_title") or chat.get("title") or "—"
    chat_type = chat.get("chat_type") or chat.get("type") or "—"
    print("✅ کانال پیدا شد!")
    print("   عنوان: ", title)
    print("   نوع:   ", chat_type)
    print()
    print("=" * 70)
    print("این مقدار را برای Secret با نام  RUBIKA_CHANNEL_ID  استفاده کنید:")
    print()
    print("   " + chat_id)
    print()
    print("=" * 70)
    return True


def discover_chat_ids(token: str, rounds: int = 12, pause: int = 5) -> list:
    """
    پیام‌های جدید ربات را می‌خواند و chat_idهای دیده‌شده را برمی‌گرداند.
    (متد رسمی getUpdates)
    """
    found: dict = {}
    offset_id = None

    print()
    print("=" * 70)
    print("📡 مرحله ۳: پیدا کردن شناسه‌ی کانال")
    print("=" * 70)
    print()
    print("حالا این کار را انجام دهید (تا این برنامه اجرا است):")
    print("  ۱) در کانال روبیکای خود (نصرا اصفهان) یک پیام تستی بگذارید،")
    print("     مثلاً:  تست")
    print("  ۲) یا ربات را در کانال «ادمین» کنید (اگر ادمین نیست).")
    print()
    print(f"⏳ تا {rounds * pause} ثانیه صبر می‌کنیم و پیام‌های جدید ربات را می‌خوانیم...")
    print("   (برای قطع: Ctrl + C)")
    print()

    for attempt in range(1, rounds + 1):
        payload = {"limit": 25}
        if offset_id:
            payload["offset_id"] = offset_id

        body = call(token, "getUpdates", payload)
        if not is_ok(body):
            print("⚠️ getUpdates پاسخ درست نداد:", json.dumps(body, ensure_ascii=False)[:300])
            time.sleep(pause)
            continue

        data = body.get("data") or {}
        updates = data.get("updates") or []
        if data.get("next_offset_id"):
            offset_id = data.get("next_offset_id")

        for update in updates:
            chat_id = update.get("chat_id")
            if not chat_id or chat_id in found:
                continue
            new_message = update.get("new_message") or {}
            sender = update.get("sender_id") or ""
            text = (new_message.get("text") or "").strip().replace("\n", " ")
            found[chat_id] = {
                "text": text[:60],
                "sender": sender,
                "type": update.get("type") or "—",
                "file": (new_message.get("file") or {}).get("file_name") or "",
            }
            print(f"   ✅ شناسه پیدا شد: {chat_id}")
            if text:
                print(f"      متن پیام: {text[:60]}")
            if found[chat_id]["file"]:
                print(f"      فایل: {found[chat_id]['file']}")

        if found:
            break

        if attempt % 3 == 0:
            print(f"   ... هنوز چیزی پیدا نشد ({(attempt) * pause} ثانیه گذشته)")
        time.sleep(pause)

    return list(found.keys())


def main() -> int:
    print("=" * 70)
    print("  پیدا کردن RUBIKA_CHANNEL_ID  و  تست توکن ربات روبیکا")
    print("=" * 70)
    print()
    print("نکته: توکن را از @BotFather رسمی «روبیکا» بگیرید")
    print("      (در روبیکا جستجو کنید: BotFather)")
    print()

    token = os.getenv("RUBIKA_BOT_TOKEN") or ask("۱) توکن ربات روبیکا (RUBIKA_BOT_TOKEN): ")
    token = "".join(token.split())
    if not token:
        print("❌ توکن خالی است.")
        return 1

    if not show_get_me(token):
        return 1

    existing = os.getenv("RUBIKA_CHANNEL_ID") or ask(
        "\n۲) اگر شناسه‌ی کانال را می‌دانید همین‌جا وارد کنید، وگرنه Enter بزنید: "
    )
    existing = "".join((existing or "").split())

    if existing:
        if show_chat(token, existing):
            return 0
        print("\n⚠️ شناسه‌ی وارد شده کار نکرد. تلاش می‌کنیم آن را خودکار پیدا کنیم...")

    chat_ids = discover_chat_ids(token)

    if not chat_ids:
        print()
        print("=" * 70)
        print("❌ شناسه‌ای پیدا نشد.")
        print()
        print("راه‌حل‌ها:")
        print("  ۱) مطمئن شوید ربات در کانال «ادمین» است")
        print("     (کانال → اطلاعات → مدیران → افزودن → ربات)")
        print("  ۲) در کانال یک پیام بگذارید و دوباره اجرا کنید.")
        print("  ۳) در @BotFather روبیکا گزینه‌ی «دریافت همه‌ی پیام‌ها»")
        print("     (Receive all messages) را برای ربات فعال کنید.")
        print("=" * 70)
        return 1

    print()
    print("=" * 70)
    print("شناسه‌های پیدا شده:")
    for chat_id in chat_ids:
        print("   •", chat_id)
    print()
    print("برای اطمینان، همه را تست می‌کنیم:")
    for chat_id in chat_ids:
        print()
        show_chat(token, chat_id)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nلغو شد.")
        sys.exit(130)
