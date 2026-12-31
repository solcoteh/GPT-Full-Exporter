# GPT-Full-Exporter

ابزار محلی (local-first) برای آرشیو کامل مکالمات **Share عمومی ChatGPT**. این ابزار snapshot عمومی مکالمه را اسکن می‌کند، همه فایل‌ها و نسخه‌های رسانه‌ای قابل‌دسترسی را واقعاً دانلود می‌کند، موارد ناشناخته یا در دسترس نبودن را بی‌صدا حذف نمی‌کند، خروجی‌های آفلاین می‌سازد، آرشیو را مستقلاً بررسی می‌کند و در نهایت یک ZIP قابل انتقال می‌سازد.

> **وضعیت:** هسته فاز اول + رابط گرافیکی مدرن فاز ۲، نسخه ۰٫۲٫۰. آزموده‌شده روی Windows 10 Pro (build 19045) با Python 3.14.7 و Linux (WSL Kali) با Python 3.14.7. هیچ افزونه مرورگر، ورود به حساب، تله‌متری یا سرویس ابری وجود ندارد.
>
> **وابسته رسمی به OpenAI نیست.** ChatGPT و OpenAI علائم تجاری مالکان خود هستند. این ابزار فقط داده‌های Share عمومی را که سرویس برای مهمان عادی نمایش می‌دهد پردازش می‌کند و برای بازیابی محتوای خصوصی، حذف‌شده یا پنهان تلاش نمی‌کند.

## چه کاری واقعاً انجام می‌دهد؟

- لینک Share عمومی را اعتبارسنجی و یکدست می‌کند (`https://chatgpt.com/share/<id>`، `/share/e/<id>`، `chat.openai.com`، `www.chatgpt.com`).
- مکالمه را از endpoint عمومی Share دریافت می‌کند. اگر ممکن نبود، JSON تعبیه‌شده در HTML صفحه را می‌خواند و در نهایت (اختیاری) از مرورگر Playwright در context مهمان ایزوله استفاده می‌کند؛ DOM fallback محدود فقط آخرین راه است.
- کل گراف مکالمه را می‌پیماید: همه nodeها، مسیر فعلی، شاخه‌های خارج از مسیر، پیام‌های پنهان/میانی/ابزار/thoughts/recap و انواع ناشناخته. شمارش‌ها از «پیام‌های قابل مشاهده» جدا گزارش می‌شوند.
- کشف دارایی‌ها مستقل از downloader:
  - فایل‌های آپلودی و تولیدی از `attachments`، `content_references`، `asset_pointer` (`file-service://`، `sediment://`)، خروجی ابزارها، لیست فایل‌ها و لینک‌های sandbox؛
  - نسخه‌های رسانه وب نمایش‌داده‌شده مانند تصویر کامل (`content_url`) و thumbnail، thumbnail نتایج جست‌وجو و تصاویر تودرتوی content reference؛
  - تصاویر inline با `data:`؛
  - لینک‌های عادی فقط در `links.json` ثبت می‌شوند و crawl نمی‌شوند.
