# انتشار XPF 1.5.4 و کنترل رشد دیتابیس فاکتور

این راهنما برای مخزن `Mrignored/xpf`، شاخه‌ی `main`، سرور Master با SQLite، حدود ۳۰۰ کلاینت و موتور XuiFactor `0.7.0` نوشته شده است. فرض بر این است که روی سرور XPF `1.5.3` نصب است.

## این به‌روزرسانی چه می‌کند؟

- نسخه‌ی پنل را به `1.5.4` ارتقا می‌دهد.
- در صفحه‌ی «نگهداری و حذف» کارت «کنترل رشد دیتابیس فاکتور» اضافه می‌کند.
- فاصله‌ی Poll را از داشبورد روی `5s`، `10s`، `15s` یا `30s` تنظیم می‌کند.
- مدت نگهداری رویدادهای Audit را از داشبورد روی `6h`، `12h`، `24h`، `3d`، `7d` یا `30d` تنظیم می‌کند.
- `auto_cleanup` را روشن نگه می‌دارد.
- اندازه‌ی دیتابیس، WAL/SHM، تعداد کل رویدادها و تعداد `traffic_applied` را در صورت درخواست دستی نمایش می‌دهد. شمارش رویدادها فقط با زدن دکمه‌ی «تازه‌سازی آمار دیتابیس» اجرا می‌شود تا باز کردن صفحه خودش اسکن سنگین ایجاد نکند.
- تنظیمات SQLite، مسیر دیتابیس، Ruleها، Overrideها و شمارنده‌های اصلی 3x-ui را پاک یا صفر نمی‌کند.

برای شروع روی سروری با حدود ۳۰۰ کلاینت، پیشنهاد اولیه `poll_interval=15s` و `audit_retention=24h` است. نگهداری ۲۴ ساعته، داده‌ی کافی برای شاخص «تأثیر ترافیک در ۲۴ ساعت اخیر» نگه می‌دارد. این تنظیمات رشد را محدود می‌کنند اما تضمین نمی‌کنند دیتابیس هیچ‌وقت بزرگ نشود؛ میزان رشد به تعداد کلاینت‌های فعال و میزان تغییر ترافیک در هر Poll بستگی دارد.

**این نسخه را لازم نیست با `clear-all` یا `purge` نصب کنید.** این‌ها دستورهای حذف Rule/Metadata هستند و برای آپدیت معمولی از 1.5.3 به 1.5.4 لازم نیستند. اگر قبلاً پاک‌سازی کرده‌اید، مشکلی نیست؛ اگر Ruleهای فعالی دارید که می‌خواهید نگه دارید، آن‌ها را حذف نکنید.

---

## بخش A — انتشار در GitHub از Windows

### 1) آماده‌سازی مخزن

PowerShell را باز کنید:

```powershell
$Repo = "$HOME\Desktop\xpf"
$Zip = "$HOME\Downloads\xpf-v1.5.4-full-source.zip"
$Unpack = "$HOME\Downloads\xpf-v1.5.4-unpacked"
$Source = "$Unpack\xpf-v1.5.4"

Test-Path "$Repo\.git"
Test-Path $Zip
```

هر دو باید `True` باشند. سپس:

```powershell
Set-Location $Repo
git status --short
```

خروجی `git status --short` باید خالی باشد. اگر تغییر محلی نشان داد، قبل از ادامه آن را بررسی و ذخیره کنید؛ فایل‌های بسته‌ی جدید جایگزین فایل‌های مخزن می‌شوند.

### 2) بررسی Hash و استخراج ZIP

Hash مورد انتظار ZIP را با مقدار داخل فایل `.sha256` همراه ZIP تطبیق دهید. سپس:

```powershell
$HashFile = "$Zip.sha256"
$ExpectedHash = (Get-Content $HashFile -Raw).Trim().Split()[0].ToLower()
$ActualHash = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower()
if ($ActualHash -ne $ExpectedHash) { throw "ZIP SHA256 mismatch" }

Remove-Item $Unpack -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $Zip -DestinationPath $Unpack -Force

$Required = @(
  "install.sh",
  "xfpanel\__init__.py",
  "tests\test_panel.py",
  "vendor\xui-factor_v0.7.0_linux_amd64.tar.gz",
  ".github\workflows\release.yml"
)
foreach ($File in $Required) {
  if (!(Test-Path (Join-Path $Source $File))) { throw "Missing file: $File" }
}
```

