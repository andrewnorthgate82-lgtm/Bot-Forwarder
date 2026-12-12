#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
پروکسی سبک برای عبور از فیلتر روبیکا — بدون نصب هیچ پکیجی
=============================================================

این فایل روی **سرور ایرانی** اجرا می‌شود و یک پروکسی HTTP(S) با
یوزرنیم/رمز می‌سازد. GitHub Actions (خارج ایران) از آن استفاده می‌کند تا
به `botapi.rubika.ir` برسد.

نیاز: فقط Python 3.7+  (چیز دیگری لازم نیست)

─── روش اجرا ────────────────────────────────────────────────────────────

    python3 proxy-relay.py --user nasra --password رمز-دلخواه

یا برای اینکه بعد از بستن SSH هم زنده بماند:

    nohup python3 proxy-relay.py --user nasra --password رمز-دلخواه &

خروجی، خطی مثل این می‌دهد:

    http://nasra:رمز-دلخواه@185.51.200.14:8080

همان را در GitHub به‌عنوان Secret با نام RUBIKA_PROXY بگذارید.

─── چرا 3proxy بهتر است؟ ───────────────────────────────────────────────
اگر بتوانید `install-proxy.sh` را اجرا کنید، آن بهتر است (سرویس دائمی،
لاگ، مدیریت با systemd). این فایل برای وقتی است که نمی‌خواهید چیزی نصب کنید.

─── امنیت ──────────────────────────────────────────────────────────────
- حتماً `--user` و `--password` بدهید؛ وگرنه پروکسی «باز» می‌شود و هر کسی
  می‌تواند از IP شما استفاده کند.
