# انتشار XPF 1.5.3 روی GitHub و ارتقا روی سرور (Windows + Ubuntu)

این راهنما برای مخزن `Mrignored/xpf`، شاخه‌ی `main`، یک Master با SQLite و موتور رسمی XuiFactor `0.7.0` نوشته شده است.

## قبل از شروع

- نسخه‌ی فعلی مخزن عمومی XPF برابر `1.5.2` بوده؛ بسته‌ی `1.5.3` یک نسخه‌ی اصلاح‌شده‌ی پیشنهادی است و تا وقتی مراحل GitHub را انجام نداده‌ای، روی مخزن یا سرورت منتشر نشده است.
- این بسته آرشیو رسمی موتور `0.7.0` برای AMD64 را داخل `vendor/` دارد. Hash مورد انتظار: `c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3`.
- برای ARM64 فایل موتور داخل ZIP نیست؛ نصب‌کننده آن را از Release رسمی می‌گیرد و Hash ثابت را بررسی می‌کند، پس سرور ARM64 باید به GitHub دسترسی داشته باشد.
- هیچ تضمین «بدون هیچ ایراد» برای محیط عملیاتی وجود ندارد. تست‌های این بسته با باینری واقعی 0.7.0 و دیتابیس آزمایشی انجام شده‌اند؛ تست نهایی روی نسخه‌ی واقعی دیتابیس و Nodeهای تو هنوز لازم است.

## بخش A — انتشار در GitHub از Windows

### 1) از مخزن فعلی بکاپ بگیر

در PowerShell:

```powershell
cd $HOME\Desktop
git clone --mirror https://github.com/Mrignored/xpf.git xpf-backup.git
```

اگر مخزن را از قبل Clone کرده‌ای، لازم نیست دوباره Clone کنی؛ قبل از ادامه مطمئن شو تغییر محلیِ لازم‌داری‌ات Commit شده و `git status --short` خالی است.

### 2) مخزن اصلی را آماده کن

اگر هنوز Clone نداری:

```powershell
cd $HOME\Desktop
git clone https://github.com/Mrignored/xpf.git xpf
```

سپس:

```powershell
cd $HOME\Desktop\xpf
git fetch origin
git switch main
git pull --ff-only origin main
git status --short
```

دستور آخر باید خروجی خالی بدهد. اگر فایل تغییریافته نشان داد، اول آن را بررسی و Commit یا جداگانه Backup کن؛ مرحله‌ی کپی بعدی فایل‌های محلیِ موجود را جایگزین می‌کند.

### 3) ZIP کامل را Extract کن

فرض می‌کنیم فایل را در Downloads ذخیره کرده‌ای:

```powershell
$Zip = "$HOME\Downloads\xpf-v1.5.3-full-source.zip"
$Unpack = "$HOME\Downloads\xpf-v1.5.3-unpacked"
Remove-Item $Unpack -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $Zip -DestinationPath $Unpack -Force
$Source = Join-Path $Unpack "xpf-v1.5.3"
$Repo = "$HOME\Desktop\xpf"
```

مطمئن شو فایل اصلی وجود دارد:

```powershell
Test-Path "$Source\install.sh"
Test-Path "$Source\vendor\xui-factor_v0.7.0_linux_amd64.tar.gz"
Test-Path "$Source\.github\workflows\release.yml"
```

هر سه باید `True` باشند.

### 4) فایل‌های نسخه‌ی جدید را روی Clone کپی کن

این مرحله تمام محتوای مخزن را با نسخه‌ی جدید هماهنگ می‌کند، فایل‌های قدیمیِ حذف‌شده را نیز حذف می‌کند و پوشه‌ی `.git` را نگه می‌دارد:

```powershell
robocopy $Source $Repo /MIR /XD "$Repo\.git" /XF *.pyc
if ($LASTEXITCODE -ge 8) { throw "Robocopy failed with exit code $LASTEXITCODE" }
Set-Location $Repo
```

### 5) نسخه و موتور را کنترل کن

```powershell
Select-String -Path .\xfpanel\__init__.py -Pattern '__version__'
(Get-FileHash .\vendor\xui-factor_v0.7.0_linux_amd64.tar.gz -Algorithm SHA256).Hash.ToLower()
```

