import { useEffect, useState } from 'react';
import { fetchSandboxHealth, fetchUsage } from '../api';
import { STATUS_LABELS, type SandboxHealth, type UsageInfo } from '../types';

const HEALTH_LABELS: Record<SandboxHealth['status'], string> = {
  healthy: 'بيئة التنفيذ تعمل بشكل طبيعي',
  bridge_disconnected: 'الجسر غير متصل',
  sandbox_unavailable: 'بيئة التنفيذ غير متاحة',
  sandbox_overloaded: 'بيئة التنفيذ محمّلة بالكامل',
};

const HEALTH_ICONS: Record<SandboxHealth['status'], string> = {
  healthy: '🟢',
  bridge_disconnected: '🔴',
  sandbox_unavailable: '🔴',
  sandbox_overloaded: '🟠',
};

const JOB_STATUS_LABELS: Record<string, string> = {
  queued: 'في الانتظار',
  running: 'قيد التنفيذ',
  completed: 'مكتمل',
  failed: 'فاشل',
  cancelled: 'ملغى',
};

function formatAge(seconds: number | undefined | null): string {
  if (seconds === undefined || seconds === null) return '—';
  if (seconds < 60) return `${Math.round(seconds)} ث`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} د ${Math.round(seconds % 60)} ث`;
  return `${Math.floor(seconds / 3600)} س ${Math.floor((seconds % 3600) / 60)} د`;
}

function heartbeatAge(health: SandboxHealth | null): number | null {
  const ts = health?.bridge?.last_heartbeat;
  if (!ts) return null;
  return Date.now() / 1000 - ts;
}

export default function MonitorPanel() {
  const [usage, setUsage] = useState<UsageInfo | null>(null);
  const [health, setHealth] = useState<SandboxHealth | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const refresh = async () => {
      try {
        const [usageData, healthData] = await Promise.all([fetchUsage(), fetchSandboxHealth()]);
        if (!alive) return;
        setUsage(usageData);
        setHealth(healthData);
        setError(null);
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : 'تعذّر تحميل المراقبة');
      }
    };
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  const statusList = Object.entries(usage?.tasks.by_status ?? {}).sort((a, b) => b[1] - a[1]);
  const executorList = Object.entries(usage?.executors ?? {}).sort((a, b) => b[1].total - a[1].total);
  const jobCountList = Object.entries(health?.job_counts ?? {}).sort((a, b) => b[1] - a[1]);
  const hbAge = heartbeatAge(health);

  return (
    <div className="monitor-panel">
      {error && <div className="banner error">{error}</div>}

      <section className="monitor-card">
        <h2>حالة بيئة التنفيذ</h2>
        {health === null ? (
          <p className="muted-text">جارٍ التحميل…</p>
        ) : (
          <>
            <div className={`monitor-status status-chip status-${health.status}`}>
              {HEALTH_ICONS[health.status]} {HEALTH_LABELS[health.status]}
            </div>
            {health.bridge && (
              <dl className="monitor-grid">
                <div><dt>عامل الجسر</dt><dd>{health.bridge.worker_id || '—'}</dd></div>
                <div><dt>مهام نشطة</dt><dd>{health.bridge.active_jobs ?? 0}</dd></div>
                <div><dt>تنفيذات جارية</dt><dd>{health.bridge.sandbox_active ?? 0} / {health.bridge.sandbox_max_concurrent ?? '—'}</dd></div>
                <div><dt>في طابور البيئة</dt><dd>{health.bridge.sandbox_queued ?? 0}</dd></div>
                <div><dt>زمن الاستجابة</dt><dd>{health.bridge.last_latency_ms != null ? `${Math.round(health.bridge.last_latency_ms)} م.ث` : '—'}</dd></div>
                <div><dt>آخر نبضة</dt><dd>{hbAge != null ? `قبل ${formatAge(hbAge)}` : '—'}</dd></div>
              </dl>
            )}
          </>
        )}
      </section>

      <section className="monitor-card">
        <h2>مهام بيئة التنفيذ الحية</h2>
        {(health?.jobs?.length ?? 0) === 0 ? (
          <p className="muted-text">لا توجد مهام قيد التنفيذ الآن</p>
        ) : (
          <table className="monitor-table">
            <thead>
              <tr><th>الحالة</th><th>العمر</th><th>المحاولات</th><th>الناتج الجزئي</th></tr>
            </thead>
            <tbody>
              {(health?.jobs ?? []).map((job) => (
                <tr key={job.id}>
                  <td>{JOB_STATUS_LABELS[job.status] || job.status}</td>
                  <td>{formatAge(job.age_seconds)}</td>
                  <td>{job.attempt_count ?? 0}</td>
                  <td>{job.has_partial_output ? 'يبث الآن' : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {jobCountList.length > 0 && (
          <div className="monitor-chips">
            {jobCountList.map(([status, count]) => (
              <span className="link-chip" key={status}>
                {JOB_STATUS_LABELS[status] || status}: {count}
              </span>
            ))}
          </div>
        )}
      </section>

      <section className="monitor-card">
        <h2>إحصاءات الاستخدام</h2>
        {usage === null ? (
          <p className="muted-text">جارٍ التحميل…</p>
        ) : (
          <>
            <div className="monitor-grid">
              <div><dt>إجمالي المهام</dt><dd>{usage.tasks.total}</dd></div>
              <div><dt>آخر 24 ساعة</dt><dd>{usage.tasks.last_24h_total}</dd></div>
              <div><dt>المحادثات</dt><dd>{usage.conversations.total}</dd></div>
              <div><dt>الرسائل</dt><dd>{usage.conversations.messages}</dd></div>
              <div><dt>متوسط زمن الإنجاز</dt><dd>{usage.duration.avg_seconds != null ? formatAge(usage.duration.avg_seconds) : '—'}</dd></div>
              <div><dt>أبطأ 5%</dt><dd>{usage.duration.p95_seconds != null ? formatAge(usage.duration.p95_seconds) : '—'}</dd></div>
              <div><dt>تنفيذات البيئة</dt><dd>{usage.sandbox.jobs_total}</dd></div>
              <div><dt>ملفات مُنتَجة</dt><dd>{usage.sandbox.files}</dd></div>
            </div>
            <h3>المهام حسب الحالة</h3>
            {statusList.length === 0 ? (
              <p className="muted-text">لا مهام بعد</p>
            ) : (
              <div className="monitor-chips">
                {statusList.map(([status, count]) => (
                  <span className="link-chip" key={status}>
                    {STATUS_LABELS[status as keyof typeof STATUS_LABELS] || status}: {count}
                  </span>
                ))}
              </div>
            )}
          </>
        )}
      </section>

      <section className="monitor-card">
        <h2>المزوّدون</h2>
        {executorList.length === 0 ? (
          <p className="muted-text">لا بيانات بعد</p>
        ) : (
          <table className="monitor-table">
            <thead>
              <tr><th>المزوّد</th><th>الإجمالي</th><th>مكتملة</th><th>فاشلة</th></tr>
            </thead>
            <tbody>
              {executorList.map(([name, stats]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td>{stats.total}</td>
                  <td>{stats.completed ?? 0}</td>
                  <td>{stats.failed ?? 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
