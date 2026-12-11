# workshop

تطبيق ويب صغير لإرسال مهام الذكاء الاصطناعي ومتابعة حالتها وعرض النتائج، ثم حفظ النتائج أو الملفات الناتجة في Google Drive. الاسم الظاهر للتطبيق هو **workshop** (ورشة)؛ اسم مستودع GitHub يبقى `Taskmesh` ولا يتم تغييره.

## أدوار المزوّدين

- **Cohere هو المنسّق فقط**: يصنّف المهمة ويقترح زوج (منفّذ + نموذج) عبر واجهة Cohere Chat (`COHERE_API_KEY` على الخادم). لا ينفّذ المهمة أبدًا، ولا يولّد الإجابة النهائية، ولا يطّلع على بيانات اعتماد بقية المزوّدين. المخرجات مطلوبة بصيغة JSON منظمة:
  ```json
  {"provider": "gemini | cloudflare | openrouter", "model": "معرّف نموذج مسموح", "reason": "سبب موجز"}
  ```
- **مجموعة المنفّذين** (ثلاثة فقط):
  - Google Gemini Developer API (Google AI Studio).
  - Cloudflare Workers AI.
  - OpenRouter — **بالمتغيرات المجانية الصريحة فقط** (`:free`)، وهو منفّذ الآن وليس منسّقًا.
- **Cohere لا يُختار منفّذًا أبدًا، وGemini لا يُستخدم منسّقًا أبدًا.** لا يُستخدم Claude أو Groq في أي مكان، ولا يوجد أي مزوّد تشغيل باسم Mistral (Mistral هو المساعد البرمجي لتطوير هذا المستودع فقط).
- **السماحة (Allowlist) إلزامية:** كل زوج مزوّد/نموذج — سواء ضُبط عبر البيئة أو اقترحه المنسّق — يُتحقق منه على الخادم مقابل قائمة صريحة في `app/allowlist.py`. أي معرّف نموذج يُعاد من Cohere خارج القائمة يُرفض ولا يُوثق به أبدًا.
- **حراس النماذج المجانية فقط:** معرّفات OpenRouter يجب أن تنتهي بـ `:free`. نماذج Gemini و Cloudflare تُضبط بمعرّفات مشمولة بالطاقة المجانية الحالية. عند عدم توفر نموذج مجاني يُعاد خطأ واضح أو يُجرَّب منفّذ مجاني آخر — **لا يوجد أي تحويل صامت لنموذج مدفوع أو مسار مدفوع**.
- **الأسرار من جهة الخادم فقط:** كل المفاتيح ومعرّفات الحسابات تُقرأ من متغيرات البيئة أو مدير أسرار المنصة، ولا تظهر في كود المتصفح أو ردود الطلب أو السجلات أو المستودع أو ملفات Drive. كل رسائل أخطاء المزوّدين تمرّ عبر أداة حجب الأسرار (`app/redaction.py`) قبل تخزينها أو طباعتها.
- إذا كان Cohere غير متاح أو مقيّدًا بالمعدل أو أعاد مخرجات غير صالحة، يُستخدم **مجدول بديل حتمي** على الخادم بين المنفّذين المؤهلين حاليًا (المفعّلون وغير المحجوزين)، والمنسّق لا ينفّذ المهمة ضمن هذا البديل.

## السماحة وكيفية تحديثها

تقع القائمة في `app/allowlist.py` (`PROVIDER_MODEL_ALLOWLIST`). قبل إضافة أو حذف نموذج راجع الأسعار والتوفر الحالي:

- Gemini: <https://ai.google.dev/pricing> — أبقِ النماذج ذات الطاقة المجانية فقط.
- Cloudflare Workers AI: <https://developers.cloudflare.com/workers-ai/platform/pricing/> — الطاقة المجانية اليومية تنطبق على معرّفات النماذج.
- OpenRouter: <https://openrouter.ai/models?max_price=0> — يجب أن ينتهي المعرّف بـ `:free`، ولا تُدرج أبدًا نسخة مدفوعة.

