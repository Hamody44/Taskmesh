# workshop

نسخة أولية لمنسّق مهام يعتمد على مزوّدي ذكاء اصطناعي. الاسم الظاهر للمشروع هو **workshop**؛ اسم مستودع GitHub يبقى `Taskmesh` في هذا الفرع.

## ما تتضمنه النسخة

- Gemini يختار مزوّد التنفيذ ولا ينفّذ المهمة بنفسه.
- Cloudflare Workers AI وOpenRouter هما مزوّدا التنفيذ.
- عامل خلفي يلتقط المهام المنتظرة ويعيد المحاولة للأخطاء المؤقتة بحد أقصى قابل للضبط.
- حجز ذري يمنع استخدام المزوّد نفسه في مهمتين متزامنتين، ويحاول التناوب بين المزوّدين.
- SQLite لحفظ حالة المهام والحجوزات في هذا النموذج الأولي.
- حفظ تلقائي لنتائج النص في Google Drive، مع إعادة محاولة رفع التخزين مستقلة عن تشغيل النموذج.
- دالة لرفع ملف محلي ناتج عن المهمة وربطه بسجلها.

**مهم:** هذه النسخة تتكون من أوامر Python CLI وعامل خلفي، وليست واجهة ويب منشورة بعد. لا تضع مفاتيح API أو ملفات OAuth أو قاعدة البيانات في Git.

## المتطلبات

- Python 3.10 أو أحدث.
- مفاتيح API صالحة لدى Google AI Studio، وCloudflare، وOpenRouter.
- إعداد Google Drive API وOAuth Desktop للاختبار المحلي فقط.

## التثبيت والإعداد

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

املأ المتغيرات في `.env` ثم حمّلها في بيئة الصدفة قبل التشغيل، أو عيّنها عبر مدير الأسرار في منصة الاستضافة. لا يقرأ Python ملف `.env` تلقائيًا في هذه النسخة.

المتغيرات المطلوبة:

- `GOOGLE_API_KEY` و`GEMINI_ROUTER_MODEL` للتوجيه عبر Gemini.
- `CLOUDFLARE_ACCOUNT_ID` و`CLOUDFLARE_API_TOKEN` و`CLOUDFLARE_MODEL` لتنفيذ Cloudflare.
- `OPENROUTER_API_KEY` و`OPENROUTER_MODEL` لتنفيذ OpenRouter. يجب أن ينتهي معرّف النموذج بـ`:free`.
- `MAX_ATTEMPTS` عدد المحاولات القصوى، والافتراضي 3.
- `COORDINATOR_DB` مسار SQLite، والافتراضي `coordinator.sqlite3` في مجلد التشغيل.

يمكن أن يحتوي النموذج على معرّف مزوّد حقيقي يتوفر في حسابك. لا تُدرج مفتاحًا أو رمزًا حقيقيًا في هذا الملف أو في المستودع.

## إعداد Google Drive للاختبار المحلي

1. أنشئ مشروع Google Cloud وفعّل Drive API.
2. أعد شاشة OAuth وأضف حساب Google الخاص بك كمستخدم اختبار إذا كانت الشاشة في وضع Testing.
3. أنشئ OAuth Client من نوع Desktop App ونزّل ملف JSON.
4. ضعه محليًا في `secrets/drive-oauth-client.json`، ثم نفّذ:

```bash
python google_drive_storage.py authorize
```

سيُحفظ رمز الوصول في `secrets/google-drive-token.json`. هذان الملفان مستثنيان من Git ويجب عدم مشاركتهما. في وضع OAuth External/Testing قد تنتهي صلاحية refresh token بعد 7 أيام؛ قد تحتاج إلى إعادة التفويض.

النتائج النصية تُرفع افتراضيًا تحت `workshop/Task Results` في Drive. يمكن تخصيص ذلك عبر `GOOGLE_DRIVE_ROOT_FOLDER` و`GOOGLE_DRIVE_RESULTS_FOLDER`، أو تحديد مجلد النتائج مباشرة عبر `GOOGLE_DRIVE_OUTPUT_FOLDER_ID`.

**قبل نشر تطبيق ويب:** تدفق OAuth الحالي Desktop محلي. يجب استبداله بتدفق OAuth Web، وضبط redirect URI، وتخزين refresh token مشفرًا في الخادم. كما أن SQLite المحلية ليست اختيارًا إنتاجيًا إذا كانت منصة الاستضافة لا تحفظ القرص بشكل دائم؛ انقل التخزين إلى قاعدة بيانات دائمة.

## التشغيل

شغّل العامل في عملية/طرفية مستمرة:

```bash
python coordinator.py worker
```

أرسل مهمة من عملية أخرى تشترك في مجلد التشغيل وقاعدة البيانات نفسها:

```bash
python coordinator.py submit "اكتب المهمة هنا"
```

يعرض الأمر معرّف المهمة وحالتها الأولية. العامل يطبع حالات التنفيذ، ويمكن فحص التفاصيل مباشرة من قاعدة SQLite.

## رفع ملف ناتج محلي

بعد أن ينتج برنامج أو أداة ملفًا محليًا، ارفعه واربطه بالمهمة:

```python
from coordinator import upload_task_artifact

info = upload_task_artifact(task_id, "/path/to/output.pdf")
print(info["webViewLink"])
```

موصلات Cloudflare وOpenRouter في هذه النسخة تُرجع نصًا ولا تنشئ ملفات محلية من تلقاء نفسها.

## اختبار سريع

```bash
python -m py_compile coordinator.py google_drive_storage.py
```

ينبغي اختبار مفاتيح الخدمات وOAuth برموز تخص حسابك قبل الاعتماد عليه. لا تُسجّل مفاتيح حقيقية في السجلات أو المستودع.
