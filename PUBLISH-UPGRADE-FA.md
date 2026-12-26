# انتشار و ارتقای XPF 1.6.2

این راهنما مخصوص سورس XPF 1.6.2 است. این نسخه به XuiFactor 0.8.0 نیاز دارد و Workflow انتشار پنل، باینری رسمی Engine و فایل SHA-256 آن را از Release مخزن Engine دریافت و بررسی می‌کند.

## تغییرات XPF 1.6.2

- گزینه `multi_inbound_policy` در رابط وب شامل `skip`، `min`، `max` و `legacy_owner` است.
- مقدار سیاست از API خوانده و ذخیره می‌شود؛ تنظیمات نامرتبط `config.json` حفظ می‌شوند و در صورت شکست Restart، بازگردانی تنظیم قبلی انجام می‌شود.
- `legacy_owner` رفتار سازگار با موتور قدیمی 0.6.0 را برای هر میزبان فیزیکی برمی‌گرداند: Rule واجد شرایط با اولویت معمول و سپس شناسه کوچک‌تر انتخاب می‌شود و ضریب آن روی کل مصرف تجمیعی همان کلاینت در همان میزبان اعمال می‌شود.
- `legacy_owner`، `min` و `max` مصرف را per-inbound تفکیک نمی‌کنند. برای تفکیک دقیق Inbound، Shim باید روی همان میزبان فیزیکی اجراکننده Inboundها فعال باشد.
- در حالت `min`، اگر یکی از Inboundهای مشترک فاقد Rule ضریب صریح باشد، رفتار موتور همچنان ممکن است به `skip` منجر شود. این محدودیت در این نسخه تغییر نکرده است.
- حداقل نسخه Engine موردنیاز `0.8.0` است. نصب‌کننده نسخه‌های جدیدتر نصب‌شده را Downgrade نمی‌کند و Engine دریافتی را با SHA-256 بررسی می‌کند.

## A. انتشار سورس در GitHub با Windows PowerShell

فایل‌های زیر را در Downloads قرار دهید:

- `xpf-v1.6.2-full-source.zip`
- `xpf-v1.6.2-full-source.zip.sha256`

سپس مسیرها را در PowerShell تنظیم و صحت ZIP را بررسی کنید:

```powershell
$Repo = "$HOME\Desktop\xpf"
$Zip = "$HOME\Downloads\xpf-v1.6.2-full-source.zip"
$HashFile = "$Zip.sha256"
$Unpack = "$HOME\Downloads\xpf-v1.6.2-unpacked"
$Source = "$Unpack\xpf-v1.6.2"

if (!(Test-Path "$Repo\.git")) { throw "Git clone not found: $Repo" }
if (!(Test-Path $Zip)) { throw "ZIP not found: $Zip" }
if (!(Test-Path $HashFile)) { throw "SHA256 file not found: $HashFile" }
$Expected = (Get-Content $HashFile -Raw).Trim().Split()[0].ToLowerInvariant()
$Actual = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($Actual -ne $Expected) { throw "ZIP SHA256 mismatch - STOP" }

Remove-Item $Unpack -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -LiteralPath $Zip -DestinationPath $Unpack -Force

if (!(Test-Path "$Source\.github\workflows\release.yml")) { throw "Release workflow missing" }
if (!(Test-Path "$Source\tests\test_panel.py")) { throw "Panel tests missing" }
if (!(Test-Path "$Source\install.sh")) { throw "Installer missing" }
if ((Get-Content "$Source\VERSION" -Raw).Trim() -ne "1.6.2") { throw "Unexpected panel VERSION" }
if (!(Select-String -Path "$Source\xfpanel\__init__.py" -Pattern '__version__ = "1.6.2"' -Quiet)) { throw "Panel Python version mismatch" }
if (!(Select-String -Path "$Source\install.sh" -Pattern 'FACTOR_VERSION="0.8.0"' -Quiet)) { throw "Installer Engine pin mismatch" }
if (!(Select-String -Path "$Source\scripts\xfp.sh" -Pattern 'XFP_FACTOR_MIN_VERSION="0.8.0"' -Quiet)) { throw "CLI minimum Engine version mismatch" }
if (!(Select-String -Path "$Source\.github\workflows\release.yml" -Pattern "XUI_FACTOR_VERSION: '0.8.0'" -Quiet)) { throw "Release Engine pin mismatch" }
```

مطمئن شوید مخزن محلی تمیز است و به مخزن درست متصل شده:

```powershell
Set-Location $Repo
git remote -v
git fetch origin
git switch main
git pull --ff-only origin main
git status --short
```

اگر `git status --short` خروجی دارد، متوقف شوید و تغییرات محلی را بررسی کنید. سپس شاخه پشتیبان بسازید:

```powershell
$BackupBranch = "backup/pre-v1.6.2-$(Get-Date -Format yyyyMMdd-HHmmss)"
git branch $BackupBranch
git push -u origin $BackupBranch
```

