export type TaskStatus = 'fast' | 'queued' | 'running' | 'retry_wait' | 'sandbox_wait' | 'completed' | 'failed';

export type DriveStatus = 'not_ready' | 'pending' | 'saved' | 'error';

export type GithubStatus = 'not_ready' | 'pending' | 'saved' | 'error';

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
  github_repo: string | null;
  github_branch: string | null;
  github_read_paths: string[];
  github_write_path: string | null;
  github_status: GithubStatus;
  github_link: string | null;
  github_error: string | null;
  parent_task_id: string | null;
  conversation_id?: string | null;
  sandbox: boolean;
  requested_provider?: string | null;
  execution_mode?: string | null;
  plan_id?: string | null;
  recovery_state?: string | null;
  sandbox_job: SandboxJob | null;
  sandbox_attempts: SandboxAttempt[];
  sandbox_files: SandboxFileInfo[];
}

export interface SandboxFileInfo {
  id: string;
  filename: string;
  size: number;
  kind: string;
}

export interface SandboxAttempt {
  id: string;
  status: SandboxJob['status'];
  script_tail: string;
  error: string | null;
  exit_code: number | null;
  attempt_count: number;
  created_at: string | null;
  completed_at: string | null;
}

export interface SandboxJob {
  id: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  script: string;
  output: string | null;
  partial_output?: string | null;
  error: string | null;
  exit_code: number | null;
  attempt_count: number;
  max_attempts: number;
  worker_id: string | null;
}

export const STATUS_LABELS: Record<TaskStatus, string> = {
  fast: 'جارٍ التحضير',
  queued: 'في الانتظار',
  running: 'قيد التنفيذ',
  retry_wait: 'بانتظار إعادة المحاولة',
  sandbox_wait: 'بانتظار التنفيذ في بيئة التنفيذ',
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

export const GITHUB_STATUS_LABELS: Record<GithubStatus, string> = {
  not_ready: 'لا يوجد رفع إلى GitHub',
  pending: 'بانتظار الرفع إلى GitHub',
  saved: 'مرفوعة إلى GitHub',
  error: 'فشل الرفع إلى GitHub',
};

export type WorkerState = 'ready' | 'busy' | 'cooldown' | 'unconfigured' | 'disabled';

export interface WorkerInfo {
  id: string;
  state: WorkerState;
  model_set: boolean;
}

export interface ProvidersStatus {
  coordinator_configured: boolean;
  workers: WorkerInfo[];
}

export const WORKER_STATE_LABELS: Record<WorkerState, string> = {
  ready: 'جاهز',
  busy: 'يعمل الآن',
  cooldown: 'في فترة استرجاع',
  unconfigured: 'غير مُجهّز',
  disabled: 'مُعطّل',
};

export type PlanStatus = 'draft' | 'awaiting_approval' | 'approved' | 'rejected'
  | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled';

export interface PlanStep {
  id: number;
  title: string;
  description: string;
  kind: string;
  requires_approval: boolean;
}

export interface PlanInfo {
  id: string;
  task_id: string | null;
  intent: string;
  requires_sandbox: boolean;
  title: string;
  explanation: string;
  risk: string;
  steps: PlanStep[];
  status: PlanStatus;
  status_label: string;
  version: number;
}

export interface DiffFile {
  path: string;
  operation: 'added' | 'modified' | 'deleted' | 'unchanged';
  before_size: number;
  after_size: number;
  binary: boolean;
  too_large: boolean;
  unified_diff: string;
}

export interface DiffInfo {
  id: string;
  task_id: string;
  files: DiffFile[];
  status: string;
}

export interface MemoryItem {
  id: string;
  key: string;
  value: string;
  category: string;
  source: string;
  confidence: string;
  enabled: boolean;
}

export interface ToolInfo {
  id: string;
  label: string;
  executable: string | null;
  available: boolean;
  version: string;
  heavy: boolean;
  status: string;
}

export interface RecoveryInfo {
  task_id: string;
  state: string;
  task_status: string;
  can_resume: boolean;
  can_restart: boolean;
  github_link: string | null;
  result_ready: boolean;
}
