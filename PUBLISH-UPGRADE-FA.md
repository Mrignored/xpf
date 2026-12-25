# انتشار XPF 1.6.0 و ارتقای امن Master/Node

این راهنما برای انتشار نسخه‌ی `1.6.0` در مخزن عمومی `Mrignored/xpf` و سپس ارتقای نصب موجود نوشته شده است. در این نسخه، ضریب اختصاصی کلاینت بر اساس Email در تمام Inboundهای Master و Nodeهای مدیریت‌شده سراسری است.

## تغییر رفتار در 1.6.0

اولویت ضریب برای هر کلاینت:

1. اگر برای Email کلاینت ضریب سراسری وجود داشته باشد، همان ضریب در تمام Inboundها و Nodeهای متصل به Master اعمال می‌شود؛ ضریب Inbound نادیده گرفته می‌شود.
2. اگر ضریب سراسری وجود نداشته باشد، ضریب Inbound مربوط به مصرف اعمال می‌شود.
3. اگر ضریب Inbound هم وجود نداشته باشد، ضریب مؤثر `1` است.

با ثبت ضریب سراسری از پنل، Ruleهای قدیمیِ اختصاصی آن Email در سطح Inbound و Overrideهای همان Email حذف/غیرفعال می‌شوند تا نتوانند اولویت بالاتری از قانون سراسری بگیرند. Scopeهای Inbound حذف نمی‌شوند. با `remove-global-client` ضریب سراسری برداشته می‌شود و کلاینت دوباره از ضریب Inbound یا مقدار پیش‌فرض `1` استفاده می‌کند.

**محدودیت مهم Xray:** شمارنده‌ی عادی Xray بر اساس Email تجمیع می‌شود. اگر یک کلاینت روی دو Inbound یک میزبان فیزیکی مشترک باشد و ضرایب مؤثر متفاوتی داشته باشند (مثلاً یکی Scope با ضریب `1.5` و دیگری بدون Scope با ضریب پیش‌فرض `1`)، شمارنده‌ی معمولی نمی‌تواند بایت‌ها را تفکیک کند و موتور با `multi_inbound_policy=skip` از حدس‌زدن خودداری می‌کند. اگر برای همه Inboundهای مشترک Scope فعال با ضریب یکسان و صریح تعریف شود، موتور 0.7.0 آن را می‌پذیرد؛ پنل نیز Scope جدید با ضریب متفاوت از Scope فعالِ هم‌پوشان را رد می‌کند. Xray gRPC Shim می‌تواند برای ترافیک Xray محلیِ پروتکل‌های پشتیبانی‌شده این تفکیک را انجام دهد؛ برای چند Inbound روی یک Node راهکار عمومی معادل از Master وجود ندارد. Inboundهای روی Nodeهای فیزیکی متفاوت با شمارنده‌های `node_client_traffics` مستقل‌اند.

---

## بخش A — آماده‌سازی سورس و انتشار در GitHub از Windows

### 1) فایل‌ها و مسیرها

ZIP کامل و فایل `.sha256` همراه آن را در Downloads قرار دهید. مسیر Clone مخزن را در خط اول تنظیم کنید:

```powershell
$Repo = "$HOME\Desktop\xpf"   # این مسیر را با مسیر واقعی Clone خودت عوض کن
$Zip = "$HOME\Downloads\xpf-v1.6.0-full-source.zip"
$HashFile = "$Zip.sha256"
$Unpack = "$HOME\Downloads\xpf-v1.6.0-unpacked"
$Source = "$Unpack\xpf-v1.6.0"

if (!(Test-Path "$Repo\.git")) { throw "Git clone not found: $Repo" }
if (!(Test-Path $Zip)) { throw "ZIP not found: $Zip" }
if (!(Test-Path $HashFile)) { throw "SHA256 file not found: $HashFile" }
```

### 2) بررسی Hash آرشیو و استخراج

```powershell
$ExpectedHash = (Get-Content $HashFile -Raw).Trim().Split()[0].ToLower()
$ActualHash = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower()
if ($ActualHash -ne $ExpectedHash) { throw "ZIP SHA256 mismatch" }

Remove-Item $Unpack -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $Zip -DestinationPath $Unpack -Force

$Required = @(
  "install.sh",
  "xfpanel\__init__.py",
  "xfpanel\core.py",
  "tests\test_panel.py",
  "vendor\xui-factor_v0.7.0_linux_amd64.tar.gz",
  ".github\workflows\release.yml"
)
foreach ($File in $Required) {
  if (!(Test-Path (Join-Path $Source $File))) { throw "Missing file: $File" }
}
Select-String -Path (Join-Path $Source "xfpanel\__init__.py") -Pattern '__version__'
```

