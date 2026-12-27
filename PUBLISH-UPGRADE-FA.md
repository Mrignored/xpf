# آپدیت به XuiFactor 0.8.1 و XPF 1.6.3

ترتیب مهم است: **اول موتور، بعد پنل، آخر سرور.** پنل 1.6.3 موتور 0.8.1 را از Release گیت‌هاب دانلود می‌کند.

## ۱) موتور (XuiFactor)

روی هر کامپیوتری که git دارد و به گیت‌هابت دسترسی دارد. دو فایل patch را در پوشه‌ای که دستورها را از آن اجرا می‌کنی بگذار.

```bash
git clone -c core.autocrlf=false https://github.com/Mrignored/XuiFactor
cd XuiFactor
git apply ../XuiFactor-0.8.1.patch
git add -A
git commit -m "XuiFactor 0.8.1: fix database locking"
git push
```

بعد در گیت‌هاب: **Actions → Release → Run workflow**

- `tag`: `v0.8.1`
- `title`: `XuiFactor v0.8.1`
- `notes_mode`: `file`
- `notes_file`: `docs/releases/v0.8.1.md`

صبر کن تا سبز شود و در **Releases** چهار فایل (amd64 و arm64 به‌همراه `.sha256`) دیده شود.
اگر قرمز شد، ادامه نده و لاگ آن را بفرست.

## ۲) پنل (XPF)

```bash
cd ..
git clone -c core.autocrlf=false https://github.com/Mrignored/xpf
cd xpf
git apply ../xpf-1.6.3.patch
git add -A
git commit -m "XPF 1.6.3: pin XuiFactor 0.8.1"
git push
```

Workflow خودش اجرا می‌شود، تست می‌گیرد و Release با تگ `v1.6.3` می‌سازد.

## ۳) سرور

اول از دیتابیس پنل بکاپ بگیر:

```bash
python3 -c "import sqlite3;s=sqlite3.connect('/etc/x-ui/x-ui.db');d=sqlite3.connect('/root/x-ui-before-update.db');s.backup(d);d.close()"
```

بعد:

```bash
sudo xfp update
```

اگر `xfp` دیگر روی سرور نیست:

```bash
bash <(curl -Ls https://raw.githubusercontent.com/Mrignored/xpf/main/install.sh) --web
```

## ۴) بررسی

```bash
xui-factor version                 # باید 0.8.1 باشد
systemctl status xui-factor --no-pager
python3 -c "import sqlite3;print(sqlite3.connect('/etc/x-ui/x-ui.db').execute(\"select name from sqlite_master where name='idx_xui_factor_events_once'\").fetchall())"
journalctl -u xui-factor -n 50 --no-pager
```

خروجی دستور سوم باید نام ایندکس را نشان دهد (بعد از اینکه سرویس یک بار اجرا شده باشد).

چون قبلاً رکوردهای فاکتور را حذف کرده‌ای، **ضریب‌ها را باید دوباره ثبت کنی** و `legacy_owner` را در صفحه‌ی نگهداری بررسی کنی.
پیشنهاد: اول روی یک اینباند ضریب بگذار و مصرف یک کلاینت تست را چک کن، بعد بقیه را ثبت کن. ۲ تا ۳ روز هم CPU را زیر نظر داشته باش.

## اگر مشکلی پیش آمد

`sudo systemctl disable --now xui-factor` ضریب را متوقف می‌کند و خود 3x-ui عادی کار می‌کند.