- رمز را طولانی بگذارید (حداقل ۱۲ کاراکتر).
"""

import argparse
import base64
import hmac
import select
import socket
import socketserver
import sys
import threading
import time

# ───────────────────────────── تنظیمات ─────────────────────────────────

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 8080
USERNAME = ""
PASSWORD = ""
MAX_CONNECTIONS = 64
TIMEOUT = 60

_active = 0
_lock = threading.Lock()

# ───────────────────────────── ابزارها ─────────────────────────────────

def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "|", msg, flush=True)


def local_ip() -> str:
    """تلاش می‌کند IP عمومی سرور را پیدا کند."""
    for host in ("api.ipify.org", "ifconfig.me", "icanhazip.com"):
        try:
            s = socket.create_connection((host, 80), timeout=5)
            s.sendall(f"GET / HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
            data = s.recv(4096).decode(errors="ignore")
            s.close()
            body = data.split("\r\n\r\n", 1)[-1].strip()
            if body and len(body) <= 45:
                return body
        except Exception:
            continue
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "IP-سرور-شما"


# ───────────────────────────── هندلر ───────────────────────────────────

class ProxyHandler(socketserver.BaseRequestHandler):
    """
    دو حالت را پشتیبانی می‌کند:
      ۱) CONNECT  (برای https:// — همان چیزی که روبیکا لازم دارد)
      ۲) درخواست HTTP معمولی (absolute-form)
    """

    def handle(self) -> None:
        global _active
        with _lock:
            if _active >= MAX_CONNECTIONS:
                self._send(503, "Too many connections")
                return
            _active += 1
        try:
            self.request.settimeout(TIMEOUT)
            data = self._read_until_headers()
            if not data:
                return
            if not self._check_auth(data):
                self._send(407, "Proxy Authentication Required",
                           extra="Proxy-Authenticate: Basic realm=\"proxy\"\r\n")
                log(f"⛔ احراز هویت ناموفق از {self.client_address[0]}")
                return

            request_line = data.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            parts = request_line.split()
            if len(parts) < 2:
                self._send(400, "Bad Request")
                return

            method, target = parts[0].upper(), parts[1]
            log(f"→ {self.client_address[0]}  {method}  {target[:90]}")

            if method == "CONNECT":
                self._do_connect(target)
            else:
                self._do_http(method, target, data)
        except Exception as exc:
            log(f"❗ خطا: {exc.__class__.__name__}: {exc}")
        finally:
            with _lock:
                _active -= 1

    # ---- خواندن درخواست ------------------------------------------------
    def _read_until_headers(self) -> bytes:
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 65536:
            chunk = self.request.recv(4096)
            if not chunk:
                break
            buf += chunk
        return buf

    # ---- احراز هویت ----------------------------------------------------
    def _check_auth(self, data: bytes) -> bool:
        if not USERNAME and not PASSWORD:
            return True  # حالت باز (توصیه نمی‌شود)
        for line in data.split(b"\r\n"):
            if line.lower().startswith(b"proxy-authorization:"):
                value = line.split(b":", 1)[1].strip().decode("latin-1", "replace")
                if not value.lower().startswith("basic "):
                    return False
                try:
                    decoded = base64.b64decode(value.split(None, 1)[1]).decode("utf-8", "replace")
                except Exception:
                    return False
                user, _, password = decoded.partition(":")
                # مقایسه‌ی مقاوم به زمان‌سنجی (ساده ولی کافی)
                return (
                    hmac.compare_digest(user.encode(), USERNAME.encode())
                    and hmac.compare_digest(password.encode(), PASSWORD.encode())
                )
        return False

    # ---- پاسخ خطا ------------------------------------------------------
    def _send(self, code: int, text: str, extra: str = "") -> None:
        body = f"{code} {text}\n".encode()
        head = (
            f"HTTP/1.1 {code} {text}\r\n"
            f"{extra}"
            "Content-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        try:
            self.request.sendall(head + body)
        except Exception:
            pass

    # ---- CONNECT (https) -----------------------------------------------
    def _do_connect(self, target: str) -> None:
        host, _, port_s = target.partition(":")
        port = int(port_s or 443)
        try:
            remote = socket.create_connection((host, port), timeout=15)
        except Exception as exc:
            log(f"❌ اتصال به {host}:{port} ناموفق: {exc}")
            self._send(502, f"Cannot connect to {host}:{port}")
            return

        try:
            self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            remote.settimeout(TIMEOUT)
            self._tunnel(self.request, remote)
        finally:
            try:
                remote.close()
            except Exception:
                pass

    # ---- HTTP ساده -----------------------------------------------------
    def _do_http(self, method: str, target: str, data: bytes) -> None:
        if "://" not in target:
            self._send(400, "Only absolute-form requests are supported")
            return
        scheme, _, rest = target.partition("://")
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port_s = hostport.partition(":")
        port = int(port_s or (443 if scheme == "https" else 80))

        # بازنویسی درخواست: خط اول و هدر Host
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        lines[0] = f"{method} {path} HTTP/1.1".encode()
        lines = [l for l in lines if not l.lower().startswith(b"proxy-connection:")]
        new_head = b"\r\n".join(lines) + b"\r\n\r\n"

        try:
            if scheme == "https":
                import ssl
                ctx = ssl.create_default_context()
                remote = socket.create_connection((host, port), timeout=15)
                remote = ctx.wrap_socket(remote, server_hostname=host)
            else:
                remote = socket.create_connection((host, port), timeout=15)
        except Exception as exc:
            log(f"❌ اتصال به {host}:{port} ناموفق: {exc}")
            self._send(502, f"Cannot connect to {host}:{port}")
            return

        try:
            remote.sendall(new_head + body)
            remote.settimeout(TIMEOUT)
            self._tunnel(self.request, remote)
        finally:
            try:
                remote.close()
            except Exception:
                pass

    # ---- دوطرفه کردن داده ----------------------------------------------
    def _tunnel(self, a: socket.socket, b: socket.socket) -> None:
        peers = [a, b]
        while True:
            try:
                readable, _, errored = select.select(peers, [], peers, TIMEOUT)
            except (OSError, ValueError):
                return
            if errored or not readable:
                return
            for src in readable:
                dst = b if src is a else a
                try:
                    chunk = src.recv(65536)
                except Exception:
                    return
                if not chunk:
                    return
                try:
                    dst.sendall(chunk)
                except Exception:
                    return


class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


# ───────────────────────────── main ────────────────────────────────────

def main() -> None:
    global USERNAME, PASSWORD, LISTEN_PORT

    parser = argparse.ArgumentParser(description="پروکسی سبک برای دسترسی به روبیکا")
    parser.add_argument("--user", default="", help="یوزرنیم پروکسی (اجباری)")
    parser.add_argument("--password", default="", help="رمز پروکسی (اجباری)")
    parser.add_argument("--port", type=int, default=8080, help="پورت (پیش‌فرض 8080)")
    args = parser.parse_args()

    USERNAME = args.user.strip()
    PASSWORD = args.password.strip()
    LISTEN_PORT = args.port

    if not USERNAME or not PASSWORD:
        print("=" * 62)
        print("⚠️  بدون یوزرنیم و رمز، پروکسی «باز» می‌شود و هر کسی می‌تواند")
        print("   از IP شما استفاده کند. مثال درست:")
        print()
        print("     python3 proxy-relay.py --user nasra --password MyLongPass123")
        print("=" * 62)
        print()
        ans = input("بدون رمز ادامه بدهم؟ (بله/yes برای ادامه): ").strip().lower()
        if ans not in ("بله", "yes", "y", "ب", "آری"):
            print("لغو شد.")
            sys.exit(1)
        print("⚠️  پروکسی باز اجرا می‌شود.")

    server = ThreadedServer((LISTEN_HOST, LISTEN_PORT), ProxyHandler)
    ip = local_ip()

    print()
    print("=" * 66)
    print("  ✅ پروکسی روشن شد")
    print("=" * 66)
    print(f"  پورت:  {LISTEN_PORT}")
    auth = f"{USERNAME}:{PASSWORD}@" if USERNAME else ""
    print()
    print("  این خط را کپی کنید (برای Secret در GitHub):")
    print()
    print(f"    http://{auth}{ip}:{LISTEN_PORT}")
    print()
    print("=" * 66)
    print("  نام Secret:  RUBIKA_PROXY")
    print(f"  مقدار:       http://{auth}{ip}:{LISTEN_PORT}")
    print("=" * 66)
    print()
    print("  ⚠️  این پنجره/SSH را نبندید! اگر بستید، از nohup استفاده کنید:")
    print(f"     nohup python3 proxy-relay.py --user {USERNAME or 'nasra'} "
          f"--password رمز & ")
    print()
    print("  توقف:  Ctrl+C")
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n⏹️  پروکسی خاموش شد.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
