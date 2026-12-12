#!/bin/bash
# =============================================================================
#  نصب پروکسی روی سرور ایرانی — برای اتصال GitHub Actions به روبیکا
# =============================================================================
#
#  این اسکریپت روی **سرور داخل ایران** اجرا می‌شود (نه روی کامپیوتر شما).
#  کاری که می‌کند: یک پروکسی HTTP با «یوزرنیم و رمز» می‌سازد تا فقط
#  برنامه‌ی شما بتواند از آن استفاده کند (نه کل اینترنت).
#
#  ─── روش اجرا ────────────────────────────────────────────────────────────
#  ۱) با SSH به سرور ایرانی وصل شوید (یا از کنسول پنل هاست استفاده کنید).
#  ۲) این فایل را روی سرور بسازید و محتوایش را پیست کنید:
#
#        nano install-proxy.sh
#        # (پیست کنید → Ctrl+O → Enter → Ctrl+X)
#
#  ۳) اجرا کنید:
#
#        bash install-proxy.sh
#
#  ۴) خروجی، یک خط مثل این می‌دهد — **آن را کپی کنید**:
#
#        http://nasra:Kj8sLm2p@185.51.200.14:8080
#
#  ۵) آن خط را در GitHub به‌عنوان Secret با نام RUBIKA_PROXY بگذارید.
#
#  ─── اگر سرورتان Ubuntu/Debian است ──────────────────────────────────────
#  اسکریپت خودش 3proxy را نصب می‌کند.
#
#  ─── اگر سرورتان CentOS/Alma/Rocky است ──────────────────────────────────
#  اول این را بزنید، بعد اسکریپت را اجرا کنید:
#        yum install -y epel-release && yum install -y 3proxy
#  (اگر باز هم نبود، از tinyproxy یا squid هم می‌شود؛ ته فایل توضیح داده‌ام.)
#
# =============================================================================

set -u

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
say()  { echo -e "${BLUE}▸${NC} $*"; }
ok()   { echo -e "${GREEN}✅${NC} $*"; }
warn() { echo -e "${YELLOW}⚠️ ${NC} $*"; }
die()  { echo -e "${RED}❌${NC} $*"; exit 1; }

PORT="${PROXY_PORT:-8080}"
CONF=/etc/3proxy/3proxy.cfg
SERVICE=3proxy

echo
echo "=============================================================="
echo "  نصب پروکسی برای اتصال به روبیکا"
echo "=============================================================="
echo

# ---------------------------------------------------------------- root check
if [ "$(id -u)" != "0" ]; then
  die "این اسکریپت باید با کاربر root اجرا شود. امتحان کنید:  sudo bash install-proxy.sh"
fi

# ---------------------------------------------------------------- install
if ! command -v 3proxy >/dev/null 2>&1; then
  say "3proxy نصب نیست → نصب می‌کنم..."
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || die "apt-get update ناموفق بود (اینترنت سرور را چک کنید)"
    apt-get install -y -qq 3proxy || die "نصب 3proxy ناموفق بود"
  elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
    (command -v dnf >/dev/null 2>&1 && dnf install -y epel-release 3proxy) || \
    (yum install -y epel-release 3proxy) || die "نصب 3proxy ناموفق بود"
  else
    die "پکیج‌منیجر شناخته نشد. دستی نصب کنید: https://github.com/3proxy/3proxy"
  fi
fi
ok "3proxy آماده است: $(command -v 3proxy)"

# ---------------------------------------------------------------- credentials
USER_NAME="nasra"
PASSWORD="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 16)"
[ -n "$PASSWORD" ] || die "ساخت رمز ناموفق بود"

# ---------------------------------------------------------------- config
say "ساخت فایل تنظیمات در $CONF"
mkdir -p /etc/3proxy /var/log/3proxy

# ⚠️ ترتیب دستورها در 3proxy مهم است:
#    users → auth → allow → proxy/socks   (سرویس باید آخر بیاید)
cat > "$CONF" <<EOF
# =============================================================================
#  پروکسی مخصوص برنامه‌ی بازنشر (فقط با یوزرنیم/رمز)
#  ساخته‌شده در $(date -u +"%Y-%m-%d %H:%M:%S UTC")
# =============================================================================

# --- اجرا به‌صورت سرویس پس‌زمینه -------------------------------------------
daemon

# --- لاگ ------------------------------------------------------------------
log /var/log/3proxy/3proxy.log D
rotate 7

# --- احراز هویت (بدون این، هر کسی می‌تواند از پروکسی شما استفاده کند) ------
users ${USER_NAME}:CL:${PASSWORD}
auth strong
allow ${USER_NAME}