### 3) به‌روزرسانی Clone محلی

```powershell
Set-Location $Repo
git fetch origin
git switch main
git pull --ff-only origin main
if (!(git branch --list "backup/pre-v1.5.4")) { git branch backup/pre-v1.5.4 }
```

### 4) کپی سورس جدید روی Clone

```powershell
robocopy $Source $Repo /MIR /XD "$Repo\.git" /XF *.pyc
if ($LASTEXITCODE -ge 8) { throw "Robocopy failed with exit code $LASTEXITCODE" }
Set-Location $Repo
```

### 5) کنترل نسخه و موتور

```powershell
Select-String -Path .\xfpanel\__init__.py -Pattern '__version__'
(Get-FileHash .\vendor\xui-factor_v0.7.0_linux_amd64.tar.gz -Algorithm SHA256).Hash.ToLower()
git diff --check
git status --short
git diff --stat
```

نسخه باید `1.5.4` و Hash موتور باید این باشد:

```text
c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3
```

### 6) Commit و Push

```powershell
git add -A
git diff --cached --stat
git commit -m "v1.5.4: factor database retention controls"
git push origin main
```

### 7) انتظار برای GitHub Actions

صفحه‌ی [Actions مخزن](https://github.com/Mrignored/xpf/actions) را باز کنید. Workflow با موتور واقعی 0.7.0 تست‌های Python، بررسی ترجمه‌ها و UI smoke را اجرا می‌کند. فقط در صورت موفقیت همه‌ی مراحل، تگ `v1.5.4` و Release به‌صورت خودکار ساخته می‌شود. تگ را دستی نسازید.

[مشاهده‌ی Releases](https://github.com/Mrignored/xpf/releases)

---

## بخش B — ارتقا از داشبورد روی Master

### 1) قبل از آپدیت بکاپ بگیرید

روی Master اجرا کنید:

```bash
sudo xfp backup --full
```

مسیر چاپ‌شده را نگه دارید و وجود فایل و حجم غیرصفر آن را بررسی کنید. بهتر است فایل بکاپ را به کامپیوتر یا فضای خارج از VPS هم منتقل کنید.

### 2) آپدیت داشبورد

1. مطمئن شوید GitHub Release `v1.5.4` ساخته شده و همه‌ی مراحل Actions سبز هستند.
2. وارد داشبورد XPF روی Master شوید.
3. «بررسی بروزرسانی» را بزنید.
4. باید `v1.5.4` نمایش داده شود؛ گزینه‌ی «بروزرسانی به این نسخه» را اجرا کنید.
5. بعد از برگشت پنل، نسخه‌ی آن باید `1.5.4` باشد.

اگر مخزن آپدیت روی پنل تنظیم نشده، از SSH اجرا کنید:

```bash
sudo xfp set-repo Mrignored/xpf
```

سپس دوباره از داشبورد بررسی آپدیت را بزنید.

**برای این آپدیت `sudo xfp clear-all` یا `sudo xfp purge` اجرا نکنید.** updater پنل را جایگزین می‌کند و موتور `0.7.0` و تنظیمات قبلی را در صورت هم‌نسخه بودن حفظ می‌کند. Ruleها و شمارنده‌های 3x-ui باید باقی بمانند.

### 3) کنترل نسخه و سلامت موتور

```bash
sudo /usr/local/bin/xui-factor version
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json doctor
sudo xfp doctor
sudo xfp node-factor status
sudo systemctl status xui-factor --no-pager
```

در ساختار Master/Node، موتور فقط روی Master اجرا شود و `factor_on_managed_node` روی Master خاموش باشد. روی Node موتور دوم نصب نکنید.

---

## بخش C — تنظیم نگهداری از داشبورد

در داشبورد XPF به صفحه‌ی «نگهداری و حذف» بروید. کارت «کنترل رشد دیتابیس فاکتور» اضافه شده است.

برای شروع با حدود ۳۰۰ کلاینت:

| گزینه | مقدار پیشنهادی |
|---|---:|
| فاصله بررسی ترافیک (Poll) | `15s` |
| مدت نگهداری Audit | `24h` |
| پاکسازی خودکار | روشن |

1. مقدار Poll را روی `15s` قرار دهید.
2. مدت نگهداری را روی `24h` بگذارید.
3. «ذخیره تنظیمات نگهداری» را بزنید و تأیید کنید. اگر سرویس فاکتور فعال باشد یک Restart کوتاه انجام می‌شود؛ Ruleها و شمارنده‌ها حذف یا صفر نمی‌شوند.
4. برای مشاهده‌ی آمار، «تازه‌سازی آمار دیتابیس» را بزنید. اندازه‌ی DB/WAL و تعداد رویدادها نمایش داده می‌شود. شمارش سنگین فقط با همین دکمه انجام می‌شود.

نگهداری `24h` برای حفظ شاخص ۲۴ ساعت اخیر پیشنهاد می‌شود. اگر حجم همچنان زیاد بود، می‌توانید `12h` یا `6h` انتخاب کنید؛ اما در آن صورت شاخص مصرف اضافه‌ی ۲۴ ساعته دیگر تاریخچه‌ی کامل ۲۴ ساعت را نخواهد داشت.

---

## بخش D — پاک‌سازی رویدادهای قدیمی و کاهش حجم فایل SQLite

کاهش مدت نگهداری باعث می‌شود رویدادهای قدیمی در اجرای پاک‌سازی بعدی حذف شوند. برای اجرای پاک‌سازی دستی، ابتدا یک بکاپ کامل جدید بگیرید:

```bash
sudo xfp backup --full
```

ابتدا فقط پیش‌نمایش بگیرید:

```bash
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json cleanup --dry-run
```

خروجی را بررسی کنید. اگر فقط رکوردهای قدیمی/منقضی مطابق Retention حذف می‌شوند، پاک‌سازی واقعی:

```bash
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json cleanup
```

برای جمع‌کردن فضای خالی داخل فایل SQLite، در زمان کم‌ترافیک و فقط بعد از بکاپ معتبر:

```bash
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json cleanup --vacuum
```

`VACUUM` ممکن است مدتی دیتابیس را قفل کند و فضای موقت دیسک بخواهد؛ در ساعت خلوت اجرا شود. این دستور فضای فایل DB را فشرده می‌کند، نه اینکه شمارنده‌های مصرف را بازنویسی کند.

### بررسی اندازه دیتابیس و رویدادها

```bash
du -h /etc/x-ui/x-ui.db*
sqlite3 /etc/x-ui/x-ui.db "SELECT event_type, COUNT(*) FROM xui_factor_events GROUP BY event_type ORDER BY COUNT(*) DESC;"
sqlite3 /etc/x-ui/x-ui.db "PRAGMA integrity_check;"
```

اگر مسیر دیتابیس تو سفارشی است، مسیر واقعی را از `/etc/xui-factor/config.json` یا تنظیمات سرویس 3x-ui بخوان و در فرمان‌ها جایگزین کن.

---

## نکته درباره‌ی بکاپ ۶۵۰ مگابایتی قبلی

چون دیتابیس قبلی بعد از `purge` حذف شده، عامل ۶۵۰ مگابایت را دیگر نمی‌توان با قطعیت از روی همان DB اندازه‌گیری کرد. جدول `xui_factor_events` مظنون مهمی است، چون رویدادهای `traffic_applied` در هر بار اعمال ترافیک ثبت می‌شوند؛ اما فقط با اندازه‌گیری دوره‌ای می‌توان سهم دقیق آن را اثبات کرد.

این نسخه آمار تعداد و حجم جدول رویدادها را در داشبورد نشان می‌دهد تا اگر رشد دوباره شروع شد، منشأ آن قابل تشخیص باشد. `15s` و `24h` برای کاهش چشمگیر نگهداری غیرضروری پیشنهاد شده‌اند، نه تضمین مطلق اینکه دیتابیس هرگز بزرگ نشود.

در صورت مشاهده‌ی رشد غیرعادی، قبل از VACUUM بکاپ بگیرید و خروجی آمار داشبورد، `du -h /etc/x-ui/x-ui.db*` و Query شمارش رویدادها را بررسی کنید.
