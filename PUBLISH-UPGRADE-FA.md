# آپدیت به XuiFactor 0.8.2 و XPF 1.6.4

ترتیب مهم است: **اول موتور، بعد پنل، آخر سرور.** پنل 1.6.4 موتور 0.8.2 را از Release گیت‌هاب دانلود می‌کند.

دو فایل patch را دانلود کن تا در پوشه‌ی `Downloads` باشند. دستورها برای PowerShell هستند و **هر خط را جدا** اجرا کن.

## ۱) موتور (XuiFactor)

```powershell
cd $HOME\XuiFactor
git pull
git apply "$HOME\Downloads\XuiFactor-0.8.2.patch"
git add -A
git commit -m "XuiFactor 0.8.2: fix resume-all"
git push
```

بعد در گیت‌هاب: **Actions → Release → Run workflow**

- `tag`: `v0.8.2`
- `title`: `XuiFactor v0.8.2`
- `notes_mode`: `file`
- `notes_file`: `docs/releases/v0.8.2.md`

صبر کن تا سبز شود. اگر قرمز شد ادامه نده و لاگش را بفرست.

## ۲) پنل (XPF)

```powershell
cd $HOME\xpf
git pull
git apply "$HOME\Downloads\xpf-1.6.4.patch"
git add -A
git commit -m "XPF 1.6.4: client factor priority and fixes"
git push
```

Workflow خودش اجرا می‌شود و Release با تگ `v1.6.4` می‌سازد.

## ۳) سرور

اول بکاپ دیتابیس:

```bash
python3 -c "import sqlite3;s=sqlite3.connect('/etc/x-ui/x-ui.db');d=sqlite3.connect('/root/x-ui-before-update.db');s.backup(d);d.close()"
```

بعد:

```bash
sudo xfp update
xui-factor version                    # باید 0.8.2 باشد
systemctl status xui-factor --no-pager
```

اگر قبلاً یک بار ضریب را «غیرفعال» و دوباره «فعال» کرده‌ای، ممکن است بعضی ضریب‌ها متوقف مانده باشند. این دستور همه را برمی‌گرداند (اگر خودت عمداً ضریب را خاموش نگه داشته‌ای، اجرایش نکن):

```bash
sudo xfp enable
```

## ۴) قانون ضریب از این نسخه

| حالت | ضریب مؤثر |
|---|---|
| کلاینت ضریب خودش را دارد | ضریب کلاینت، روی همه‌ی اینباندها (مستر و نود) |
| کلاینت ضریب ندارد | ضریب اینباند |
| هیچ‌کدام | ۱ |

- ضریب کلاینت از دکمه‌ی «ضریب سراسری» در صفحه‌ی کلاینت‌ها، یا با `sudo xfp set-client EMAIL 1.2` ثبت می‌شود.
- دکمه‌ی «حذف» کلاینت را به ضریب اینباند برمی‌گرداند.
- ضریب `1` یعنی آن کلاینت ضریب نخورد، حتی اگر اینباند ضریب داشته باشد.
- حذف کلاینت در 3x-ui و ساخت دوباره‌اش یعنی کلاینت جدید؛ ضریبش را دوباره ثبت کن.
- **اگر با نسخه‌ی قبلی روی کلاینتی ضریب گذاشته‌ای** و منبعش «ضریب اختصاصی اینباندی» یا «اختصاصی» نشان داده می‌شود، یک بار دوباره ثبتش کن.

## ۵) بررسی بعد از آپدیت

روی یک کلاینت تست که اینباندهایش ضریب دارند ضریب جدا بگذار، کمی مصرف کن (هم از مستر و هم از نود) و افزایش حجمش را ببین. بعد ضریبش را حذف کن و دوباره ببین.

## اگر مشکلی پیش آمد

`sudo systemctl disable --now xui-factor` ضریب را متوقف می‌کند و خود 3x-ui عادی کار می‌کند.