معرّف النموذج لكل منفّذ يُضبط عبر البيئة (`GEMINI_MODEL`، `CLOUDFLARE_MODEL`، `OPENROUTER_MODEL`) ويجب أن يكون ضمن القائمة، وإلا يُطبع تحذير عند التشغيل ويُرفض النموذج عند الاستخدام بخطأ واضح. يمكن تعطيل أي منفّذ عبر أعلام `ENABLE_GEMINI` / `ENABLE_CLOUDFLARE` / `ENABLE_OPENROUTER`، فيخرج من مجموعة التناوب ومن خيارات المنسّق معًا.

## المعمارية

```
frontend/   واجهة React + TypeScript بالعربية (RTL) مع نمط بكسل اختياري
app/        خادم FastAPI وطبقة المهام
  main.py       نقاط API النهائية (إنشاء، قائمة، تفاصيل، إلغاء، رفع ملفات)
  routing.py    منسّق Cohere + تحقق JSON + البديل الحتمي
  allowlist.py  سماحة نماذج الطاقة المجانية وأعلام تفعيل المزوّدين
  executors.py  منفّذا المهام (gemini، cloudflare، openrouter:free)
  tasks.py      دورة حياة المهمة: الحجز، الأقفال، التبريد، إعادة المحاولة، حفظ Drive
  redaction.py  حجب الأسرار من السجلات والأخطاء المخزنة
  worker.py     عامل الخلفية (عملية منفصلة عن خادم الويب)
  drive.py      OAuth Web ورفع الملفات إلى Drive
  models.py     جداول SQLAlchemy (المهام، حجوزات المنفّذين، التبريد، الحالة)
alembic/    ترحيلات قاعدة البيانات
tests/      اختبارات pytest (كل نداءات المزوّدين و Drive وهمية)
```

قواعد التشغيل الأساسية:

- حالة المهمة: `queued`، `running`، `retry_wait`، `completed`، `failed` (الإلغاء يجعلها `failed` مع رسالة إلغاء).
- العامل الخلفي يلتقط المهام المنتظرة وإعادات المحاولة المستحقة تلقائيًا.
- **آلية حجز المنفّذين محفوظة:** لا يُسند المنفّذ لمهمة نشطة أخرى ما دام محجوزًا، ويُفرج عن الحجز عند النجاح والفشل وانتهاء مهلة الحجز والإلغاء.
- **أخطاء الحصة/المعدل (429):** لا يُعاد المحاولة بعنف؛ يوضع المنفّذ في «تبريد» مؤقت (`QUOTA_COOLDOWN_SECONDS`، الافتراضي 300 ثانية)، تُنتظر المهمة انتهاء التبريد، ويُفضَّل منفّذ مؤهل آخر عند توفره.
- إعادة المحاولة للأخطاء المؤقتة فقط، بتراجع أُسّي وحد أقصى قابل للضبط، مع دعم `Retry-After`.
- فشل رفع Drive يعيد محاولة التخزين فقط ولا يعيد تشغيل المهمة أبدًا.
- كل منفّذ لا يُستخدم في مهمتين متزامنتين، ويُتجنب تكرار المنفّذ نفسه في مهمتين متتاليتين عند توفر بديل.
- استرجاع الحجوزات منتهية الصلاحية عند إعادة تشغيل العامل يمنع التنفيذ المزدوج.

## المتطلبات

- Python 3.10 أو أحدث، Node.js 18 أو أحدث.
- PostgreSQL في بيئة الإنتاج. محليًا يمكن استخدام SQLite (`DATABASE_URL=sqlite:///workshop.db`)، ويُرفض SQLite تمامًا عندما `WORKSHOP_ENV=production`.
- مفاتيح صالحة لدى Cohere و Google AI Studio و Cloudflare و OpenRouter (بعد التحقق من الطاقة المجانية).

## التثبيت والتشغيل محليًا

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
# املأ القيم في .env ثم صدّرها إلى البيئة، أو استخدم مدير أسرار.

# قاعدة البيانات (محليًا):
alembic upgrade head

# خادم الويب (طرفية أولى):
uvicorn app.main:app --reload --port 8000

# عامل الخلفية (طرفية ثانية، عملية منفصلة):
python -m app.worker