- هر فایل را جریانی (streaming) و با بافر محدود دانلود می‌کند، هم‌زمان SHA-256 می‌گیرد، نوع محتوا/امضا را بررسی می‌کند، صفحه HTML خطا را تشخیص می‌دهد، retry محدود با backoff و jitter و `Retry-After` را رعایت می‌کند، ادامه دانلود با Range همراه با ETag/Last-Modified را پشتیبانی می‌کند و فایل نهایی را فقط پس از اعتبارسنجی به‌صورت اتمیک قرار می‌دهد.
- شکست‌ها را صادقانه ثبت می‌کند: `verified`، `unavailable` (با دلیل مانند `source_safety_check_failed`، `source_internal_error`، `file_not_found`)، `reference_only` (مثلاً لینک sandbox بدون file id)، `failed`، `partial`، `excluded_by_user`.
- خروجی‌ها: JSON خام، JSON ساختاری نرمال‌شده، Markdown قابل مشاهده و کامل، HTML آفلاین امن، TXT، ZIP بررسی‌شده و PDF اختیاری. نمایش خوانا را می‌توان با `--include-node`/`--include-branch` و `--exclude-node`/`--exclude-branch` فقط به پیام‌ها یا شاخه‌های خاص محدود کرد؛ JSON خام، `conversation.json`، manifest و فایل‌ها همیشه کامل می‌مانند.
- استخراج مشتق اختیاری با `--extract-contents` در پوشه جدا `extracted/`: آرشیوهای ZIP/7z/RAR به‌صورت امن (محافظت در برابر zip slip، symlink، رمزگذاری، حجم/عمق/نسبت فشرده‌سازی مشکوک)، متن PDF با `pypdf`، متن DOCX، فایل‌های متنی، **OCR محلی تصاویر** با Tesseract (`--ocr`) و **متن‌سازی محلی صدا/ویدیو** با مدل کش‌شده `faster-whisper` (`--transcribe-media`). هیچ سرویس ابری/OCR/AI فراخوانی نمی‌شود.
- رابط گرافیکی مدرن با تم تیره (`python -m gpt_full_exporter gui` یا `gpt-full-exporter-gui`، وابستگی اختیاری `customtkinter`): اسکن چند لینک، جدول دارایی‌ها با جست‌وجو/فیلتر/چک‌باکس، تنظیم فرمت‌ها/گزینه‌ها/پروکسی SOCKS5، پیشرفت زنده با Pause/Cancel/Resume، بررسی و بازکردن پوشه/گزارش/ZIP.
- آزمون‌های واحد/یکپارچه آفلاین روی سرور محلی؛ ابزار ممیزی مستقل زنده که از کد exporter import نمی‌کند.

## پیش‌نیازها

- Python **3.10+** (آزموده‌شده با CPython 3.14.7 روی Windows 10 Pro build 19045 و WSL Kali Linux).
- Windows 10/11 و Linux (WSL آزموده شد)؛ macOS فعلاً اهمیت کمتری دارد و آزموده نشده است.
- وابستگی اصلی: `requests`.
- افزونه‌های اختیاری (در `pyproject.toml` و `requirements.lock`):
  - `PySocks` برای **فقط پروکسی SOCKS5**: `--proxy 127.0.0.1:10808`، `socks5://IP:PORT` یا `socks5h://IP:PORT`. پروکسی HTTP/HTTPS فعلاً عمداً موکول شده است.
  - `playwright` + مرورگر محلی Chromium/Edge برای PDF و fallback مرورگر (روی این محیط live تأیید شد).
  - `pypdf` برای متن PDF، `py7zr` برای 7z و `UnRAR.exe`/`unrar` محلی برای RAR.
  - `faster-whisper` برای متن‌سازی محلی صدا/ویدیو با مدل کش‌شده و `Tesseract` برای OCR محلی تصاویر.
  - `customtkinter` برای رابط گرافیکی مدرن.
- تنظیمات پروکسی سیستم تغییر نمی‌کند؛ اتصال پیش‌فرض مستقیم است.

## نصب روی Windows PowerShell

```powershell
cd path\to\GPT-Full-Exporter
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
```

اگر پوشه `Scripts` در `PATH` نیست:

```powershell
python -m gpt_full_exporter --help
# یا مسیر کامل:
& "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\Scripts\gpt-full-exporter.exe" --help
```

Linux/macOS:

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
gpt-full-exporter --help
```

اجرای آزمون‌های آفلاین (بدون شبکه و بدون مرورگر):

```powershell
python -m unittest discover -s tests -v
```

## شروع سریع

```powershell
# اسکن بدون دانلود بدنه فایل‌ها
python -m gpt_full_exporter scan "https://chatgpt.com/share/<share-id>" --json

# خروجی با فرمت‌های پیش‌فرض (json, md, html, txt, zip)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports

# خروجی کامل همراه PDF
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --name my-archive --formats json,md,html,txt,zip,pdf

# از پروکسی SOCKS5 محلی (فقط SOCKS5 پشتیبانی می‌شود؛ credential ذخیره نمی‌شود)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --proxy 127.0.0.1:10808 --timeout 60
# معادل: --proxy socks5h://127.0.0.1:10808 یا --proxy socks5://127.0.0.1:10808

