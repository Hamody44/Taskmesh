import type { Task } from './types';
import type {
  DiffInfo, MediaJobInfo, MemoryItem, PlanInfo, RecoveryInfo, SandboxHealth, ToolInfo, UsageInfo,
} from './types';
import type { ProvidersStatus } from './types';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    let detail = `خطأ ${response.status}`;
    try {
      const body = await response.json();
      if (body && typeof body.detail === 'string') detail = body.detail;
    } catch {
      /* keep default message */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function fetchTasks(limit = 100): Promise<Task[]> {
  return request<Task[]>(`/api/tasks?limit=${limit}`);
}

export function fetchTask(id: string): Promise<Task> {
  return request<Task>(`/api/tasks/${id}`);
}

export function createTask(
  prompt: string,
  github?: { repo: string; branch: string; writePath: string },
): Promise<Task> {
  const body: Record<string, unknown> = { prompt };
  if (github?.repo) {
    body.github_repo = github.repo;
    body.github_branch = github.branch || null;
    body.github_write_path = github.writePath || null;
  }
  return request<Task>('/api/tasks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export function createTaskWithFile(prompt: string, file: File): Promise<Task> {
  const form = new FormData();
  form.append('prompt', prompt);
  form.append('file', file);
  return request<Task>('/api/tasks/with-file', { method: 'POST', body: form });
}

export interface GithubRepoInfo {
  full_name: string;
  private: boolean;
}

export function fetchGithubRepos(): Promise<GithubRepoInfo[]> {
  return request<GithubRepoInfo[]>('/api/github/repos');
}

export interface GithubBranchInfo {
  name: string;
  commit_sha: string;
}

export function fetchGithubBranches(repo: string): Promise<GithubBranchInfo[]> {
  return request<GithubBranchInfo[]>(
    `/api/github/branches?repo=${encodeURIComponent(repo)}`,
  );
}

export function replyToTask(taskId: string, message: string): Promise<Task> {
  return request<Task>(`/api/tasks/${taskId}/reply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
  });
}

export function uploadArtifact(taskId: string, file: File): Promise<void> {
  const form = new FormData();
  form.append('file', file);
  return request(`/api/tasks/${taskId}/artifacts`, { method: 'POST', body: form });
}

export interface DriveStatus {
  configured: boolean;
  authorized: boolean;
}

export function fetchDriveStatus(): Promise<DriveStatus> {
  return request<DriveStatus>('/oauth/drive/status');
}

export function fetchProvidersStatus(): Promise<ProvidersStatus> {
  return request<ProvidersStatus>('/api/providers');
}

export function cancelTask(taskId: string): Promise<Task> {
  return request<Task>(`/api/tasks/${taskId}/cancel`, { method: 'POST' });
}

export interface TerminalStatus {
  enabled: boolean;
}

export interface TerminalResult {
  session_id: string;
  cwd: string;
  exit_code: number;
  timed_out: boolean;
  stdout: string;
  stderr: string;
  duration_ms: number;
}

export function fetchTerminalStatus(): Promise<TerminalStatus> {
  return request<TerminalStatus>('/api/terminal/status');
}

export function terminalExec(sessionId: string | null, command: string, timeout = 120): Promise<TerminalResult> {
  return request<TerminalResult>('/api/terminal/exec', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, command, timeout }),
  });
}

export function terminalNewSession(): Promise<{ session_id: string }> {
  return request<{ session_id: string }>('/api/terminal/session', { method: 'POST' });
}

export function terminalDeleteSession(sessionId: string): Promise<void> {
  return request<void>(`/api/terminal/session/${sessionId}`, { method: 'DELETE' });
}

export interface ConversationInfo {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  last_message: string;
  last_status: string | null;
  active: boolean;
}

export interface ChatMessage {
  id: string;
  role: string;
  text: string;
  created_at: number;
  task_id: string | null;
  task_status: string | null;
  task: Task | null;
}

export interface ChatThread {
  id: string;
  title: string;
  created_at: number;
  updated_at: number | null;
  messages: ChatMessage[];
}

export interface ChatOptions {
  github_repo?: string;
  github_branch?: string;
  github_read_paths?: string[];
  github_write_path?: string;
  sandbox?: boolean | null;
  model_mode?: string;
  execution_mode?: string;
  request_id?: string;
}

export function fetchConversations(limit = 100): Promise<ConversationInfo[]> {
  return request<ConversationInfo[]>(`/api/conversations?limit=${limit}`);
}

export function createConversation(title = ''): Promise<{ id: string; title: string }> {
  return request<{ id: string; title: string }>('/api/conversations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  });
}

export function fetchConversation(id: string): Promise<ChatThread> {
  return request<ChatThread>(`/api/conversations/${id}`);
}

export function sendChatMessage(id: string, text: string, options: ChatOptions = {}): Promise<{ message_id: string; task: Task }> {
  return request<{ message_id: string; task: Task }>(`/api/conversations/${id}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, ...options }),
  });
}

export function sendChatMessageWithFile(id: string, text: string, file: File, options: ChatOptions = {}): Promise<{ message_id: string; task: Task }> {
  const form = new FormData();
  form.append('text', text);
  form.append('file', file);
  if (options.request_id) form.append('request_id', options.request_id);
  return request<{ message_id: string; task: Task }>(`/api/conversations/${id}/messages/with-file`, {
    method: 'POST',
    body: form,
  });
}

