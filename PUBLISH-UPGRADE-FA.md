# انتشار و ارتقای XPF 1.6.1

این نسخه گزینه‌ی `multi_inbound_policy` موتور رسمی XuiFactor 0.7.0 را به رابط وب اضافه می‌کند. موتور Go و Xray تغییر نکرده‌اند.

## تغییرات 1.6.1

در صفحه‌ی «نگهداری و حذف»، کارت «سیاست تداخل چند اینباند» اضافه شده است. مقدار فعلی از `/etc/xui-factor/config.json` خوانده می‌شود و سه گزینه دارد:

| گزینه | رفتار موتور برای یک کلاینت با ضرایب مؤثر متفاوت روی یک میزبان فیزیکی |
|---|---|
| `skip` | مصرف آن کلاینت روی همان میزبان را رد می‌کند؛ مقدار پیش‌فرض و محافظه‌کارانه |
| `min` | کمترین ضریب مؤثر را روی کل مصرف تجمیعی آن کلاینت در همان میزبان اعمال می‌کند |
| `max` | بیشترین ضریب مؤثر را روی کل مصرف تجمیعی آن کلاینت در همان میزبان اعمال می‌کند |

طبق مستندات موتور، Inbound بدون ضریب در انتخاب min/max معادل ضریب `1` است. **min و max مصرف را per-inbound تفکیک نمی‌کنند**؛ آن‌ها یک ضریب را روی کل مصرف تجمیعی یک کلاینت در همان میزبان انتخاب می‌کنند. برای مثال، `max` باعث می‌شود اگر کلاینت روی Inboundهای 32 با ضریب 1.5 و 8 بدون ضریب (1) باشد، کل مصرف تجمیعی همان کلاینت روی آن میزبان با 1.5 محاسبه شود، نه فقط بایت‌های Inbound 32. تست باینری رسمی 0.7.0 نشان داده که `min` در حالتی که یکی از Inboundهای مشترک فاقد Rule ضریب صریح است، همچنان ممکن است `skip` کند؛ UI این محدودیت را نمایش می‌دهد.

API جدید:

- `GET /api/factor/policy`: خواندن مقدار فعلی
- `POST /api/factor/policy` با بدنه‌ی `{"policy":"skip|min|max"}`: ذخیره مقدار مجاز

ذخیره اتمیک است و سایر فیلدهای config، مالکیت و مجوزهای فایل حفظ می‌شوند. اگر `xui-factor.service` فعال باشد فقط همان سرویس Restart می‌شود. در صورت شکست Restart، فایل تنظیمات قبلی بازیابی و Restart بازگشتی انجام می‌شود. Xray، سرویس `x-ui`، دیتابیس 3x-ui، Ruleها و شمارنده‌های ترافیک تغییر نمی‌کنند.

## A. انتشار در GitHub از Windows PowerShell

فایل ZIP و SHA-256 را در Downloads قرار بده. مسیرها را در صورت نیاز با مسیر Clone خودت تطبیق بده:

```powershell
$Repo = "$HOME\Desktop\xpf"
$Zip = "$HOME\Downloads\xpf-v1.6.1-full-source.zip"
$HashFile = "$Zip.sha256"
$Unpack = "$HOME\Downloads\xpf-v1.6.1-unpacked"
$Source = "$Unpack\xpf-v1.6.1"

if (!(Test-Path "$Repo\.git")) { throw "Git clone not found: $Repo" }
if (!(Test-Path $Zip)) { throw "ZIP not found: $Zip" }
if (!(Test-Path $HashFile)) { throw "SHA256 file not found: $HashFile" }
$Expected = (Get-Content $HashFile -Raw).Trim().Split()[0].ToLowerInvariant()
$Actual = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($Actual -ne $Expected) { throw "ZIP SHA256 mismatch - STOP" }

Remove-Item $Unpack -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $Zip -DestinationPath $Unpack -Force

$Required = @(
  "xfpanel\__init__.py",
  "xfpanel\core.py",
  "xfpanel\server.py",
  "xfpanel\web\app.js",
  "tests\test_panel.py",
  "tests\ui_smoke.js",
  "vendor\xui-factor_v0.7.0_linux_amd64.tar.gz",
  ".github\workflows\release.yml"
)
foreach ($File in $Required) {
  if (!(Test-Path (Join-Path $Source $File))) { throw "Missing file: $File" }
}
Select-String -Path "$Source\xfpanel\__init__.py" -Pattern '__version__'
```