# انتخاب فقط تصاویر یا حذف موارد مشخص
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --include-type image
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --exclude-type web_media --exclude-id asset-0003,blocked.txt

# چند لینک (batch): هر خط یک لینک؛ خط خالی و کامنت # نادیده گرفته می‌شود؛ تکراری‌ها رد می‌شوند
python -m gpt_full_exporter batch --input .\authorized-share-links.txt --output .\exports `
  --formats json,md,html,txt,zip,pdf --proxy socks5h://127.0.0.1:10808

# ادامه خروجی ناقص/لغوشده (فایل‌های verified پس از بررسی SHA-256 دوباره استفاده می‌شوند)
python -m gpt_full_exporter resume .\exports\<archive>\.state\state.json --proxy socks5h://127.0.0.1:10808
python -m gpt_full_exporter resume .\exports\<archive> --retry-failed --proxy socks5h://127.0.0.1:10808

# استخراج مشتق اختیاری (اصل فایل‌ها دست‌نخورده می‌مانند)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports --extract-contents
# به‌همراه OCR محلی و/یا متن‌سازی محلی صدا/ویدیو با مدل کش‌شده
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports `
  --extract-contents --ocr --transcribe-media --whisper-model small

# فیلتر فقط-نمایش پیام/شاخه (JSON خام، JSON نرمال، manifest و فایل‌ها کامل می‌مانند)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports `
  --include-branch <node-id> --exclude-node <node-id>

# تشخیصی: اجبار به fallback مرورگر (با Edge + SOCKS5 به‌صورت زنده تأیید شد)
python -m gpt_full_exporter scan "https://chatgpt.com/share/<share-id>" --browser-fallback-only --json

# اجرای رابط گرافیکی مدرن
python -m gpt_full_exporter gui --output .\exports --locale fa
# یا پس از نصب: gpt-full-exporter-gui --locale fa

# بررسی مستقل و آفلاین پوشه یا ZIP
python -m gpt_full_exporter verify .\exports\<archive>
python -m gpt_full_exporter verify .\exports\<archive>.zip --json
```

سایر گزینه‌ها: `--interactive` (فقط در ترمینال)، `--include-node/--include-message/--include-branch`، `--exclude-node/--exclude-message/--exclude-branch`، `--ocr`، `--transcribe-media`، `--whisper-model`، `--browser-fallback-only`، `--pdf-engine msedge|chrome|chromium`، `--strict-verify/--no-strict-verify`، `--concurrency 1..16`، `--retries 0..10`، `--request-delay`، `--connect-timeout`، `--no-browser-fallback`، `--locale en|fa`، `--json`، `--log-level`.

### انتخاب پیام / شاخه برای نمایش

- `--include-node` (معادل‌ها: `--include-message`، `--include-branch`) شناسه node می‌گیرد. هر شناسه معتبر مسیر ریشه تا آن node را انتخاب می‌کند؛ با چند شناسه اجتماع مسیرها نمایش داده می‌شود. بنابراین یک شاخه off-path همراه با زمینه والدهایش نمای اصلی می‌شود.
- `--exclude-node` (معادل‌ها: `--exclude-message`، `--exclude-branch`) آن node و همه فرزندانش را از نماهای خوانا حذف می‌کند. حذف بر شمول اولویت دارد.
- این انتخاب **فقط روی رندر** اثر دارد: `share-response.json`، `conversation.json`، manifest، لینک‌ها و فایل‌های آرشیو فیلتر نمی‌شوند. `selection.view` در manifest/report ثبت می‌شود و شناسه ناشناخته هشدار `view_node_not_found` می‌دهد.

### پروکسی SOCKS5

فقط پروکسی SOCKS5 پشتیبانی می‌شود. IP/میزبان و پورت را بدهید (`--proxy 127.0.0.1:10808` معادل `socks5h://127.0.0.1:10808` است؛ `socks5://` هم پذیرفته می‌شود). پروکسی HTTP/HTTPS با پیام واضح رد می‌شود و برای بعد موکول شده است. credential در حافظه می‌ماند و در state/report/log ذخیره نمی‌شود. در GUI از فیلدهای IP/host و Port بخش **SOCKS5 proxy** استفاده کنید.