فقط روی Clone اختصاصی XPF محتویات سورس را جایگزین کنید. دستور `/MIR` فایل‌های قدیمی مقصد را هم حذف می‌کند؛ `.git` را حتماً از Mirroring مستثنا کنید:

```powershell
robocopy $Source $Repo /MIR /XD "$Repo\.git" /XF *.pyc
if ($LASTEXITCODE -ge 8) { throw "Robocopy failed: $LASTEXITCODE" }
Set-Location $Repo
git diff --check
git status --short
git diff --stat
```

پس از بررسی تغییرات:

```powershell
git add -A
git diff --cached --check
git diff --cached --stat
git commit -m "XPF v1.6.2: add legacy_owner policy and pin XuiFactor 0.8.0"
git push origin main
```

متغیر مخزن Engine در Workflow به‌صورت پیش‌فرض `Mrignored/XuiFactor` است. فقط اگر Engine در مخزن دیگری منتشر شده، در Settings → Secrets and variables → Actions → Variables متغیر `XUI_FACTOR_REPO` را با مقدار `owner/repo` تنظیم کنید.

## B. بررسی انتشار خودکار

Workflow با Push به `main` اجرا می‌شود و به‌ترتیب:

1. Engine 0.8.0 را برای معماری Runner دریافت می‌کند.
2. فایل SHA-256 را با `sha256sum -c` بررسی می‌کند.
3. تست‌های Python را اجرا می‌کند.
4. بررسی ترجمه‌ها و UI smoke test را اجرا می‌کند.
5. فقط پس از موفقیت مراحل قبلی، اگر تگ `v1.6.2` از قبل Release نشده باشد، Release را می‌سازد.

تگ را دستی نسازید. پس از پایان Workflow، این موارد را بررسی کنید:

- همه Jobها سبز باشند.
- Release با تگ `v1.6.2` موجود باشد.
- سورس Release و SHA مربوط به Engine، خطا یا هشدار checksum نداشته باشند.

Actions: https://github.com/Mrignored/xpf/actions
Releases: https://github.com/Mrignored/xpf/releases

## C. ارتقای پنل روی Master

فقط پس از موفقیت کامل Workflow و انتشار `v1.6.2`، در پنجره نگهداری روی Master اجرا کنید:

```bash
sudo xfp backup --full
sudo xfp set-repo Mrignored/xpf
sudo xfp update --check
sudo xfp update --tag v1.6.2 --yes
sudo xfp status
sudo xui-factor version
```

پیش از ارتقای پنل، مطمئن شوید Engine 0.8.0 یا نسخه جدیدتر نصب و سالم است. بکاپ کامل را تا پایان بررسی عملکرد نگه دارید.

## D. انتخاب سیاست

در صفحه «نگهداری و حذف» مقدار «سیاست تداخل چند اینباند» را انتخاب کنید:

| سیاست | رفتار |
|---|---|
| `skip` | در تعارض ضرایب مؤثر، مصرف آن کلاینت روی همان میزبان را اعمال نمی‌کند. پیش‌فرض محافظه‌کارانه است. |
| `min` | کمترین ضریب مؤثر را روی کل مصرف تجمیعی کلاینت در همان میزبان اعمال می‌کند؛ در وضعیت Inbound بدون Rule صریح ممکن است همچنان Skip شود. |
| `max` | بیشترین ضریب مؤثر را روی کل مصرف تجمیعی کلاینت در همان میزبان اعمال می‌کند. |
| `legacy_owner` | Rule مالک را بر اساس اولویت معمول و سپس شناسه کوچک‌تر انتخاب می‌کند و ضریب آن را روی کل مصرف تجمیعی کلاینت در همان میزبان اعمال می‌کند. |

هیچ‌یک از این چهار سیاست، به‌تنهایی، سهم بایت‌های هر Inbound را جداگانه محاسبه نمی‌کند. ابتدا با یک کلاینت آزمایشی کم‌مصرف، شمارنده‌ها و Audit را بررسی کنید.

## E. Master و Node

در استقرار معمول Master/Node، Engine روی Master مصرف محلی و شمارنده‌های Nodeها را می‌خواند و `legacy_owner` برای هر میزبان جداگانه تصمیم می‌گیرد.

برای تفکیک واقعی per-inbound در یک Node، Shim باید روی همان Node اجرا شود و Engine محلی با `factor_on_managed_node=true` پیکربندی شود. Ruleهای Master نباید همان ترافیک Node را دوباره Factor کنند. این استقرار دوگانه را بدون تست کنترل‌شده اجرا نکنید.

## بازگشت

اگر پس از ارتقا مشکلی مشاهده شد، از بکاپ کامل و Release قبلی پنل/Engine استفاده کنید. دیتابیس 3x-ui، Ruleها و سرویس Engine را صرفاً برای رفع مشکل پنل حذف یا پاک‌سازی نکنید.
