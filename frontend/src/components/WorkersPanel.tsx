import { useEffect, useState } from 'react';
import { fetchProvidersStatus } from '../api';
import {
  WORKER_STATE_LABELS,
  type ProvidersStatus,
  type WorkerInfo,
} from '../types';

interface Props {
  providersOverride?: ProvidersStatus | null;
}

const WORKER_META: Record<string, { label: string; avatar: string }> = {
  gemini: { label: 'Gemini', avatar: '✨' },
  cloudflare: { label: 'Cloudflare', avatar: '⛅' },
  openrouter: { label: 'OpenRouter', avatar: '🔮' },
};

export default function WorkersPanel({ providersOverride }: Props) {
  const [selfStatus, setSelfStatus] = useState<ProvidersStatus | null>(null);
  const status = providersOverride !== undefined ? providersOverride : selfStatus;

  useEffect(() => {
    if (providersOverride !== undefined) return;
    let cancelled = false;
    const load = async () => {
      try {
        const data = await fetchProvidersStatus();
        if (!cancelled) setSelfStatus(data);
      } catch {
        /* panel is informational; failures stay silent */
      }
    };
    load();
    const timer = setInterval(load, 8000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [providersOverride]);

  if (!status) return <p className="muted-text">جارٍ تحميل حالة المزوّدين…</p>;

  return (
    <section aria-label="حالة المزوّدين">
      <div className="provider-grid">
        <div className="provider-card">
          <div className="provider-card-head">
            <span className={`state-dot ${status.coordinator_configured ? 'ready' : 'unconfigured'}`} />
            <span>المنسّق (Cohere)</span>
          </div>
          <div className="provider-meta">
            {status.coordinator_configured
              ? 'مُهيّأ — يصنّف الطلبات ويختار المنفّذ فقط'
              : 'غير مُهيّأ — سيُستخدم الجدولة الاحتياطية'}
          </div>
        </div>
        {status.workers.map((worker: WorkerInfo) => {
          const meta = WORKER_META[worker.id] ?? { label: worker.id, avatar: '🔧' };
          return (
            <div key={worker.id} className="provider-card">
              <div className="provider-card-head">
                <span className={`state-dot ${worker.state}`} />
                <span>{meta.avatar} {meta.label}</span>
              </div>
              <div className="provider-meta">
                الحالة: {WORKER_STATE_LABELS[worker.state]}
                <br />
                {worker.model_set ? 'نموذج مضبوط' : 'لا يوجد نموذج مضبوط'}
              </div>
            </div>
          );
        })}
      </div>
      <div className="coordinator-note">
        المنسّق لا ينفّذ الطلبات — يختار فقط المنفّذ المناسب. النتائج تُنفَّذ عبر Gemini و Cloudflare
        و OpenRouter (النماذج المجانية فقط).
      </div>
    </section>
  );
}