با `--json` خروجی ماشینی به stdout و پیشرفت/لاگ به stderr می‌رود. پیام‌های CLI با `--locale fa` فارسی هستند؛ کد، نام فیلدها، reason codeها و تست‌ها انگلیسی می‌مانند.

## فرمت‌های خروجی

| فرمت | فایل(ها) | توضیح |
|---|---|---|
| `json` | `conversation.json` | ساختار نرمال‌شده با حفظ کامل محتوا: همه nodeها، گراف، پیام‌های خام، دارایی‌ها و شمارش‌ها. |
| `md` | `conversation.visible.md`، `conversation.md` | نمای مسیر قابل مشاهده در برابر نمای کامل شامل پیام‌های پنهان/ابزار/thoughts/شاخه‌ها و inventory. |
| `html` | `conversation.html` | نمایشگر آفلاین self-contained: CSS داخلی، بدون script/iframe/بارگذاری خودکار remote، محتوای غیرقابل‌اعتماد escape شده. |
| `txt` | `conversation.txt` | متن ساده UTF-8 (جایگزین داده خام/ساختاری نیست). |
| `zip` | `<archive-name>.zip` در کنار پوشه | ساخت streaming با پشتیبانی ZIP64؛ بدون `.state/` و `.work/`؛ پس از ساخت باز و بررسی می‌شود. |
| `pdf` | `conversation.pdf` | اختیاری؛ از HTML با Playwright و Edge/Chrome/Chromium محلی و شبکه مسدود ساخته می‌شود. اگر ممکن نباشد صادقانه ناموفق می‌شود و مانع خروجی اصلی نمی‌شود. |

فرمت‌های پیش‌فرض `json,md,html,txt,zip` هستند؛ برای PDF باید `pdf` را اضافه کنید. نام پیش‌فرض آرشیو از عنوان sanitize‌شده مکالمه (یا Share ID) ساخته می‌شود و در برخورد نام، پسوند عددی پایدار می‌گیرد و فایل موجود را بازنویسی نمی‌کند.

## ساختار آرشیو

```text
<archive-name>/
  README.md / README.fa.md        راهنمای استفاده و حریم خصوصی
  conversation.json               ساختار نرمال‌شده
  conversation.visible.md         مسیر اصلی قابل مشاهده
  conversation.md                 نمای کامل (همه nodeها، شاخه‌ها، جزئیات پنهان/ابزار، inventory)
  conversation.html               نمایشگر آفلاین امن
  conversation.txt                متن ساده
  conversation.pdf                اختیاری
  manifest.json                   inventory کامل دارایی‌ها، وضعیت‌ها، هش‌ها و متادیتای raw
  links.json                      ارجاعات لینک/رسانه/فایل و نگاشت به node
  report.json / report.md         گزارش ماشینی/انسانی کامل بودن، پوشش و محدودیت‌ها
  verification.json               آخرین نتیجه بررسی مستقل
  checksums.sha256                SHA-256 همه فایل‌های آرشیو (به‌جز خودش)
  raw/share-response.json         بایت‌های واقعی JSON عمومی (یا JSON مشتق مستندشده)
  raw/page.html                   فقط اگر مفید و کوچک باشد
  raw/sources-index.json          روش‌ها، تلاش‌ها، زمان‌ها، هش‌ها و نسخه parser
  files/uploaded|generated|other/ فایل‌های اصلی دست‌نخورده
  assets/external-media/images/   نسخه‌های رسانه وب (full/thumbnail/search_thumbnail)
  assets/inline/                  تصاویر data:URL رمزگشایی‌شده
  extracted/                      فقط با --extract-contents (مشتق)
  logs/export.log                 لاگ پاک‌سازی‌شده
  .state/state.json               وضعیت resume (خارج از checksum و ZIP)
```

### خام، نرمال‌شده و مشتق