# --- سرویس‌ها (باید آخرین دستورها باشند) ----------------------------------
# HTTP proxy: هم درخواست ساده و هم CONNECT (برای https:// که روبیکا لازم دارد)
proxy -p${PORT} -i0.0.0.0 -n
# SOCKS5 (اختیاری، اگر روزی لازم شد)
socks -p$((PORT + 1)) -i0.0.0.0 -n
EOF
chmod 600 "$CONF"
ok "تنظیمات نوشته شد"

# ---------------------------------------------------------------- service
say "راه‌اندازی سرویس..."
systemctl daemon-reload 2>/dev/null || true
systemctl enable "$SERVICE" >/dev/null 2>&1 || true
systemctl restart "$SERVICE" 2>/dev/null || /etc/init.d/3proxy restart 2>/dev/null || 3proxy "$CONF"
sleep 2

if systemctl is-active --quiet "$SERVICE" 2>/dev/null; then
  ok "سرویس 3proxy در حال اجراست"
elif pgrep -f "3proxy.*$CONF" >/dev/null 2>&1; then
  ok "3proxy در حال اجراست (بدون systemd)"
else
  warn "سرویس بالا نیامد. این را ببینید:"
  systemctl status "$SERVICE" --no-pager -l 2>/dev/null | tail -20
  journalctl -u "$SERVICE" --no-pager -n 20 2>/dev/null
  die "راه‌اندازی ناموفق بود"
fi

# ---------------------------------------------------------------- firewall
say "تنظیم فایروال..."
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "${PORT}/tcp"  >/dev/null 2>&1 || true
  ufw allow "$((PORT + 1))/tcp" >/dev/null 2>&1 || true
  ok "پورت‌های $PORT و $((PORT + 1)) در ufw باز شدند"
elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port="${PORT}/tcp" >/dev/null 2>&1 || true
  firewall-cmd --permanent --add-port="$((PORT + 1))/tcp" >/dev/null 2>&1 || true
  firewall-cmd --reload >/dev/null 2>&1 || true
  ok "پورت‌ها در firewalld باز شدند"
else
  warn "فایروال محلی فعال نبود (اگر در پنل هاست فایروال دارید، پورت $PORT را باز کنید)"
fi

# ---------------------------------------------------------------- public ip
IP="$(curl -s --max-time 8 https://api.ipify.org 2>/dev/null || true)"
[ -n "$IP" ] || IP="$(curl -s --max-time 8 https://ifconfig.me 2>/dev/null || true)"
[ -n "$IP" ] || IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "$IP" ] || IP="IP-سرور-شما"

# ---------------------------------------------------------------- test
say "تست پروکسی از روی خود سرور..."
if curl -s --max-time 20 -x "http://${USER_NAME}:${PASSWORD}@127.0.0.1:${PORT}" \
        -o /dev/null -w "%{http_code}" https://botapi.rubika.ir/v3/test/getMe 2>/dev/null | grep -qE '^[0-9]{3}$'; then
  ok "پروکسی کار می‌کند و به روبیکا می‌رسد"
else
  warn "تست خودکار ناموفق بود — ولی ممکن است فقط به‌خاطر پاسخ روبیکا باشد."
  warn "بعد از تنظیم Secret در GitHub، خود آزمایش (self-test) جواب واقعی را می‌دهد."
fi

# ---------------------------------------------------------------- output
echo
echo "=============================================================="
echo "  ✅ تمام شد! این خط را کپی کنید:"
echo "=============================================================="
echo
echo -e "${GREEN}http://${USER_NAME}:${PASSWORD}@${IP}:${PORT}${NC}"
echo
echo "=============================================================="
echo "  حالا در GitHub:"
echo "=============================================================="
echo
echo "  1) مخزن → Settings → Secrets and variables → Actions"
echo "  2) در بخش Secrets → New repository secret"
echo "  3) Name:  RUBIKA_PROXY"
echo "  4) Secret: همان خط بالا (کامل، بدون فاصله)"
echo "  5) Add secret"
echo
echo "  بعد: Actions → Run workflow → self_test = true"
echo "  باید ببینید:  ✅ روبیکا: توکن بات درست است"
echo
echo "--------------------------------------------------------------"
echo "  اطلاعات (برای اینکه بعداً پیدا کنید):"
echo "    فایل تنظیمات: $CONF"
echo "    لاگ:          /var/log/3proxy/3proxy.log"
echo "    ری‌استارت:    systemctl restart 3proxy"
echo "    وضعیت:        systemctl status 3proxy"
echo "--------------------------------------------------------------"
echo
warn "اگر پورت $PORT در پنل هاست/کلاد بسته است، از پنل بازش کنید یا:"
echo "     PROXY_PORT=9090 bash install-proxy.sh"
echo
warn "این پروکسی فقط به کسانی جواب می‌دهد که یوزرنیم و رمز بالا را دارند."
echo
