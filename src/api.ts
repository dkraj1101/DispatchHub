import { getAccessToken } from './auth';

export type RequestOptions = {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
};

export async function requestJson<T>(url: string, options: RequestOptions = {}): Promise<T> {
  const headers = { ...options.headers };
  let body: BodyInit | undefined;

  if (options.body instanceof FormData) {
    body = options.body;
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }

  const token = getAccessToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(url, { method: options.method ?? 'GET', headers, body });
  const result: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof result === 'object' && result !== null && 'detail' in result
      ? result.detail
      : undefined;
    throw new Error(typeof detail === 'string'
      ? detail
      : 'Request could not be completed. Check your input or try again.');
  }
  return result as T;
}

export function copilotApi<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  return requestJson<T>('/api/copilot' + path, { method, body });
}

export function operationsApi<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return requestJson<T>('/api/operations' + path, options);
}

export function errorMessage(failure: unknown): string {
  return failure instanceof Error ? failure.message : 'Something went wrong. Please try again.';
}