- `raw/share-response.json` وقتی `exactServerBytes=true` است دقیقاً همان بایت‌های پاسخ endpoint عمومی است. اگر از HTML یا مرورگر بازیابی شده باشد، JSON بازنویسی‌شده مستند (`exactServerBytes=false`) است.
- snapshot صفحه HTML بزرگ‌تر از ۱ مگابایت که فقط پوسته برنامه است و state مکالمه داخلش نیست، حذف می‌شود (`page_snapshot_omitted` همراه با هش/اندازه در `raw/sources-index.json`). صفحات کوچک/مفید یا صفحات لازم برای بازیابی state نگه داشته می‌شوند.
- بایت‌های `files/` و `assets/` هرگز تبدیل، تغییر اندازه، برش یا بازفشرده‌سازی نمی‌شوند. خروجی مشتق فقط در `extracted/` قرار می‌گیرد.
- پاسخ API عمومی می‌تواند حاوی فیلدهای فرّار باشد (مثلاً شناسه موقت root). بایت‌ها همان‌طور که دریافت شده‌اند آرشیو می‌شوند؛ ممیزی مستقل محتوای معنایی، هش فایل خام در برابر manifest و بایت‌های دارایی‌ها را مقایسه می‌کند.

## وضعیت نتیجه و کد خروج

| وضعیت | معنا |
|---|---|
| `complete_within_discovered_scope` | همه دارایی‌های انتخاب‌شده در دامنه کشف‌شده عمومی با بررسی واقعی تأیید شدند. این ادعای کامل بودن محتوای خصوصی/حذف‌شده/پنهان‌شده توسط منبع نیست. |
| `partial` | حداقل یک دارایی انتخاب‌شده `unavailable`، `failed`، `partial` یا `reference_only` است، یا خروجی لغو شده، یا همه دارایی‌ها با انتخاب کاربر حذف شده‌اند. |
| `unavailable` | خود Share یا داده لازم در دسترس نیست و ساخت آرشیو ممکن نیست. |
| `failed` | خطای غیرقابل بازیابی؛ state و گزارش تا حد امکان حفظ می‌شوند. |

کدهای خروج: `0` کامل در دامنه کشف‌شده، `2` ناقص/در دسترس نبودن/محدودیت پوشش، `1` خطای جدی، `3` ورودی/آرگومان نامعتبر، `130` لغو توسط کاربر (state حفظ می‌شود).

حذف‌شده‌ها هرگز verified حساب نمی‌شوند. اگر همه دارایی‌های انتخاب‌شده تأیید شوند، نتیجه «کامل در دامنه انتخاب‌شده» است و `excluded_by_user_scope` به‌عنوان محدودیت ثبت می‌شود. تعریف‌ها داخل `report.json` هم می‌آیند.

### فرمول‌های پوشش

- `assetCoverage = verified_selected_assets / selected_assets`
- `downloadableAssetCoverage = verified_selected_downloadable_assets / selected_downloadable_assets` (`reference_only` از مخرج حذف می‌شود)
- `knownByteCoverage = sum(actual bytes of verified selected assets with a declared size) / sum(declared bytes of selected assets with a known size)`؛ اگر اندازه اعلامی هیچ دارایی معلوم نباشد `null` است. رسانه وب معمولاً اندازه اعلامی ندارد و از صورت و مخرج حذف می‌شود.

مخرج همیشه snapshot عمومی کشف‌شده است، نه کل حساب خصوصی.

## انتخاب دارایی‌ها

- `--include-type` / `--exclude-type`: نام kind یا category (مفرد/جمع، با ویرگول و قابل تکرار). نمونه: `image`، `video`، `audio`، `document`، `archive`، `text`، `code`، `uploaded`، `generated`، `web_media`، `inline`، `file`، `media`، `web`.
- `--include-id` / `--exclude-id`: شناسه دارایی (`asset-0003`)، شناسه فایل مبدأ، نام اصلی یا نام sandbox؛ با ویرگول و قابل تکرار.
- includeها OR می‌شوند و excludeها اولویت دارند. شناسه ناشناخته هشدار `selection_id_not_found` می‌سازد.
- هر دارایی حذف‌شده در `manifest.json` با `status=excluded_by_user` می‌ماند و دانلود نمی‌شود.

