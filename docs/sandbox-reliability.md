# موثوقية الـ sandbox — متغيرات البيئة والتشغيل

توثيق المتغيرات المطلوبة لكل خدمة. **الأسماء فقط** — لا تضع أي قيم سرية في المستودع.

## Railway networking (Phase 1)

عندما تكون `sandbox-bridge` و`ai-sandbox` في نفس مشروع Railway، استخدم الشبكة الخاصة:

```
SANDBOX_URL=http://${{ai-sandbox.RAILWAY_PRIVATE_DOMAIN}}:${{ai-sandbox.PORT}}
```

- يُدعم `http://` و`https://`، وتُحذف الشرطة المائلة الأخيرة تلقائياً.
- عند بدء التشغيل يطبع الجسر تشخيصاً يحتوي: المضيف (بدون توكن)، هل الرابط شبكة خاصة، نتيجة الاتصال، زمن الاستجابة، وملخص `/health`.
- لا يُعرض `SANDBOX_TOKEN` أو `WORKER_TOKEN` للمتصفح أبداً؛ كل التوكنات من جهة الخادم فقط.

## sandbox-bridge

| المتغير | الافتراضي | الوصف |
|---|---|---|
| `WORKER_URL` | — | عنوان Taskmesh worker API |
| `WORKER_TOKEN` | — | توكن المصادقة مع worker (سري) |
| `SANDBOX_URL` | — | عنوان ai-sandbox (يفضَّل الرابط الخاص) |
| `SANDBOX_TOKEN` | — | توكن المصادقة مع ai-sandbox (سري) |
| `SANDBOX_POLL_INTERVAL` | `3` | فاصل سحب المهام من worker |
| `SANDBOX_PROGRESS_POLL` | `2` | فاصل أساسي لمراقبة التنفيذ (ثوانٍ) |
| `SANDBOX_POLL_GRACE_SECONDS` | `45` | مهلة السماح قبل إلغاء تنفيذ عند فشل المراقبة |
| `SANDBOX_RUN_TIMEOUT` | `300` | مهلة التنفيذ الكاملة (ثوانٍ) |
| `SANDBOX_DEADLINE_SLACK` | `30` | هامش إضافي قبل الإلغاء (ثوانٍ)؛ `0` = إلغاء فوري عند انتهاء المهلة |
| `SANDBOX_MAX_OUTPUT` | `100000` | حد حجم المخرجات |
| `SANDBOX_MAX_FILES` | `10` | أقصى عدد ملفات مرفوعة لكل مهمة |
| `SANDBOX_MAX_FILE_BYTES` | `5242880` | أقصى حجم للملف الواحد (بايت) |
| `SANDBOX_HEALTH_CHECK_SECONDS` | `45` | تخزين نتيجة `/health` مؤقتاً (ثوانٍ) |
| `SANDBOX_HEARTBEAT_SECONDS` | `30` | فاصل نبضة الجسر (ثوانٍ) |
| `HTTP_METRICS` | `1` | `0` لتعطيل سجلات مقاييس HTTP |
| `SANDBOX_PUSH_MODE` | `pr` | `pr` = Pull Request، `direct` = دفع مباشر (خيار توافقي فقط) |

## ai-sandbox

| المتغير | الافتراضي | الوصف |
|---|---|---|
| `DATA_DIR` | `/data` | مجلد البيانات الدائم (الكاش) |
| `API_TOKEN` | — | توكن `/health` عند الحماية (سري) |
| `MAX_CONCURRENT` | `1` | التنفيذات المتزامنة (موصى به 1 على 2 vCPU / 1GB — مهام Blender/Godot ثقيلة) |
| `MAX_SESSION_MB` | `350` | حد حجم مجلد الجلسة |
| `SESSION_TTL_MIN` | `60` | عمر الجلسة قبل تنظيفها |
| `SESSION_DISK_CHECK_SECONDS` | `10` | فاصل فحص حجم القرص |
| `SANDBOX_MODE` | `direct` | `direct` أو bubblewrap عند توفره |
| `CPU_SECONDS` | `300` | حصة CPU للتنفيذ |
| `MAX_FILE_KB` | `1000000` | أقصى حجم ملف مرفوع للجلسة |
| `SANDBOX_IDEMPOTENCY_TTL_SECONDS` | `3600` | مدة الاحتفاظ بسجل `request_id` → exec |

### نقاط API الجديدة

- `POST /sessions/:id/exec` يقبل `request_id` (مثلاً `job-id-attempt`). التكرار بنفس `request_id` يعيد نفس `exec_id` مع `reused: true` دون تشغيل عملية ثانية.
- `DELETE /sessions/:id/exec/:exec_id` يلغي التنفيذ: يقتل مجموعة العمليات كاملة، يفرغ خانة التزامن، ويعيد `cancelled: true` و`duration_ms`. عملية متكررة على تنفيذ منتهٍ تعيد النتيجة النهائية.
- `GET /diag` (محمي بالتوكن) تشخيص أعمق دون أسرار.

## workshop-web / workshop-worker (Taskmesh)

| المتغير | الافتراضي | الوصف |
|---|---|---|
| `WORKER_TOKEN` | — | حماية نقاط worker ونبضة الجسر (سري) |
| `SANDBOX_HEARTBEAT_STALE_SECONDS` | `120` | بعده تُعتبر نبضة الجسر قديمة |
| `SANDBOX_MAX_FILES` | `10` | حد عدد ملفات الرفع المجمع |
| `SANDBOX_MAX_FILE_BYTES` | `5242880` | حد حجم الملف الواحد في الرفع المجمع |

### نقاط جديدة في Taskmesh

- `POST /api/worker/sandbox/heartbeat` (محمي بـ `WORKER_TOKEN`) — يخزن آخر حالة للجسر في صف `AppState` واحد (لا صف لكل نبضة).
- `GET /api/sandbox/health` (عام للقراءة فقط) — يعيد إحدى الحالات: `healthy` / `bridge_disconnected` / `sandbox_unavailable` / `sandbox_overloaded`.
- `POST /api/worker/sandbox/files/batch` (محمي) — رفع ملفات متعددة بطلب واحد multipart، مع فحص الحجم/الامتداد لكل ملف وأسباب التخطي، ولا يفشل المهمة أبداً.

## إلغاء التنفيذ من جهة Taskmesh

يستدعي الجسر نقطة الإلغاء عندما: يلغي المستخدم المهمة، انتهت المهلة، فشلت المراقبة بعد فترة السماح، أعاد تقرير التقدم 404، أو استقبل الجسر إشارة إيقاف (SIGTERM/SIGINT). عند الإيقاف يُبلَّغ عن المهمة بخطأ فتنتهي مدة الحجز (lease) وتُعاد المحاولة دون تكرار التنفيذ بفضل `request_id`.

## التحقق

- `python3 -m pytest tests -q` → 255 نجاح.
- `cd frontend && npx tsc --noEmit && npm run build` → نظيف.
- ai-sandbox: `npm test` → 6 نجاح.
- **لم يُتحقق من النشر على Railway فعلياً.**