export function deleteConversation(id: string): Promise<void> {
  return request<void>(`/api/conversations/${id}`, { method: 'DELETE' });
}

export function sendChatMessageFull(id: string, text: string, options: ChatOptions = {}): Promise<{ message_id: string; task: Task; plan: PlanInfo | null }> {
  return request<{ message_id: string; task: Task; plan: PlanInfo | null }>(`/api/conversations/${id}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, ...options }),
  });
}

export function fetchPlan(planId: string): Promise<PlanInfo> {
  return request<PlanInfo>(`/api/plans/${planId}`);
}

export function approvePlan(planId: string): Promise<PlanInfo & { task?: Task }> {
  return request<PlanInfo & { task?: Task }>(`/api/plans/${planId}/approve`, { method: 'POST' });
}

export function rejectPlan(planId: string): Promise<PlanInfo> {
  return request<PlanInfo>(`/api/plans/${planId}/reject`, { method: 'POST' });
}

export function cancelPlan(planId: string): Promise<PlanInfo> {
  return request<PlanInfo>(`/api/plans/${planId}/cancel`, { method: 'POST' });
}

export function fetchTaskDiffs(taskId: string): Promise<DiffInfo[]> {
  return request<DiffInfo[]>(`/api/tasks/${taskId}/diff`);
}

export function reviewDiff(diffId: string, action: 'approve' | 'apply' | 'reject'): Promise<DiffInfo> {
  return request<DiffInfo>(`/api/diffs/${diffId}/${action}`, { method: 'POST' });
}

export function fetchMemory(): Promise<MemoryItem[]> {
  return request<MemoryItem[]>('/api/memory');
}

export function addMemory(key: string, value: string, category = 'project'): Promise<MemoryItem> {
  return request<MemoryItem>('/api/memory', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, value, category }),
  });
}

export function patchMemory(id: string, patch: Partial<MemoryItem>): Promise<MemoryItem> {
  return request<MemoryItem>(`/api/memory/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
}

export function deleteMemory(id: string): Promise<void> {
  return request<void>(`/api/memory/${id}`, { method: 'DELETE' });
}

export function fetchRecovery(taskId: string): Promise<RecoveryInfo> {
  return request<RecoveryInfo>(`/api/tasks/${taskId}/recovery`);
}

export function requestResume(taskId: string, approvalId?: string, requestId?: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(`/api/tasks/${taskId}/resume`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approval_id: approvalId ?? null, request_id: requestId ?? null }),
  });
}

export function approveApproval(approvalId: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(`/api/approvals/${approvalId}/approve`, { method: 'POST' });
}

export function fetchTools(refresh = false): Promise<{ tools: ToolInfo[]; available: boolean; cached: boolean }> {
  return request<{ tools: ToolInfo[]; available: boolean; cached: boolean }>(`/api/tools${refresh ? '?refresh=true' : ''}`);
}

export function fetchUsage(): Promise<UsageInfo> {
  return request<UsageInfo>('/api/usage');
}

export function fetchSandboxHealth(): Promise<SandboxHealth> {
  return request<SandboxHealth>('/api/sandbox/health');
}

export interface MediaCreateOptions {
  mediaType: 'image' | 'video';
  operation?: 'generate' | 'edit';
  prompt: string;
  outputFormat?: string;
  aspectRatio?: string;
  durationSeconds?: number;
  inputArtifactId?: string;
  idempotencyKey?: string;
}

export function createMedia(conversationId: string, options: MediaCreateOptions): Promise<MediaJobInfo> {
  return request<MediaJobInfo>(`/api/conversations/${conversationId}/media`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      media_type: options.mediaType,
      operation: options.operation || 'generate',
      prompt: options.prompt,
      output_format: options.outputFormat || (options.mediaType === 'video' ? 'mp4' : 'png'),
      aspect_ratio: options.aspectRatio || '16:9',
      duration_seconds: options.durationSeconds ?? null,
      input_artifact_id: options.inputArtifactId || null,
      idempotency_key: options.idempotencyKey,
    }),
  });
}

export function fetchMediaJob(conversationId: string, jobId: string): Promise<MediaJobInfo> {
  return request<MediaJobInfo>(
    `/api/media-jobs/${jobId}?conversation_id=${encodeURIComponent(conversationId)}`,
  );
}

export function cancelMediaJob(conversationId: string, jobId: string): Promise<MediaJobInfo> {
  return request<MediaJobInfo>(
    `/api/media-jobs/${jobId}/cancel?conversation_id=${encodeURIComponent(conversationId)}`,
    { method: 'POST' },
  );
}

export function retryMediaJob(conversationId: string, jobId: string): Promise<MediaJobInfo> {
  return request<MediaJobInfo>(
    `/api/media-jobs/${jobId}/retry?conversation_id=${encodeURIComponent(conversationId)}`,
    { method: 'POST' },
  );
}

export function mediaArtifactUrl(conversationId: string, artifactId: string): string {
  return `/api/artifacts/${artifactId}/download?conversation_id=${encodeURIComponent(conversationId)}`;
}
