import { useState } from 'react';
import { createTask } from '../api';

interface Props {
  onCreated: () => void;
}

export default function TaskForm({ onCreated }: Props) {
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const text = prompt.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    setSuccess(false);
    try {
      await createTask(text);
      setPrompt('');
      setSuccess(true);
      onCreated();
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
        placeholder="اكتب المهمة التي تريد تنفيذها بالذكاء الاصطناعي…"
        rows={4}
        maxLength={8000}
      />
      <button type="submit" disabled={busy || !prompt.trim()}>
        {busy ? 'جارٍ الإرسال…' : 'إرسال المهمة'}
      </button>
      {success && <p className="form-note success">أُرسلت المهمة وستبدأ قريبًا.</p>}
      {error && <p className="form-note error">{error}</p>}
    </form>
  );
}
