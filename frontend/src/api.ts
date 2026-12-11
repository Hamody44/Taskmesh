import type { Task } from './types';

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

export function createTask(prompt: string): Promise<Task> {
  return request<Task>('/api/tasks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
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