# واجهة الويب (طرفية ثالثة):
cd frontend && npm install && npm run dev
# ثم افتح http://localhost:5173
```

## متغيرات البيئة

كل الأسرار والإعدادات تُقرأ من متغيرات البيئة أو مدير أسرار منصة الاستضافة، ولا يُكتب أي سر في المستودع. راجع `.env.example` للقائمة الكاملة؛ أهمها:

- `DATABASE_URL`: PostgreSQL في الإنتاج (مثل `postgresql://user:pass@host:5432/workshop`). SQLite للتطوير المحلي فقط.
- `COHERE_API_KEY` و `COHERE_COORDINATOR_MODEL`: للمنسّق فقط.
- `GEMINI_API_KEY` / `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_API_TOKEN` / `OPENROUTER_API_KEY`: بيانات اعتماد المنفّذين (أسرار من جهة الخادم فقط).
- `GEMINI_MODEL` / `CLOUDFLARE_MODEL` / `OPENROUTER_MODEL`: معرّفات النماذج، ويجب أن تكون ضمن سماحة `app/allowlist.py`؛ معرّف OpenRouter يجب أن ينتهي بـ `:free`.
- `ENABLE_GEMINI` / `ENABLE_CLOUDFLARE` / `ENABLE_OPENROUTER`: تفعيل/تعطيل كل منفّذ.
- `MAX_ATTEMPTS` (افتراضي 3)، `MAX_ACTIVE_TASKS`، `LEASE_SECONDS`، `POLL_SECONDS`، `QUOTA_COOLDOWN_SECONDS` لضبط العامل.
- إعدادات Drive و OAuth أدناه.

## ترحيلات قاعدة البيانات

تدار المخططات بـ Alembic:

```bash
alembic upgrade head     # تطبيق الترحيلات
alembic downgrade base   # التراجع (للتطوير)
DATABASE_URL=postgresql://... alembic upgrade head  # على الإنتاج
```

الترحيلات: `alembic/versions/0001_initial.py` (المخطط الأولي) و `0002_cohere_openrouter.py` (`recommended_model` وجدول `provider_cooldowns`).

## Google Drive و OAuth Web

النطاق المستخدم هو الأقل صلاحية: `https://www.googleapis.com/auth/drive.file` (يرى التطبيق فقط الملفات التي أنشأها). تُحفظ نتائج النص تحت مجلد `workshop/Task Results` في Drive، ويُسجل معرّف الملف ورابطه وحالة الرفع في قاعدة البيانات. يمكن أيضًا رفع ملف محلي ناتج عن مهمة وربطه بها من صفحة تفاصيل المهمة (`POST /api/tasks/{id}/artifacts`).

إعداد تدفق OAuth Web:

1. أنشئ مشروعًا في Google Cloud وفعّل Drive API.
2. أنشئ OAuth Client من نوع **Web application** وأضف Redirect URI مطابقًا تمامًا لـ `GOOGLE_DRIVE_REDIRECT_URI` (مثل `https://app.example.com/oauth/drive/callback`).
3. اضبط `GOOGLE_DRIVE_CLIENT_ID` و `GOOGLE_DRIVE_CLIENT_SECRET` و `GOOGLE_DRIVE_REDIRECT_URI` في البيئة.
4. شغّل خادم الويب، ثم ابدأ التفويض من الواجهة بزر «ربط Google Drive» أو من `GET /oauth/drive/start`.

يُخزَّن رمز التحديث على الخادم فقط في `GOOGLE_DRIVE_TOKEN_FILE`، ويُشفَّر في السكون عند ضبط `WORKSHOP_TOKEN_ENCRYPTION_KEY` (مفتاح Fernet). **متطلب إنتاجي:** احفظ الرموز في مدير أسرار المنصة أو عمود قاعدة بيانات مشفّر بمفتاح KMS مُدار، ولا تضعها أبدًا في Git أو السجلات.

**غير مُتحقق منه في الاختبارات:** موافقة OAuth وتبادل الرمز ورفع Drive الفعلي تتطلب بيانات اعتماد Google الحقيقية الخاصة بالمستخدم، ولم تُجرَّب هنا؛ جميع اختبارات Drive وهمية بالكامل.

## اختبار كل مزوّد دون كشف بيانات الاعتماد