نسخه باید `1.5.3` و Hash باید دقیقاً این مقدار باشد:

```text
c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3
```

### 6) تغییرات را Commit و Push کن

```powershell
git status --short
git add -A
git diff --cached --stat
git commit -m "v1.5.3: XuiFactor 0.7.0 Master Node support"
git push origin main
```

قبل از Commit، در `git diff --cached --stat` باید پوشه‌های `.github`، `tests`، `tools`، `xfpanel` و `vendor` را ببینی. اگر `vendor/xui-factor_v0.7.0_linux_amd64.tar.gz` در فهرست نیست، Push نکن.

### 7) نتیجه‌ی GitHub Actions را بررسی کن

- صفحه‌ی [Actions مخزن](https://github.com/Mrignored/xpf/actions) را باز کن.
- Workflow باید تست‌های Python را با دانلود و تأیید Hash موتور رسمی `0.7.0`، بررسی ترجمه‌ها و UI smoke اجرا کند.
- فقط وقتی تمام مراحل سبز شدند، Workflow به‌طور خودکار تگ `v1.5.3` و GitHub Release را می‌سازد.
- تگ را دستی نساز و تا سبزشدن Actions روی سرور Update نزن.
- اگر Actions خطا داد، Release ساخته نمی‌شود؛ خروجی همان Job را بررسی کن. اگر `v1.5.3` از قبل در بخش Releases یا Tags وجود دارد، قبل از Push باید نسخه را به `1.5.4` تغییر دهی؛ Workflow نسخه‌ی تکراری را جایگزین نمی‌کند.

لینک‌های کنترل:
- [کد مخزن](https://github.com/Mrignored/xpf)
- [Actions](https://github.com/Mrignored/xpf/actions)
- [Releases](https://github.com/Mrignored/xpf/releases)

## بخش B — آماده‌سازی Master قبل از ارتقا

این بخش را روی **Master** اجرا کن، نه Nodeها.

### 1) بکاپ کامل بگیر

```bash
sudo xfp backup --full
```

مسیر چاپ‌شده را نگه دار و فایل را ترجیحاً خارج از همان VPS هم کپی کن. از دیتابیس SQLite نیز یک کپی مستقل داشته باش. این بکاپ را قبل از حذف Factor بررسی کن که واقعاً ایجاد شده و حجم غیرصفر دارد.

### 2) ضریب‌ها و متادیتای XuiFactor را پاک کن

طبق برنامه‌ی خودت:

```bash
sudo xfp clear-all
sudo xfp purge
```

`clear-all` ابتدا Tick نهایی می‌زند و Rule/Overrideهای فاکتور را پاک می‌کند. `purge` جدول‌های `xui_factor_*` را حذف و سرویس/Unit موتور را متوقف و حذف می‌کند. جداول و شمارنده‌های اصلی 3x-ui مثل `client_traffics` پاک یا صفر نمی‌شوند. بایت‌های اضافه‌ای که قبلاً در شمارنده‌ی 3x-ui ثبت شده‌اند نیز کسر نمی‌شوند؛ پاک‌سازی فاکتور مصرف قبلی را برنمی‌گرداند.

پس از purge، پنل وب XPF باید همچنان قابل دسترسی باشد؛ فقط Engine service و metadata فاکتور پاک می‌شوند.

### 3) 3x-ui را ارتقا بده

برای این تاریخ، آخرین نسخه‌ی پایدار 3x-ui برابر `v3.13.0` است؛ Dev build با نسخه‌ی پایدار یکی نیست. طبق روش رسمی نصب خودت، Master و Nodeهای مرتبط را با ترتیب امن ارتقا بده و صبر کن همه‌ی Migrationهای دیتابیس کامل شوند. تا وقتی وضعیت Nodeها و Xray پایدار نشده، XPF را دوباره فعال نکن.

لینک: [3x-ui Releases](https://github.com/MHSanaei/3x-ui/releases)

## بخش C — آپدیت XPF از داشبورد

1. اول مطمئن شو GitHub Release `v1.5.3` ساخته شده و Actions سبز است.
2. وارد داشبورد XPF روی Master شو.
3. کنار نسخه‌ی پنل روی «بررسی بروزرسانی» بزن.
4. باید `v1.5.3` دیده شود؛ «بروزرسانی به این نسخه» را اجرا کن.
5. در این نصب، چون `xfp purge` سرویس قدیمی را حذف کرده، نصب‌کننده بسته‌ی AMD64 همراه Release را با SHA-256 بررسی می‌کند، موتور `0.7.0` را نصب می‌کند، فایل تنظیمات موجود `/etc/xui-factor/config.json` را حفظ می‌کند و Unit سرویس را ایجاد می‌کند.
6. منتظر بمان صفحه‌ی پنل برگردد. اگر پنل بالا نیامد، از طریق SSH لاگ سرویس وب و `journalctl` را بررسی کن؛ دستورات تشخیصی در بخش بعد آمده است.

## بخش D — بررسی سلامت قبل از ساخت دوباره‌ی ضریب‌ها

روی Master:

```bash
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json version
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json doctor
sudo xfp doctor
sudo xfp node-factor status
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json report
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json reconcile --dry-run
sudo systemctl status xui-factor --no-pager
```

انتظارها:
- نسخه‌ی موتور حداقل `0.7.0` باشد.
- نقش پنل Master شناسایی شود.
- `factor_on_managed_node` روی Master خاموش باشد.
- `doctor` خطای ساختاری یا دیتابیس ندهد. چون بعد از `purge` جدول‌های `xui_factor_*` عمداً حذف شده‌اند، ممکن است تا قبل از ثبت اولین ضریب هشدار `metadata tables are missing` ببینی؛ اگر در پایان `doctor: OK` و کد خروجی صفر باشد، این هشدار در این مرحله طبیعی است.
- `reconcile --dry-run` فقط پیش‌نمایش بدهد؛ خروجی را بخوان و دستور Reconcile واقعی را بدون نیاز اجرا نکن.

اگر `doctor` یا `reconcile --dry-run` خطا داد، هنوز ضریب اصلی ثبت نکن. خروجی کامل دستورات را نگه دار.

## بخش E — تست محدود و بازگرداندن ضریب‌ها

1. یک کاربر آزمایشی انتخاب کن که روی Inbound محلی Master و یک یا دو Inbound نودی وجود دارد.
2. ابتدا ضریب آزمایشی را فقط روی Inbound محلی بگذار و مصرف/گزارش را بررسی کن.
3. سپس برای همان کاربر روی Inbound متعلق به Node دیگر ضریب جداگانه ثبت کن.
4. در صفحه‌ی Clients باید وضعیت «چندگانه» و در Tooltip، Node/Inbound و ضریب‌ها دیده شود.
5. حذف ضریب یک Node نباید قانون Node یا Master دیگر را حذف کند.
6. پس از تأیید چند بازه‌ی Tick و تطبیق اعداد گزارش با شمارنده‌های 3x-ui، ضریب‌های اصلی را دوباره تعریف کن.

روی Master گزینه‌ی Node-side factoring را روشن نکن و روی Nodeها موتور دوم نصب نکن. XuiFactor `0.7.0` در تست یکپارچه‌ی این پروژه به‌صورت Master، شمارنده‌ی محلی و شمارنده‌های per-Node را جداگانه آزمایش کرده است؛ تست واقعی روی VPS خودت همچنان معیار نهایی است.

## در صورت بروز مشکل

قبل از هر تغییر دستی، خروجی این‌ها را ذخیره کن:

```bash
sudo systemctl status xui-factor --no-pager
sudo journalctl -u xui-factor -n 150 --no-pager
sudo xfp doctor
sudo /usr/local/bin/xui-factor --config /etc/xui-factor/config.json doctor
```

در صورت شکست نصب موتور، نصب‌کننده تلاش می‌کند فایل‌های قبلی، پیکربندی و وضعیت سرویس را Rollback کند. فایل بکاپ کامل SQLite را نگه دار و دیتابیس اصلی 3x-ui را دستی حذف یا صفر نکن.
