import type { DriveStatus } from '../api';

interface Props {
  status: DriveStatus | null;
  onRefresh: () => void;
}

export default function DrivePanel({ status, onRefresh }: Props) {
  if (!status) {
    return (
      <div>
        <p className="muted-text">تعذّر جلب حالة Drive. تأكد من عمل الخادم.</p>
        <button className="ghost-btn" onClick={onRefresh}>إعادة المحاولة</button>
      </div>
    );
  }

  return (
    <div>
      <div className="drive-status-row">
        <span className={`state-dot ${status.authorized ? 'ready' : status.configured ? 'cooldown' : 'unconfigured'}`} />
        <span>
          {status.authorized
            ? 'Google Drive متصل ومصرَّح به ✔'
            : status.configured
              ? 'Drive مُهيّأ على الخادم لكن لم يكتمل تفويض OAuth بعد'
              : 'Drive غير مُهيّأ على الخادم (ناقصة مفاتيح الإعداد)'}
        </span>
      </div>

      {status.configured && !status.authorized && (
        <p>
          <a className="link-chip" href="/oauth/drive/start">ربط Google Drive</a>
        </p>
      )}

      <p className="drive-note">
        عند اكتمال كل مهمة نصية تُحفظ النتيجة تلقائيًا في مجلد «Task Results» داخل Drive، ويمكنك رفع
        ملفات إضافية من صفحة تفاصيل المهمة.
        <br />
        ملاحظة: يتطلب تفويض OAuth على خادم الإنتاج ضبط عنوان الإعادة
        <span dir="ltr"> https://cosmo-coins.site/oauth/drive/callback </span>
        في Google Cloud Console ليطابق النطاق الفعلي للموقع.
      </p>
    </div>
  );
}