- **Cohere (المنسّق):** ضع `COHERE_API_KEY` في البيئة فقط، وأرسل مهمة تجريبية؛ سجل الخادم لا يطبع نص الطلب أو المفتاح. للتحقق من صرامة التحقق: عدّل مؤقتًا نموذجًا مقترحًا خارج السماحة وستري سقوط التوجيه إلى البديل الحتمي.
- **Gemini / Cloudflare / OpenRouter (المنفّذون):** اضبط مفاتيحها في البيئة على الخادم فقط وأرسل مهامًا من الواجهة؛ الحالة والمنفّذ والنتيجة تظهر في صفحة المهام. جرّب تعطيل مزوّد (`ENABLE_*=false`) أو ضبط نموذج غير مسموح لتتأكد من رفضه برسالة واضحة دون أي تحويل لنموذج مدفوع.
- **حدود الحصة:** يمكن محاكاة خطأ 429 في الاختبارات (وهمي)؛ في التشغيل الحقيقي سيرى المستخدم حالة `retry_wait` مع تأخير التبريد دون نداءات متكررة على المزوّد المقيّد.
- لا تضع أي مفتاح في `.env` المُلتقط، ولا في أوامر التشغيل الظاهرة، ولا في ملفات Drive؛ استخدم مدير أسرار في الاستضافة عند النشر.

## نقاط API

| الطريق | الوصف |
| --- | --- |
| `GET /api/health` | فحص الجاهزية |
| `POST /api/tasks` | إنشاء مهمة (التصنيف عبر المنسّق ثم الطابور) |
| `GET /api/tasks?limit=&status=` | قائمة المهام |
| `GET /api/tasks/{id}` | تفاصيل المهمة والنتيجة ومعلومات إعادة المحاولة وحالة Drive |
| `POST /api/tasks/{id}/cancel` | إلغاء مهمة منتظرة (المهمة الجارية تُفرج حجزها عند انتهاء المحاولة أو انتهاء الحجز) |
| `POST /api/tasks/{id}/artifacts` | رفع ملف ناتج محلي وربطه بالمهمة (multipart) |
| `GET /oauth/drive/start` | بدء تدفق OAuth Web |
| `GET /oauth/drive/callback` | وجهة إعادة التوجيه لتبادل الرمز |
| `GET /oauth/drive/status` | حالة ضبط Drive وتفويضه |

يُتحقق من المدخلات ويُحدّ حجم الطلب (`MAX_BODY_BYTES`، الافتراضي 10MB)، ولا تُسجَّل مفاتيح API أو رموز OAuth أو نصوص المهام الحساسة كاملة في السجلات.

## الاختبارات

```bash
python -m pytest tests -v
```

تغطي الاختبارات: التحقق من مخرجات المنسّق (Cohere) وزوج المزوّد/النموذج مقابل السماحة، فرض النماذج المجانية (`:free`)، رفض المزوّدين الممنوعين (Cohere/Claude/Groq/Mistral كمنفّذين)، البديل الحتمي واحترام أعلام التفعيل، أقفال التنفيذ المتزامن والتناوب، تبريد أخطاء الحصة، إعادة المحاولة مع التراجع الأُسّي و `Retry-After`، استرجاع حجوزات العامل المنتهية، إعادة محاولة رفع Drive دون إعادة تشغيل النموذج، حجب الأسرار، وإلغاء المهام. جميع نداءات المزوّدين و Google Drive وهمية، ولا تُجرى أي نداءات لمزوّدين مدفوعين في الاختبارات.

بناء الواجهة وفحص الأنواع:

```bash
cd frontend && npm install && npm run build
```

## نشر الإنتاج

- **قاعدة البيانات:** PostgreSQL عبر `DATABASE_URL` مع `WORKSHOP_ENV=production` (يُرفض SQLite في هذا الوضع)، وتطبيق الترحيلات قبل التشغيل.
- **عمليتان منفصلتان:** `uvicorn app.main:app` لخادم الويب و `python -m app.worker` للعامل الخلفي؛ يمكن توسعة كل منهما على حدة. العامل آمن لإعادة التشغيل بفضل حجوزات المنفّذين واسترجاع المهام المتروكة.
- **الأسرار:** كل المفاتيح ورموز OAuth عبر مدير أسرار المنصة؛ شفّر رمز Drive في السكون (`WORKSHOP_TOKEN_ENCRYPTION_KEY` أو مدير الأسرار). راجع أسعار المزوّدين دوريًا وحدّث `app/allowlist.py` وفقها.
- **الواجهة:** `npm run build` داخل `frontend/` ثم تقديم `frontend/dist/` كملفات ثابتة خلف نفس النطاق أو خلف وكيل يمرّر `/api` و `/oauth` إلى الخادم.
- **OAuth:** سجّل Redirect URI الخاص بنطاق الإنتاج في Google Cloud Console.

