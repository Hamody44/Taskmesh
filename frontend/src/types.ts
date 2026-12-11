export type TaskStatus = 'queued' | 'running' | 'retry_wait' | 'completed' | 'failed';

export type DriveStatus = 'not_ready' | 'pending' | 'saved' | 'error';

export interface TaskArtifact {
  id: string;
  name: string;
  webViewLink: string;
}

export interface Task {
  id: string;
  prompt: string;
  status: TaskStatus;
  executor: string | null;
  recommended_executor: string | null;
  result: string | null;
  error: string | null;
  created_at: string | null;
  updated_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  attempt_count: number;
  max_attempts: number;
  next_attempt_at: string | null;
  drive_file_id: string | null;
  drive_link: string | null;
  drive_status: DriveStatus;
  drive_error: string | null;
  drive_artifacts: TaskArtifact[];
}

export const STATUS_LABELS: Record<TaskStatus, string> = {
  queued: 'في الانتظار',
  running: 'قيد التنفيذ',
  retry_wait: 'بانتظار إعادة المحاولة',
  completed: 'مكتملة',
  failed: 'فاشلة',
};

export const EXECUTOR_LABELS: Record<string, string> = {
  gemini: 'Gemini',
  cloudflare: 'Cloudflare',
  openrouter: 'OpenRouter',
};

export const DRIVE_STATUS_LABELS: Record<DriveStatus, string> = {
  not_ready: 'غير جاهزة للحفظ',
  pending: 'بانتظار الحفظ في Drive',
  saved: 'محفوظة في Drive',
  error: 'فشل الحفظ في Drive',
};