نسخه باید `1.6.1` باشد. Hash موتور AMD64 باید برابر مقدار پین‌شده در `tools/build-full-bundle.sh` باشد:

```powershell
(Get-FileHash "$Source\vendor\xui-factor_v0.7.0_linux_amd64.tar.gz" -Algorithm SHA256).Hash.ToLower()
```

قبل از جایگزینی سورس، Clone باید تمیز باشد:

```powershell
Set-Location $Repo
git status --short
```

اگر خروجی خالی نیست، متوقف شو و تغییرات محلی را جداگانه ذخیره یا Commit کن. سپس:

```powershell
git fetch origin
git switch main
git pull --ff-only origin main
$BackupBranch = "backup/pre-v1.6.1-$(Get-Date -Format yyyyMMdd-HHmmss)"
git branch $BackupBranch

robocopy $Source $Repo /MIR /XD "$Repo\.git" /XF *.pyc
if ($LASTEXITCODE -ge 8) { throw "Robocopy failed: $LASTEXITCODE" }

Set-Location $Repo
Select-String -Path .\xfpanel\__init__.py -Pattern '__version__'
git diff --check
git status --short
git diff --stat
```

`robocopy /MIR` فایل‌های قدیمی داخل Clone را هم حذف می‌کند؛ فقط روی Clone اختصاصی پروژه اجرا کن، نه پوشه‌ای که فایل شخصی دارد.

اگر بررسی‌ها درست بود:

```powershell
git add -A
git diff --cached --check
git diff --cached --stat
git commit -m "v1.6.1: expose multi-inbound conflict policy"
git push origin main
```

GitHub Actions تست‌ها را اجرا می‌کند و فقط در صورت موفقیت، Release `v1.6.1` را می‌سازد. Tag را دستی ایجاد نکن.

- Actions: https://github.com/Mrignored/xpf/actions
- Releases: https://github.com/Mrignored/xpf/releases

## B. ارتقای نصب موجود روی Master

پس از اینکه Release `v1.6.1` ساخته شد، روی Master ابتدا بکاپ بگیر:

```bash
sudo xfp backup --full
sudo xfp backup
sudo xfp doctor
```

سپس از داشبورد XPF بخش «بررسی بروزرسانی» نسخه `v1.6.1` را نصب کن. نیازی به `clear-all`، `purge` یا نصب مجدد موتور نیست.

بعد از آپدیت، به صفحه‌ی «نگهداری و حذف» برو. در کارت «سیاست تداخل چند اینباند» مقدار فعلی را می‌بینی. گزینه‌ی موردنظر را انتخاب و «ذخیره سیاست تداخل» را بزن. برای `min` و `max` پنل قبل از ذخیره هشدار می‌دهد. اگر سرویس فاکتور فعال باشد فقط `xui-factor.service` Restart می‌شود.

پس از ذخیره می‌توانی روی Master مقدار را با این دستور فقط بخوانی:

```bash
sudo python3 - <<'PY'
import json
p = "/etc/xui-factor/config.json"
with open(p, encoding="utf-8") as f:
    c = json.load(f)
print("multi_inbound_policy =", c.get("multi_inbound_policy", "skip"))
PY
sudo systemctl status xui-factor --no-pager
```

برای بازگشت به رفتار امن قبلی، در همان کارت `Skip` را انتخاب و ذخیره کن.

## تست‌ها و محدوده

تست‌های API پوشش می‌دهند: مقدار پیش‌فرض `skip`، ثبت `min/max`، حفظ سایر فیلدهای config، عدم Restart در صورت نبود تغییر، رد ورودی نامعتبر و Rollback در شکست Restart. تست موتور واقعی XuiFactor 0.7.0 تأیید می‌کند که `min` و `max` طبق تعریف مستندات انتخاب می‌شوند؛ UI smoke نیز وجود گزینه‌ها و هشدار را بررسی می‌کند.

این قابلیت فقط انتخاب سیاست موجود موتور را از وب قابل تنظیم می‌کند؛ محدودیت فنی شمارنده‌های معمول Xray را برطرف نمی‌کند و `min/max` معادل محاسبه مستقل مصرف هر Inbound نیست.