## بوت Discord (واجهة تحكم خاصة)

بوت اختياري للتحكم في ورشة من Discord عبر **اتصال Gateway صادر فقط** — لا يحتاج نطاقًا أو Webhook أو أي نقطة HTTP عامة. يُشغَّل كمهمة asyncio خلفية داخل نفس خدمة الويب عند ضبط `ENABLE_DISCORD_BOT=true`، فلا يتغير إعداد Codnex الحالي (Bootstrap يشغّل `worker_main.py` و `main.py` كما هو) ولا يبدأ عاملًا ثانيًا.

**الأدوار كما هي:** Cohere يوجّه فقط؛ Gemini و Cloudflare و OpenRouter (`:free` من السماحة فقط) ينفّذون. مهام Discord تدخل نفس الطابور والحجوزات وإعادة المحاولة والتبريد وحفظ Drive وقاعدة البيانات تمامًا كمهام الموقع، عبر نفس خدمة المهام.

### الأوامر (كل الردود خاصة Ephemeral، مع تعطيل المنشن)

| الأمر | الوصف |
| --- | --- |
| `/submit prompt:` | إرسال مهمة إلى الطابور؛ يرد فورًا بمعرّف المهمة وحالة «في الانتظار» |
| `/status task_id:` | الحالة والمنفّذ وعدد المحاولات والنتيجة (النتائج الطويلة تُرفق كملف نصي خاص) |
| `/recent` | أحدث 5 مهام للمتصل فقط |
| `/cancel task_id:` | إلغاء وفق نفس قواعد التطبيق (لا يمكن إلغاء منتهية أو جارية) |
| `/providers` | حالة المنسّق والمنفّذين: مفعّل/مضبوط/تبريد الحصة — دون أي بيانات اعتماد |
| `/drive task_id:` | حالة إعداد/تفويض Drive وحالة حفظ المهمة؛ لا يدّعي الاتصال قبل إتمام OAuth |
| `/help` | شرح الأوامر |

### الخصوصية والوصول

- **فشل مغلق:** قائمة `DISCORD_ALLOWED_USER_IDS` فارغة أو غائبة ⇒ لا يستطيع أي شخص استخدام البوت.
- **عزل المالك:** كل مهمة من Discord تحفظ معرّف مستخدم Discord في قاعدة البيانات (ترحيل `0003_discord_user`)، ولا يمكن لأحد قراءة أو إلغاء أو استرجاع مهام غيره؛ مهام الموقع غير مرئية من Discord.
- لا تُسجَّل نصوص المهام الكاملة أو النتائج أو الأسرار؛ ولا يوجد أي تنفيذ أوامر أو `eval` أو وصول ملفات أو عرض متغيرات البيئة عبر البوت.
- الاتصال بـ Gateway بأقل Intents ممكنة (`Intents.none()`): لا يحتاج Message Content ولا أي Privileged Intent، ولا يستخدم Message Content Intent إطلاقًا (أوامر Slash فقط).

### الإعداد خطوة بخطوة

1. **إنشاء التطبيق:** افتح <https://discord.com/developers/applications> → New Application → من تبويب **Bot** اضغط **Reset Token** وانسخ الرمز إلى `DISCORD_BOT_TOKEN` في متغيرات بيئة Codnex (لا تضعه في Git أبدًا). لا تفعّل أي Privileged Gateway Intent — غير مطلوب.
2. **نسخ معرّف التطبيق:** من تبويب General Information انسخ Application ID إلى `DISCORD_APPLICATION_ID`.
3. **دعوة البوت:** افتح الرابط التالي (بعد استبدال `APPLICATION_ID`):
   `https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot+applications.commands&permissions=0`
   الصلاحيات صفر — البوت يحتاج فقط إرسال ردود خاصة. أدخِله إلى خادمك الخاص.