انتخاب/حذف در سطح پیام یا شاخه برای **نمایش** با `--include-node`/`--exclude-node` (معادل‌های `--include-branch`/`--exclude-branch`) پیاده‌سازی شده است و فقط روی رندر اثر دارد؛ گراف کامل و همه فایل‌ها در JSON و manifest می‌مانند. انتخاب دارایی‌ها (نوع/شناسه) دانلود واقعی را کنترل می‌کند و دارایی حذف‌شده هرگز دانلود نمی‌شود. [Known issues](docs/known-issues.md)

## بررسی آفلاین (`verify`)

- وجود فایل‌های لازم و خروجی‌های اعلام‌شده در manifest؛
- SHA-256 همه فایل‌های `checksums.sha256` و کامل بودن لیست؛
- نسخه schema، اندازه/هش raw در برابر manifest، سازگاری هش raw بین `conversation.json` و manifest؛
- وجود و اندازه/هش واقعی هر دارایی verified و تطابق اندازه اعلامی منبع؛
- نبود فایل غیرمنتظره برای دارایی‌های non-verified؛
- تطابق شمارش‌های report با manifest و معتبر بودن وضعیت؛
- سالم بودن لینک‌های محلی Markdown/HTML (با URL-decode و جلوگیری از خروج از مسیر آرشیو)؛
- نبود `<script>`، iframe/object/embed، event handler، `javascript:`، بارگذاری remote یا CSS خارجی در HTML؛
- برای ZIP: سلامت آرشیو، استخراج امن در پوشه موقت و بررسی داخلی checksum/manifest.

## امنیت و حریم خصوصی (خلاصه)

- local-first؛ بدون تله‌متری، ابر، تبدیل خارجی یا سرویس AI/OCR/متن‌سازی بیرونی. OCR با Tesseract محلی، متن‌سازی با مدل کش‌شده `faster-whisper` و ffmpeg محلی، 7z با `py7zr` و RAR با `UnRAR` محلی انجام می‌شود.
- فقط API منبع و میزبان‌های عمومی رسانه contacted می‌شوند؛ **فقط پروکسی SOCKS5** پشتیبانی می‌شود (`IP:PORT`، `socks5://` یا `socks5h://`). پروکسی HTTP/HTTPS فعلاً پشتیبانی نمی‌شود و با پیام واضح رد می‌شود.
- فقط API منبع و میزبان‌های عمومی رسانه contacted می‌شوند. درخواست‌های provider یک کوکی مهمان تصادفی `oai-did` دارند؛ دانلودهای خارجی/CDN در نشست جداگانه و بدون کوکی/Authorization انجام می‌شوند.
- URLهای امضاشده فقط برای همان منبع استفاده می‌شوند، در log/report نوشته نمی‌شوند و در صورت انقضا از مسیر عادی همان Share دوباره resolve می‌شوند.
- سیاست SSRF: رد HTTP غیر HTTPS برای مقصد عمومی، credential داخل URL، localhost، IPهای خصوصی/link-local/metadata و دامنه‌هایی که به IP غیرعمومی resolve می‌شوند؛ همه redirectها دوباره اعتبارسنجی می‌شوند. محدودیت: DNS پیش از اتصال resolve می‌شود؛ ریسک DNS rebinding کاملاً حذف نشده و در [Security & privacy](docs/security-privacy.md) مستند است.
- ورودی‌های غیرقابل‌اعتماد escape/sanitize می‌شوند؛ `eval`، اجرای script و بازکردن/اجرای خودکار فایل‌های دانلودشده وجود ندارد.
- آرشیو خام حاوی داده مکالمه است؛ آن را خصوصی بدانید و در `.private/` یا مسیر ignore‌شده نگه دارید.

## رفع اشکال