نسخه باید `1.6.0` باشد. Hash باینری رسمی AMD64 که داخل بسته است باید این مقدار باشد:

```text
c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3
```

### 3) بررسی وضعیت Clone و ساخت شاخه‌ی بازگشت

```powershell
Set-Location $Repo
git status --short
```

قبل از ادامه، خروجی باید خالی باشد. اگر فایل تغییرکرده یا Untracked وجود دارد، اول آن‌ها را Commit یا جداگانه ذخیره کن. سپس:

```powershell
git fetch origin
git switch main
git pull --ff-only origin main
if (!(git branch --list "backup/pre-v1.6.0")) {
  git branch backup/pre-v1.6.0
}
```

این شاخه نسخه‌ی فعلی Clone را نگه می‌دارد. خود Git history نیز در Push حفظ خواهد شد.

### 4) جایگزینی سورس

```powershell
robocopy $Source $Repo /MIR /XD "$Repo\.git" /XF *.pyc
if ($LASTEXITCODE -ge 8) { throw "Robocopy failed with exit code $LASTEXITCODE" }
Set-Location $Repo

Select-String -Path .\xfpanel\__init__.py -Pattern '__version__'
(Get-FileHash .\vendor\xui-factor_v0.7.0_linux_amd64.tar.gz -Algorithm SHA256).Hash.ToLower()
git diff --check
git status --short
git diff --stat
```

`robocopy /MIR` فایل‌های قدیمی خارج از `.git` را هم حذف می‌کند تا Clone دقیقاً با ZIP نسخه‌ی جدید منطبق شود؛ به همین دلیل بررسی Clean بودن Clone و ساخت شاخه‌ی پشتیبان در مرحله‌ی قبل الزامی است.

### 5) Commit و Push

```powershell
git add -A
git diff --cached --stat
git commit -m "v1.6.0: global per-client traffic factors"
git push origin main
```

### 6) GitHub Actions و Release

Workflow موجود در `.github/workflows/release.yml` پس از Push به `main`، باینری رسمی XuiFactor `0.7.0` را دریافت و SHA-256 آن را بررسی می‌کند؛ سپس تست‌های Python integration، بررسی ترجمه‌ها و UI smoke را اجرا می‌کند. فقط اگر Job موفق شود، نسخه را از `xfpanel/__init__.py` می‌خواند و Release جدید `v1.6.0` را به‌صورت خودکار می‌سازد. **Tag را دستی نساز.**