4. **معرّف المستخدم الخاص بك:** في Discord فعّل Developer Mode (الإعدادات → Advanced) ثم انقر بزر الفأرة الأيمن على اسمك → Copy User ID، وضعه في `DISCORD_ALLOWED_USER_IDS` (مثال: `123456789012345678`).
5. **اختبار سريع:** ضع `DISCORD_GUILD_ID` (معرّف خادمك بنفس الطريقة) لتتم مزامنة الأوامر فورًا على خادمك فقط، وأعد تشغيل الخدمة، ثم جرّب `/help` ثم `/submit prompt:اختبار` ثم `/status task_id:<المعرف>`. بدل ذلك تتم المزامنة العامة وقد تتأخر حتى ساعة.
6. **إيقاف البوت:** احذف المتغيرات أو اضبط `ENABLE_DISCORD_BOT=false` وأعد التشغيل.

### متغيرات البيئة (تُضاف على Codnex لخدمة الويب)

| المتغير | الوصف |
| --- | --- |
| `ENABLE_DISCORD_BOT` | `true` لتشغيل البوت مع خدمة الويب (افتراضي `false`) |
| `DISCORD_BOT_TOKEN` | رمز البوت من Discord Developer Portal (سر من جهة الخادم فقط) |
| `DISCORD_APPLICATION_ID` | معرّف التطبيق |
| `DISCORD_GUILD_ID` | اختياري: مزامنة الأوامر لخادم واحد للاختبار السريع |
| `DISCORD_ALLOWED_USER_IDS` | قائمة معرّفات المستخدمين المسموح لهم، بفواصل؛ فارغة = بوت معطّل للجميع |

ملاحظات تشغيلية: انقطاعات Gateway يعيد discord.py الاتصال بها تلقائيًا؛ رمز غير صالح يُسجَّل ويتوقف البوت دون إسقاط العامل أو خدمة الويب؛ أخطاء الأوامر تُرد برسالة خاصة عامة دون تفاصيل حساسة. لا يُبنى واجهة React أثناء الإقلاع، والبوت لا يستهلك موارد تذكر (Intents فارغة، بلا صوت).

### Google Drive و Discord

حفظ نتائج المهام في Drive يعمل عبر تدفق OAuth Web الحالي نفسه. **بوت Discord لا يدير تفويض Drive**؛ تظل خطوة «ربط Google Drive» من واجهة الويب مطلوبة، وتدفق OAuth Web قد يتطلب نطاق الموقع/إعادة توجيه HTTPS التي ستهيئها لاحقًا. حتى ذلك الحين يعرض `/drive` الحالة الحقيقية فقط (مضبوط/مفوَّض/غير مضبوط) ولا يدّعي اتصالًا غير موجود.

## النشر على Codnex (استضافة Python)

هذا القسم يصف خطوات التشغيل على Codnex بناءً على إعدادات التشغيل الحالية (حقل «APP PY FILE»). ما لم يُذكر صراحة كـ«مُتحقق» لم يُختبر فعليًا على المنصة ويحتاج تأكيدًا من لوحة Codnex.

### 1) خدمة الويب (مطلوبة)

- **APP PY FILE:** `main.py` (أو `workshop_codnex_bootstrap_tunnel.py` — انظر قسم Bootstrap أدناه)
- يشغّل التطبيق كتطبيق ASGI عبر Uvicorn، مرتبطًا على `0.0.0.0:<PORT>`. المنفذ الافتراضي **13279** ليطابق Cloudflare Service URL (أدناه)؛ `PORT` يترجح على `CLOUDFLARE_ORIGIN_PORT` الذي يترجح على الافتراضي. **مُتحقق محليًا.**
- ضع `RUN_MIGRATIONS_ON_START=1` لتطبيق ترحيلات Alembic تلقائيًا عند الإقلاع (مفيد إذا كانت المنصة بلا طرفية). **مُتحقق محليًا.**
- إذا وُجد مجلد `frontend/dist` (أو ضُبط `FRONTEND_DIST`) تقدَّم الواجهة المبنية من نفس الخدمة على `/` مع بقاء `/api` و `/oauth` لها الأولوية. **مُتحقق محليًا.**

### 2) بناء الواجهة قبل النشر (خطوة منفصلة إلزامية)

حقل «APP PY FILE» يشغّل Python فقط ولا يستطيع تشغيل Vite. يجب بناء الواجهة مسبقًا:

```bash
cd frontend
npm ci
npm run build      # ينتج frontend/dist
```