| نشانه | معنا / اقدام |
|---|---|
| `source_safety_check_failed` | منبع برای آن فایل لینک دانلود نداد؛ `unavailable` ثبت می‌شود و موفق حساب نمی‌شود. |
| `source_internal_error` | خطای داخلی منبع در resolve فایل؛ قابل retry است؛ بعداً با `resume --retry-failed` دوباره امتحان شود. |
| `file_not_found` یا HTTP 404/410 | فایل در snapshot عمومی ارائه نشده است. |
| `reference_only` / `sandbox_path_without_file_id` | پیام لینک `sandbox:` دارد ولی file id یا هویت دانلود ارائه نشده؛ لینک و وضعیت حفظ می‌شود. |
| `page_snapshot_omitted` | HTML صفحه یک app shell چندمگابایتی بدون state مکالمه بود و عمداً حذف شد. |
| خطای `pdf` با `pdf_engine_unavailable` | Playwright یا مرورگر Chromium/Edge نصب نیست؛ `.[pdf]` را نصب کنید یا `pdf` را حذف کنید. |
| خطای پروکسی SOCKS | `.[socks]` (`PySocks`) را نصب کنید یا `--proxy` را بردارید. فقط SOCKS5 پذیرفته می‌شود: `--proxy IP:PORT` یا `socks5://` یا `socks5h://`؛ HTTP/HTTPS موکول شده است. |
| باز نشدن GUI / نبود customtkinter | `python -m pip install -e ".[gui]"` (یا نصب `customtkinter`) و سپس `python -m gpt_full_exporter gui`. |
| `ocr_engine_missing` | Tesseract محلی نصب نیست؛ مسیر پیش‌فرض ویندوز `C:\Program Files\Tesseract-OCR\tesseract.exe` خودکار شناسایی می‌شود یا `GFE_TESSERACT` را تنظیم کنید. زبان‌ها در `tessdata` و متغیر `GFE_TESSERACT_LANG`. |
| `whisper_model_not_cached` | مدل `faster-whisper` در کش محلی نیست؛ مدل را از قبل (آنلاین) دانلود کنید یا `GFE_WHISPER_ALLOW_DOWNLOAD=1` را برای دریافت صریح مدل تنظیم کنید (داده مکالمه آپلود نمی‌شود). |
| 7z / RAR skipped یا blocked | 7z به `py7zr` (`.[7z]`) و RAR به `UnRAR.exe`/`unrar` محلی نیاز دارد (مسیر WinRAR خودکار شناسایی می‌شود یا `GFE_UNRAR`). آرشیو رمزگذاری‌شده/ناامن/بزرگ مسدود می‌شود و اصل فایل دست‌نخورده می‌ماند. |
| جابه‌جایی پوشه آرشیو و ادامه | state مسیر مطلق قدیمی را دارد، اما resume از محل جدید فایل `.state/state.json` استفاده می‌کند. |

## مستندات

- [English: README.md](README.md)
- [Architecture](docs/architecture.md)
- [ADR 0001 — زبان و وابستگی‌ها](docs/adr/0001-language-and-dependencies.md)
- [رابط گرافیکی مدرن (فاز ۲)](docs/gui.md)
- [فرمت‌ها، schemaها و مدل وضعیت](docs/formats/schemas.md) و schemaهای ماشینی در [`schemas/`](schemas/)
- [یادداشت provider ChatGPT Share](docs/providers/chatgpt-share.md)
- [آزمون‌ها و ممیزی مستقل زنده](docs/testing.md)
- [امنیت و حریم خصوصی](docs/security-privacy.md)
- [مشکلات شناخته‌شده و محدودیت‌ها](docs/known-issues.md)
- [نقشه راه فاز ۲/۳ و قرارداد Core API](docs/phased-roadmap.md)
- [ماتریس نیازمندی‌ها](docs/requirements-matrix.md)
- [فهرست وابستگی‌ها و مجوزها](docs/dependency-inventory.md) / [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
- [Changelog](CHANGELOG.md)
- نمونه آرشیو مصنوعی و قابل انتشار: [`examples/synthetic-export/`](examples/synthetic-export/)
- نمونه‌های اجرایی API: [`examples/api_demo.py`](examples/api_demo.py)، [`examples/offline_synthetic_demo.py`](examples/offline_synthetic_demo.py)

## مجوز

GPT-Full-Exporter **رایگان** است؛ استفاده از آن هزینه‌ای ندارد و نسخه یا مجوز تجاری جداگانه‌ای لازم نیست. وابستگی‌های ثالث تابع مجوز خودشان هستند ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
