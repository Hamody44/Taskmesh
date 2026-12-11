# workshop

تطبيق ويب صغير لإرسال مهام الذكاء الاصطناعي ومتابعة حالتها وعرض النتائج، ثم حفظ النتائج أو الملفات الناتجة في Google Drive. الاسم الظاهر للتطبيق هو **workshop** (ورشة)؛ اسم مستودع GitHub يبقى `Taskmesh` ولا يتم تغييره.

## الأدوار المهمة للمزوّدين

- **OpenRouter هو المنسّق فقط**: يصنّف المهمة ويختار المنفّذ، ولا يجوز أبدًا أن يجيب على المهمة أو ينفذها أو يولّد نتيجتها. نموذج التوجيه يُضبط عبر `OPENROUTER_ROUTER_MODEL` ويجب أن ينتهي معرّفه بـ `:free`؛ يُرفض أي ضبط قد يختار نموذجًا مدفوعًا.
- **Gemini (Google AI Studio) و Cloudflare Workers AI هما منفّذا المهام فقط**.
- لا يُستخدم OpenRouter كمنفّذ في هذه النسخة، ولا Claude، ولا Groq، ولا Mistral كخدمة تشغيل (Mistral هو المساعد البرمجي لتطوير هذا المستودع فقط).
- كل ردّ من المنسّق يُتحقق منه على الخادم: يُقبل فقط المعرّفان `gemini` أو `cloudflare`، ولا يُوثق بأي اسم أو أمر يولّده النموذج.
- إذا كان المنسّق غير متاح أو أعاد مخرجات غير صالحة، يُستخدم **بديل حتمي** بين Gemini و Cloudflare مشتق من معرّف المهمة، والمنسّق لا ينفذ المهمة ضمن هذا البديل.
- أقفال انشغال المزوّدين والتناوب بين الاستخدامات المتتالية تُطبق على مجموعة المنفّذين فقط، ولا يُعد نداء المنسّق حجزًا لأي منفّذ.

## المعمارية

```
frontend/   واجهة React + TypeScript بالعربية (RTL) مع نمط بكسل اختياري
app/        خادم FastAPI وطبقة المهام
  main.py       نقاط API النهائية
  routing.py    منسّق OpenRouter + البديل الحتمي
  executors.py  منفّذا المهام (gemini، cloudflare)
  tasks.py      دورة حياة المهمة: الحجز، الأقفال، إعادة المحاولة، حفظ Drive
  worker.py     عامل الخلفية (عملية منفصلة عن خادم الويب)
  drive.py      OAuth Web ورفع الملفات إلى Drive
  models.py     جداول SQLAlchemy (المهام، حجوزات المنفّذين، الحالة)
alembic/    ترحيلات قاعدة البيانات
tests/      اختبارات pytest (كل نداءات المزوّدين و Drive وهمية)
```

قواعد التشغيل الأساسية:

- حالة المهمة: `queued`، `running`، `retry_wait`، `completed`، `failed`.
- العامل الخلفي يلتقط المهام المنتظرة وإعادات المحاولة المستحقة تلقائيًا.
- إعادة المحاولة للأخطاء المؤقتة فقط، بتراجع أُسّي وحد أقصى لعدد المحاولات قابل للضبط، مع دعم `Retry-After` عند توفّره.
- فشل رفع Drive يعيد محاولة التخزين فقط ولا يعيد تشغيل المهمة أبدًا.
- كل منفّذ لا يُستخدم في مهمتين متزامنتين (قفل حجز يُفرج عنه عند الانتهاء أو الفشل)، ويُتجنب تكرار المنفّذ نفسه في مهمتين متتاليتين عند توفر منفّذ آخر.
- استرجاع الحجوزات منتهية الصلاحية عند إعادة تشغيل العامل يمنع التنفيذ المزدوج: المهمة المتروكة تعود إلى `retry_wait` أو تفشل عند بلوغ الحد الأقصى.

## المتطلبات

- Python 3.10 أو أحدث، Node.js 18 أو أحدث.
- PostgreSQL في بيئة الإنتاج. محليًا يمكن استخدام SQLite (`DATABASE_URL=sqlite:///workshop.db`)، ويُرفض SQLite تمامًا عندما `WORKSHOP_ENV=production`.
- مفاتيح صالحة لدى OpenRouter و Google AI Studio و Cloudflare.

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
- `OPENROUTER_API_KEY` و `OPENROUTER_ROUTER_MODEL`: للمنسّق فقط، ويجب أن ينتهي النموذج بـ `:free`.
- `GEMINI_API_KEY` و `GEMINI_MODEL`: المنفّذ الأول.
- `CLOUDFLARE_ACCOUNT_ID` و `CLOUDFLARE_API_TOKEN` و `CLOUDFLARE_MODEL`: المنفّذ الثاني.
- `MAX_ATTEMPTS` (افتراضي 3)، `MAX_ACTIVE_TASKS`، `LEASE_SECONDS`، `POLL_SECONDS` لضبط العامل.
- إعدادات Drive و OAuth أدناه.

## ترحيلات قاعدة البيانات

تدار المخططات بـ Alembic:

```bash
alembic upgrade head     # تطبيق الترحيلات
alembic downgrade base   # التراجع (للتطوير)
DATABASE_URL=postgresql://... alembic upgrade head  # على الإنتاج
```