ثم ارفع المستودع بحيث يكون `frontend/dist` موجودًا على الخادم عند الإقلاع. **في هذا الفرع `frontend/dist` مُرفع إلى Git عمدًا** (استُثني من `.gitignore`) لأن خادم Codnex بلا Node.js/npm، فيكفي `git push` واحد ولا حاجة لأي أمر npm على الخادم — لا يعمل Bootstrap أبدًا npm/Node/Vite. إذا لم يوجد `dist` تعمل نقاط API وحدها مع تحذير واضح دون انهيار النشر. لا ترفع أبدًا `node_modules` أو `.env` أو ملفات رموز.

### 3) العامل الخلفي (مطلوب لمهمة تنفيذية مستمرة)

التطبيق يحتاج عمليتين مستمرتين: الويب والعامل (`worker_main.py`). لا يمكن تشغيلهما في عملية واحدة لأن العامل حلقة انتظار دائمة.

- **إذا كانت خطتك تدعم أمر مشرف/عملية ثانية:** شغّل `python worker_main.py` (أو `python -m app.worker`) كعملية مستمرة ثانية.
- **إن لم تدعمها:** أنشئ **تطبيق Codnex ثانيًا** على نفس المستودع بحقل «APP PY FILE» = `worker_main.py`، مع نفس متغيرات البيئة (`DATABASE_URL` مشترك وغيره). **لم يُتحقق من دعم المنصة لأي من الخيارين** — أكد من لوحة Codnex أيهما متاح في خطتك. بدون عامل خلفي تبقى المهام في الطابور ولا تُنفَّذ (يمكن أن يكون مقبولًا مؤقتًا للاستخدام الشخصي إذا كنت تعطل المنفّذين).

### 4) Bootstrap الموحد ونفق Cloudflare (الطريقة الموصى بها)

الملف `workshop_codnex_bootstrap_tunnel.py` (في جذر المستودع، يُوضع على الخادم **خارج** مجلد المصدر المستبدل) يشغّل كل شيء بأمر واحد:

```bash
python3 workshop_codnex_bootstrap_tunnel.py
```

يقوم بـ:

1. تنزيل فرع `workshop/full-replacement` إلى `workshop-source/` (مع استبدال النسخة السابقة).
2. الحفاظ على الملفات الدائمة في `workshop-data/`: `.env`، `workshop.db`، `google-drive-token.json`، `bin/cloudflared`، `frontend-dist` — ولا يُستبدل `.env` الحقيقي أبدًا بـ `.env.example`، ويُعاد نسخه إلى `workshop-source/.env` بعد التنزيل. قيم Codnex المُصدَّرة كمتغيرات بيئة تترجح على قيم `.env`، ولا تُطبع قيم الأسرار أبدًا.
3. تثبيت تبعيات Python فقط (`pip install -r requirements.txt`) — لا npm ولا Node.js إطلاقًا.
4. تشغيل ثلاث عمليات: الويب (`Starting web app on 0.0.0.0:13279`)، ثم العامل الخلفي، ثم نفق Cloudflare **فقط** إذا ضُبط `CLOUDFLARE_TUNNEL_TOKEN`؛ يُنزَّل `cloudflared` إلى `workshop-data/bin/cloudflared` إن لم يكن مثبتًا. يُعاد تشغيل العامل والنفق تلقائيًا (بحدود)، وينهار التشغيل فقط إذا خرجت عملية الويب. تحذيرات QUIC/HTTP2 التشخيصية ليست فشلًا؛ يُكتشف فقط التهيئة الفعلية لعملية `cloudflared`.
5. لا يطبع أمر النفق أو أي سطر يحتوي `CLOUDFLARE_TUNNEL_TOKEN` — كل مخرجات العمليات الثلاث تُمرَّر عبر فلترة تحجب الأسرار.

**إعداد Cloudflare Tunnel (لوحة Cloudflare):**

| الإعداد | القيمة |
| --- | --- |
| Hostname | `cosmo-coins.site` |
| Service URL | `http://localhost:13279` (باستخدام `localhost` حرفيًا، لا `127.0.0.1` ولا منفذ آخر) |

