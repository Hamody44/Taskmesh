import { useEffect, useState } from 'react';
import { addMemory, deleteMemory, fetchMemory, patchMemory } from '../api';
import type { MemoryItem } from '../types';

const CATEGORIES = ['project', 'environment', 'style', 'workflow', 'sandbox', 'github', 'testing', 'user_preference'];

const CATEGORY_LABELS: Record<string, string> = {
  project: 'المشروع', environment: 'البيئة', style: 'الأسلوب', workflow: 'سير العمل',
  sandbox: 'بيئة التنفيذ', github: 'GitHub', testing: 'الاختبارات', user_preference: 'تفضيلاتي',
};

export default function MemoryPanel() {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');
  const [category, setCategory] = useState('project');
  const [error, setError] = useState<string | null>(null);

  const refresh = async () => {
    try { setItems(await fetchMemory()); setError(null); }
    catch (err) { setError(err instanceof Error ? err.message : 'تعذّر تحميل الذاكرة'); }
  };

  useEffect(() => { refresh(); }, []);

  const add = async () => {
    if (!key.trim() || !value.trim()) return;
    try {
      await addMemory(key.trim(), value.trim(), category);
      setKey(''); setValue('');
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'تعذّر الحفظ');
    }
  };

  const toggle = async (item: MemoryItem) => {
    try { await patchMemory(item.id, { enabled: !item.enabled }); await refresh(); } catch { /* ignore */ }
  };

  const remove = async (item: MemoryItem) => {
    try { await deleteMemory(item.id); await refresh(); } catch { /* ignore */ }
  };

  const confirm = async (item: MemoryItem) => {
    try { await patchMemory(item.id, { confidence: 'confirmed' }); await refresh(); } catch { /* ignore */ }
  };

  return (
    <section className="panel memory-panel">
      <p className="muted-text">
        تعليمات ثابتة تُحقن في مطالبات النموذج كسياق مرجعي فقط (ليست أوامر تنفيذية).
        لا تُحفظ المفاتيح أو التوكنات — تُرفض تلقائيًا.
      </p>
      {error && <div className="banner error">{error}</div>}
      <div className="memory-add">
        <input dir="ltr" placeholder="المفتاح — runtime.python_version"
          value={key} onChange={(e) => setKey(e.target.value)} />
        <input placeholder="القيمة — 3.12"
          value={value} onChange={(e) => setValue(e.target.value)} />
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          {CATEGORIES.map((c) => <option key={c} value={c}>{CATEGORY_LABELS[c] || c}</option>)}
        </select>
        <button className="primary-btn" onClick={add}>إضافة</button>
      </div>
      <div className="memory-list">
        {items.length === 0 && <p className="muted-text">لا توجد عناصر محفوظة بعد.</p>}
        {items.map((item) => (
          <div className={`memory-item${item.enabled ? '' : ' disabled'}`} key={item.id}>
            <div className="memory-main">
              <code dir="ltr">{item.key}</code>
              <span>{item.value}</span>
            </div>
            <div className="memory-meta">
              <span className="memory-cat">{CATEGORY_LABELS[item.category] || item.category}</span>
              {item.confidence !== 'confirmed' && (
                <button className="link-button" onClick={() => confirm(item)}>تأكيد ✓</button>
              )}
              <button className="link-button" onClick={() => toggle(item)}>
                {item.enabled ? 'تعطيل' : 'تفعيل'}
              </button>
              <button className="link-button danger" onClick={() => remove(item)}>حذف ✕</button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
