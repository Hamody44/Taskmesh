import { useEffect, useState } from 'react';
import { fetchTools } from '../api';
import type { ToolInfo } from '../types';

export default function ToolsPanel() {
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [available, setAvailable] = useState(true);
  const [cached, setCached] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = async (force = false) => {
    setLoading(true);
    try {
      const data = await fetchTools(force);
      setTools(data.tools);
      setAvailable(data.available);
      setCached(data.cached);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'تعذّر تحميل الأدوات');
    } finally { setLoading(false); }
  };

  useEffect(() => { refresh(); }, []);

  return (
    <section className="panel tools-panel">
      <div className="tools-head">
        <p className="muted-text">
          الأدوات المتاحة في بيئة التنفيذ المعزولة (مخزنة مؤقتًا لتفادي الفحوصات المتكررة).
        </p>
        <button className="ghost-btn" onClick={() => refresh(true)} disabled={loading}>
          {loading ? '…' : 'تحديث ⟳'}
        </button>
      </div>
      {error && <div className="banner error">{error}</div>}
      {!available && <div className="banner">بيئة التنفيذ غير قابلة للوصول حاليًا — قد تكون البيانات قديمة.</div>}
      <div className="tools-grid">
        {tools.map((tool) => (
          <div className={`tool-card tool-${tool.status}`} key={tool.id}>
            <div className="tool-row">
              <strong>{tool.label}</strong>
              <span className={`tool-dot ${tool.available ? 'up' : 'down'}`}>
                {tool.available ? '● متاحة' : '● غير متاحة'}
              </span>
            </div>
            <div className="tool-meta">
              {tool.version && <span dir="ltr" className="mono">{tool.version}</span>}
              {tool.heavy && <span className="memory-cat">ثقيلة</span>}
            </div>
          </div>
        ))}
        {tools.length === 0 && !loading && <p className="muted-text">لا توجد أدوات مسجلة.</p>}
      </div>
      {cached && <p className="muted-text">بيانات مخزنة مؤقتًا.</p>}
    </section>
  );
}
