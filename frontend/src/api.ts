import type { Task } from './types';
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
