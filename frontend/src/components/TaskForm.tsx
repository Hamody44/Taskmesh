import { useRef, useState } from 'react';
import {
  createTask,
  createTaskWithFile,
  fetchGithubBranches,
  fetchGithubRepos,
  type GithubBranchInfo,
  type GithubRepoInfo,
} from '../api';

import type { Task } from '../types';

interface Props {
  onCreated?: (task: Task) => void;
}

export default function TaskForm({ onCreated }: Props) {
  const [prompt, setPrompt] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [useGithub, setUseGithub] = useState(false);
  const [repos, setRepos] = useState<GithubRepoInfo[] | null>(null);
  const [reposError, setReposError] = useState<string | null>(null);
  const [githubRepo, setGithubRepo] = useState('');
  const [branches, setBranches] = useState<GithubBranchInfo[] | null>(null);
  const [branchesError, setBranchesError] = useState<string | null>(null);
  const [githubBranch, setGithubBranch] = useState('');
  const [githubWritePath, setGithubWritePath] = useState('');
  const [sandbox, setSandbox] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const loadRepos = async () => {
    if (repos || reposError) return;
    try {
      const list = await fetchGithubRepos();
      setRepos(list);
    } catch (err) {
      setReposError(err instanceof Error ? err.message : 'تعذّر جلب المستودعات');
    }
  };

  const loadBranches = async (repo: string) => {
    setBranches(null);
    setBranchesError(null);
    setGithubBranch('');
    if (!repo) return;
    try {
      const list = await fetchGithubBranches(repo);
      setBranches(list);
    } catch (err) {
      setBranchesError(err instanceof Error ? err.message : 'تعذّر جلب الفروع');
    }
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const text = prompt.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    setSuccess(false);
    try {
      let created: Task;
      if (file) {
        created = await createTaskWithFile(text, file);
      } else {
        created = await createTask(text, useGithub && githubRepo
          ? { repo: githubRepo, branch: githubBranch, writePath: githubWritePath.trim() }
          : undefined, sandbox);
      }
      setPrompt('');
      setFile(null);
      if (fileInput.current) fileInput.current.value = '';
      setSuccess(true);
      onCreated?.(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'فشل إرسال المهمة');
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="task-form" onSubmit={submit}>
      <label htmlFor="task-prompt">مهمة جديدة</label>
      <textarea
        id="task-prompt"
        value={prompt}
        onChange={(event) => setPrompt(event.target.value)}
        placeholder="اكتب مهمتك… صف ما تريد تنفيذه بالذكاء الاصطناعي"
        rows={4}
        maxLength={8000}
      />
      <div className="form-row">
        <button
          type="button"
          className="attach-btn"
          title="إرفاق ملف"
          onClick={() => fileInput.current?.click()}
          disabled={busy}
        >
          📎 إرفاق
        </button>
        <input
          ref={fileInput}
          type="file"
          hidden
          onChange={(event) => {
            const chosen = event.target.files?.[0];
            setFile(chosen ?? null);
          }}
        />
        {file && (
          <span className="file-name">📎 {file.name} ({Math.ceil(file.size / 1024)} ك.ب)</span>
        )}
        <button type="submit" className="primary-btn" style={{ marginInlineStart: 'auto' }} disabled={busy || !prompt.trim()}>
          {busy ? 'جارٍ الإرسال…' : 'إرسال المهمة'}
        </button>
      </div>
      {file && (
        <p className="muted-text">
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setFile(null);
              if (fileInput.current) fileInput.current.value = '';
            }}
          >
            إزالة الملف المرفق ✕
          </button>
        </p>
      )}

      <details
        className="github-box"
        open={useGithub}
        onToggle={(e) => {
          const open = (e.target as HTMLDetailsElement).open;
          setUseGithub(open);
          if (open) loadRepos();
        }}
      >
        <summary>ربط GitHub (اختياري — قراءة المستودع ورفع النتيجة)</summary>
        {reposError && <p className="form-error">{reposError}</p>}
        {!reposError && repos === null && <p className="muted">جارٍ جلب المستودعات…</p>}
        {repos !== null && repos.length === 0 && (
          <p className="muted">لا توجد مستودعات متاحة للرمز المضبوط على الخادم.</p>
        )}
        {repos !== null && repos.length > 0 && (
          <>
            <label htmlFor="github-repo">المستودع</label>
            <select
              id="github-repo"
              value={githubRepo}
              onChange={(event) => {
                setGithubRepo(event.target.value);
                void loadBranches(event.target.value);
              }}
              disabled={!!file}
            >
              <option value="">— اختر مستودعًا —</option>
              {repos.map((repo) => (
                <option key={repo.full_name} value={repo.full_name}>
                  {repo.full_name}{repo.private ? ' (خاص)' : ''}
                </option>
              ))}
            </select>
            <label htmlFor="github-branch">الفرع (اختياري — الافتراضي: الفرع الرئيسي)</label>
            <select
              id="github-branch"
              value={githubBranch}
              onChange={(event) => setGithubBranch(event.target.value)}
              disabled={!!file || !githubRepo}
            >
              <option value="">— الفرع الافتراضي —</option>
              {(branches ?? []).map((branch) => (
                <option key={branch.name} value={branch.name}>
                  {branch.name}
                </option>
              ))}
            </select>
            {branchesError && <p className="form-error">{branchesError}</p>}
            {!branchesError && githubRepo && branches === null && (
              <p className="muted">جارٍ جلب الفروع…</p>
            )}
            <p className="muted">ستُقرأ ملفات المستودع النصية تلقائيًا كسياق للمهمة من الفرع المحدد.</p>
            <label htmlFor="github-write">مسار رفع النتيجة (اختياري)</label>
            <input
              id="github-write"
              value={githubWritePath}
              onChange={(event) => setGithubWritePath(event.target.value)}
              placeholder="out/result.md"
              disabled={!!file || !githubRepo}
            />
          </>
        )}
      </details>

      <p className="check-row">
        <label htmlFor="task-sandbox">
          <input
            id="task-sandbox"
            type="checkbox"
            checked={sandbox}
            onChange={(event) => setSandbox(event.target.checked)}
          />
          {' '}تنفيذ في بيئة معزولة (يُحوِّل النموذج المهمة إلى سكربت يُشغَّل على عامل بيئة التنفيذ)
        </label>
      </p>
      {success && <p className="muted-text">أُرسلت المهمة وستبدأ قريبًا.</p>}
      {error && <p className="form-error">{error}</p>}
    </form>
  );
}
