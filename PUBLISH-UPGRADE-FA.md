# آپدیت پنل به XPF 1.6.5

فقط پنل تغییر کرده است. **موتور همان 0.8.2 است** و لازم نیست دوباره Release بسازی.

فایل `xpf-1.6.5.patch` را دانلود کن تا در پوشه‌ی `Downloads` باشد. دستورها برای PowerShell هستند و **هر خط را جدا** اجرا کن.

## ۱) گیت‌هاب

```powershell
cd $HOME\xpf
git pull
git apply "$HOME\Downloads\xpf-1.6.5.patch"
git add -A
git commit -m "XPF 1.6.5: new panel design and copyable DELETE"
git push
```

اگر `git apply` خطا داد، ادامه نده و متن خطا را بفرست.

Workflow خودش اجرا می‌شود و Release با تگ `v1.6.5` می‌سازد. صبر کن تا سبز شود.

## ۲) سرور

اول بکاپ دیتابیس:

```bash
python3 -c "import sqlite3;s=sqlite3.connect('/etc/x-ui/x-ui.db');d=sqlite3.connect('/root/x-ui-before-update.db');s.backup(d);d.close()"
```

بعد:

```bash
sudo xfp update
```

صفحه‌ی پنل را یک بار دوباره بارگذاری کن.