متغيرات النفق على Codnex: `CLOUDFLARE_TUNNEL_TOKEN` (سر)، واختياريًا `CLOUDFLARE_TUNNEL_PROTOCOL=auto` (افتراضي). **غير مُتحقق:** تشغيل Bootstrap على Codnex نفسها واتصال النفق الفعلي يحتاجان اختبارًا على المنصة.

### 5) قاعدة البيانات والثبات

- **المعتمد في التطبيق:** أي `DATABASE_URL` يدعمه SQLAlchemy؛ PostgreSQL عبر `psycopg2-binary` هو الخيار الموصى به، وSQLite (`sqlite:///workshop.db`) يعمل محليًا وللاستخدام الشخصي.
- **الثبات على Codnex:** إذا كان نظام ملفات الخدمة **مؤقتًا** (يُعاد ضبطه عند كل نشر/إعادة تشغيل) فستفقد قاعدة SQLite ورمز Google Drive معًا؛ في هذه الحالة استخدم PostgreSQL إذا توفر في خطتك، أو تأكد من قرص دائم. **لم يُتحقق من سلوك القرص في Codnex.**
- **الترحيلات:** `alembic upgrade head`، أو آليًا عند الإقلاع مع `RUN_MIGRATIONS_ON_START=1`.
- `WORKSHOP_ENV=production` مع SQLite يُوقف الإقلاع بخطأ واضح عمدًا؛ للاستخدام الشخصي على Codnex اترك `WORKSHOP_ENV=development` إذا كنت تقبل ملف SQLite على قرص المنصة.

### 6) متغيرات البيئة المطلوبة على Codnex

اضبطها في لوحة المنصة (وليس في Git). القائمة الكاملة في `.env.example`؛ الإلزامي للعمل:

| المتغير | الغرض |
| --- | --- |
| `PORT` | منفذ الويب؛ الافتراضي 13279 ليطابق Cloudflare Service URL |
| `CLOUDFLARE_TUNNEL_TOKEN` | سر نفق Cloudflare (يُقرأ من بيئة Codnex فقط، لا يُطبع أبدًا) |
| `CLOUDFLARE_TUNNEL_PROTOCOL` | بروتوكول النفق، الافتراضي `auto` |
| `DATABASE_URL` | قاعدة البيانات المشتركة بين الويب والعامل |
| `COHERE_API_KEY`, `COHERE_COORDINATOR_MODEL` | المنسّق (اختياري — بدونه يُستخدم البديل الحتمي) |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | منفّذ Gemini |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_MODEL` | منفّذ Cloudflare |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | منفّذ OpenRouter (يجب أن ينتهي النموذج بـ `:free`) |
| `ENABLE_GEMINI` / `ENABLE_CLOUDFLARE` / `ENABLE_OPENROUTER` | تفعيل/تعطيل المنفّذين |
| `GOOGLE_DRIVE_*` | OAuth و Drive (أدناه) |
| `ENABLE_DISCORD_BOT`, `DISCORD_*` | بوت Discord الاختياري (قسم بوت Discord أعلاه) |
| `RUN_MIGRATIONS_ON_START` | `1` لتطبيق الترحيلات عند الإقلاع |

### 7) Google Drive OAuth على Codnex

1. في Google Cloud Console أضف Redirect URI: `https://cosmo-coins.site/oauth/drive/callback` (مطابق تمامًا لقيمة `GOOGLE_DRIVE_REDIRECT_URI` على Codnex).
2. اضبط `GOOGLE_DRIVE_CLIENT_ID` و `GOOGLE_DRIVE_CLIENT_SECRET` و `GOOGLE_DRIVE_REDIRECT_URI` في متغيرات بيئة **خدمة الويب**.
3. افتح `https://<نطاق-تطبيقك>/oauth/drive/start` مرة واحدة للموافقة؛ يُخزَّن رمز التحديث على الخادم في `GOOGLE_DRIVE_TOKEN_FILE`.
4. **تنبيه الثبات:** إذا كان نظام الملفات مؤقتًا فسيفقد الرمز عند إعادة النشر وسيعاد التفويض؛ للحفظ الدائم استخدم قرصًا دائمًا أو مدير أسرار مع تشفير (`WORKSHOP_TOKEN_ENCRYPTION_KEY`).
5. **غير مُتحقق:** تدفق OAuth ورفع Drive الفعلي لم يُختبرا ببيانات اعتماد حقيقية على Codnex أو خارجه.