- [GitHub Actions](https://github.com/Mrignored/xpf/actions)
- [GitHub Releases](https://github.com/Mrignored/xpf/releases)

اگر تستی قرمز شد، قبل از هر ارتقای سرور علت آن را در Actions بررسی کن. در صورت شکست Job، Release ساخته نمی‌شود.

---

## بخش B — ارتقای امن روی Master

### 1) پیش‌نیاز و بکاپ

این ارتقا را روی Master انجام بده؛ در ساختار Master/Node موتور XuiFactor فقط روی Master اجرا می‌شود. پیش از هر کاری:

```bash
sudo xfp backup --full
sudo xfp backup
sudo xfp doctor
sudo xfp node-factor status
```

مسیر هر دو بکاپ را نگه دار و وجود فایل‌های غیرخالی را بررسی کن. بکاپ کامل دیتابیس 3x-ui مهم است، چون تغییر ضریب مصرف را به شمارنده‌ی اصلی `client_traffics` اضافه می‌کند و حذف Ruleها آن بایت‌های قبلاً اعمال‌شده را برنمی‌گرداند.

### 2) ارتقای پنل

بعد از آنکه Release `v1.6.0` ساخته شد:

1. در داشبورد XPF گزینه‌ی «بررسی بروزرسانی» را بزن.
2. مطمئن شو نسخه‌ی پیشنهادی `v1.6.0` است.
3. «بروزرسانی به این نسخه» را اجرا کن.
4. بعد از بالا آمدن پنل، نسخه و سلامت را بررسی کن:

```bash
sudo xfp doctor
sudo xfp node-factor status
sudo systemctl status xui-factor --no-pager
sudo xui-factor --config /etc/xui-factor/config.json report
```

اگر مخزن آپدیت روی پنل مشخص نشده است:

```bash
sudo xfp set-repo Mrignored/xpf
```

**برای این ارتقا `xfp clear-all` یا `xfp purge` اجرا نکن.** آپدیت 1.6.0 نباید Ruleها، Overrideهای جاری، شمارنده‌ها یا دیتابیس 3x-ui را پاک کند. موتور رسمی `0.7.0` نیز لازم نیست دوباره نصب شود.

### 3) تنظیم ضریب سراسری یک کلاینت

از پنل، صفحه‌ی «ضریب کلاینت‌ها»، قسمت «ضریب اختصاصی سراسری کلاینت» را باز کن. Email و ضریب را وارد کن. این مقدار برای تمام Inboundها و Nodeهای متصل به Master اعمال می‌شود و ضریب Inbound را جایگزین می‌کند.

معادل CLI:

```bash
sudo xfp set-global-client 'client_x@example.com' 2
```

برای حذف ضریب سراسری و بازگشت به ضریب Inbound:

```bash
sudo xfp remove-global-client 'client_x@example.com'
```

برای بررسی Rule و ضریب مؤثر موتور:

```bash
sudo xui-factor --config /etc/xui-factor/config.json explain --email 'client_x@example.com' --inbound-id 32
sudo xui-factor --config /etc/xui-factor/config.json report
```

`explain` را برای یک Inbound محلی و در صورت نیاز برای یک Inbound روی Node اجرا کن؛ در هر دو باید ضریب سراسری Email دیده شود. برای تست مصرف واقعی، پیش و پس از مصرف جدید، شمارنده‌های کلاینت و گزارش Factor را مقایسه کن.

### 4) رفتار کلاینت‌هایی که قبلاً ضریب اختصاصی داشتند

ارتقای پنل به‌تنهایی Ruleهای قبلی را خودکار به حالت سراسری تبدیل نمی‌کند. برای هر کلاینتی که باید ضریب سراسری داشته باشد، همان Email را در فرم جدید وارد کن یا دستور `set-global-client` را اجرا کن. پنل در همان عملیات Ruleهای Inbound-محور و Overrideهای قدیمی همان Email را پاک می‌کند و Scopeهای Inbound را نگه می‌دارد.

اگر قبلاً فقط ضریب Inbound تعریف کرده‌ای و کلاینت ضریب اختصاصی ندارد، لازم نیست کاری انجام بدهی؛ همان ضریب Inbound ادامه پیدا می‌کند و در نبود آن ضریب `1` است.

---

## مرزهای فنی که باید قبل از تعریف ضرایب بدانی

- یک Email با ضریب سراسری واحد می‌تواند روی Inboundهای محلی Master و Nodeهای فیزیکی متفاوت باشد؛ موتور برای Nodeهای متصل، آمار `node_client_traffics` را جداگانه می‌خواند.
- دو Inbound روی همان میزبان با ضریب‌های مؤثر متفاوت برای یک Email، با شمارنده‌ی عادی Xray قابل تفکیک نیستند؛ برای نمونه یک Inbound با Scope ضریب ۱٫۵ و Inbound دیگر بدون Scope با ضریب پیش‌فرض ۱ باعث `multi_inbound_policy=skip` می‌شود. اگر همه Inboundهای مشترک Scope فعال با ضریب یکسان و صریح داشته باشند، موتور این حالت را می‌پذیرد؛ پنل نیز ثبت Scope جدید با ضریب متفاوت از Scope فعال هم‌پوشان را رد می‌کند.
- برای Inboundهای محلی Master، Xray gRPC Shim فقط برای پروتکل‌های پشتیبانی‌شده می‌تواند تفکیک انجام دهد. در یک Node راه‌دور که چند Inbound دارد، آمار Node در Master به‌صورت Inbound تفکیک نشده است؛ پس برای همان کلاینت، ضریب‌های متضاد روی Inboundهای همان Node قابل محاسبه‌ی دقیق نیستند.
- Exclude صریح موتور همچنان از ضریب سراسری هم اولویت بالاتری دارد؛ این رفتار محافظتی موتور است.
- موتور رسمی XuiFactor در این انتشار تغییر نمی‌کند؛ تغییرات 1.6.0 در کنترل‌پلین XPF است و با باینری واقعی `0.7.0` تست می‌شود.