ملف الترحيل الأول: `alembic/versions/0001_initial.py`.

## Google Drive و OAuth Web

النطاق المستخدم هو الأقل صلاحية: `https://www.googleapis.com/auth/drive.file` (يرى التطبيق فقط الملفات التي أنشأها). تُحفظ نتائج النص تحت مجلد `workshop/Task Results` في Drive، ويُسجل معرّف الملف ورابطه وحالة الرفع في قاعدة البيانات. يمكن أيضًا رفع ملف محلي ناتج عن مهمة وربطه بها من صفحة تفاصيل المهمة (نقطة النهاية `POST /api/tasks/{id}/artifacts`).

إعداد تدفق OAuth Web (يحل محل تدفق Desktop في النموذج الأولي):

1. أنشئ مشروعًا في Google Cloud وفعّل Drive API.
2. أنشئ OAuth Client من نوع **Web application** وأضف Redirect URI مطابقًا تمامًا لـ `GOOGLE_DRIVE_REDIRECT_URI` (مثل `https://app.example.com/oauth/drive/callback`).
3. اضبط `GOOGLE_DRIVE_CLIENT_ID` و `GOOGLE_DRIVE_CLIENT_SECRET` و `GOOGLE_DRIVE_REDIRECT_URI` في البيئة.
4. شغّل خادم الويب، ثم ابدأ التفويض من الواجهة بزر «ربط Google Drive» أو من `GET /oauth/drive/start`.

يُخزَّن رمز التحديث على الخادم فقط في `GOOGLE_DRIVE_TOKEN_FILE`، ويُشفَّر في السكون عند ضبط `WORKSHOP_TOKEN_ENCRYPTION_KEY` (مفتاح Fernet). **متطلب إنتاجي:** احفظ الرموز في مدير أسرار المنصة أو عمود قاعدة بيانات مشفّر بمفتاح KMS مُدار، ولا تضعها أبدًا في Git أو السجلات.

**غير مُتحقق منه في الاختبارات:** موافقة OAuth وتبادل الرمز ورفع Drive الفعلي تتطلب بيانات اعتماد Google الحقيقية الخاصة بالمستخدم، ولم تُجرَّب هنا؛ جميع اختبارات Drive وهمية بالكامل.

## نقاط API

| الطريق | الوصف |
| --- | --- |
| `GET /api/health` | فحص الجاهزية |
| `POST /api/tasks` | إنشاء مهمة (التصنيف عبر المنسّق ثم الطابور) |
| `GET /api/tasks?limit=&status=` | قائمة المهام |
| `GET /api/tasks/{id}` | تفاصيل المهمة والنتيجة ومعلومات إعادة المحاولة وحالة Drive |
| `POST /api/tasks/{id}/artifacts` | رفع ملف ناتج محلي وربطه بالمهمة (multipart) |
| `GET /oauth/drive/start` | بدء تدفق OAuth Web |
| `GET /oauth/drive/callback` | وجهة إعادة التوجيه لتبادل الرمز |
| `GET /oauth/drive/status` | حالة ضبط Drive وتفويضه |

يُتحقق من المدخلات ويُحدّ حجم الطلب (`MAX_BODY_BYTES`، الافتراضي 10MB)، ولا تُسجَّل مفاتيح API أو رموز OAuth أو نصوص المهام الحساسة كاملة في السجلات.

## الاختبارات

```bash
python -m pytest tests -v
```

تغطي الاختبارات: التحقق من مخرجات المنسّق، البديل الحتمي، تناوب المنفّذين، أقفال التنفيذ المتزامن، إعادة المحاولة مع التراجع الأُسّي و `Retry-After`، استرجاع حجوزات العامل المنتهية، وإعادة محاولة رفع Drive دون إعادة تشغيل النموذج. جميع نداءات المزوّدين و Google Drive وهمية، ولا تُجرى أي نداءات لمزوّدين مدفوعين في الاختبارات.

بناء الواجهة وفحص الأنواع:

```bash
cd frontend && npm install && npm run build
```

## نشر الإنتاج

- **قاعدة البيانات:** PostgreSQL عبر `DATABASE_URL` مع `WORKSHOP_ENV=production` (يُرفض SQLite في هذا الوضع)، وطبيق الترحيلات قبل التشغيل.
- **عمليتان منفصلتان:** `uvicorn app.main:app` لخادم الويب و `python -m app.worker` للعامل الخلفي؛ يمكن توسعة كل منهما على حدة. العامل آمن لإعادة التشغيل بفضل حجوزات المنفّذين واسترجاع المهام المتروكة.
- **الأسرار:** كل المفاتيح ورموز OAuth عبر مدير أسرار المنصة؛ شفّر رمز Drive في السكون (`WORKSHOP_TOKEN_ENCRYPTION_KEY` أو مدير الأسرار).
- **الواجهة:** `npm run build` داخل `frontend/` ثم تقديم `frontend/dist/` كملفات ثابتة خلف نفس النطاق أو خلف وكيل يمرّر `/api` و `/oauth` إلى الخادم.
- **OAuth:** سجّل Redirect URI الخاص بنطاق الإنتاج في Google Cloud Console.
