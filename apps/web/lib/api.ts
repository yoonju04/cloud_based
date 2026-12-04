export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  const data = await response.json();
  if (!response.ok) {
    const message = data.message || data.todo || data.error || response.statusText;
    throw new ApiError(message, response.status);
  }
  return data as T;
}
