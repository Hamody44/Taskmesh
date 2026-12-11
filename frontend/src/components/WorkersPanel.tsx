import { useEffect, useState } from 'react';
import { fetchProvidersStatus } from '../api';
import {
  WORKER_STATE_LABELS,
  type ProvidersStatus,
  type WorkerInfo,
  type WorkerState,
} from '../types';

interface WorkerMeta {
  label: string;
  avatar: string;
  role: string;
}

const WORKER_META: Record<string, WorkerMeta> = {
  gemini: { label: 'Gemini', avatar: '✨', role: 'حرفيّ النجوم' },
  cloudflare: { label: 'Cloudflare', avatar: '⛅', role: 'حرفيّ السحاب' },
  openrouter: { label: 'OpenRouter', avatar: '🔮', role: 'حرفيّ البوابات' },
};

const STATE_CLASS: Record<WorkerState, string> = {
  ready: 'worker-state-ready',
  busy: 'worker-state-busy',
  cooldown: 'worker-state-cooldown',
  unconfigured: 'worker-state-off',
  disabled: 'worker-state-off',
};

export default function WorkersPanel() {
  const [status, setStatus] = useState<ProvidersStatus | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const data = await fetchProvidersStatus();
        if (!cancelled) setStatus(data);
      } catch {
        /* panel is decorative; failures stay silent */
      }
    };
    load();
    const timer = setInterval(load, 8000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  if (!status) return null;

  return (
    <section className="workers-panel" aria-label="حرفيّو الورشة">
      <h2>حرفيّو الورشة</h2>
      <div className="workers-row">
        <div className={`worker-card worker-state-${status.coordinator_configured ? 'ready' : 'off'}`}>
          <span className="worker-avatar" aria-hidden>🎩</span>
          <div className="worker-info">
            <span className="worker-name">المنسّق الأعلى</span>
            <span className="worker-role">يوزّع الطلبات على الحرفيّين</span>
            <span className="worker-state">
              {status.coordinator_configured ? 'في مكتبه' : 'لم يُستقدم بعد'}
            </span>
          </div>
        </div>
        {status.workers.map((worker: WorkerInfo) => {
          const meta = WORKER_META[worker.id] ?? { label: worker.id, avatar: '🔧', role: 'حرفيّ' };
          return (
            <div key={worker.id} className={`worker-card ${STATE_CLASS[worker.state]}`}>
              <span className="worker-avatar" aria-hidden>{meta.avatar}</span>
              <div className="worker-info">
                <span className="worker-name">{meta.label}</span>
                <span className="worker-role">{meta.role}</span>
                <span className="worker-state">{WORKER_STATE_LABELS[worker.state]}</span>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
