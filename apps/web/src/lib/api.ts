
const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL;

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}

export async function getApiHealth(): Promise<HealthResponse> {
  if (!API_BASE_URL) {
    throw new Error("API URL is not configured.");
  }

  const response = await fetch(`${API_BASE_URL}/health`, {
    cache: "no-store",
  });

  if (!response.ok) {
    throw new Error(`API error: ${response.status}`);
  }

  return response.json() as Promise<HealthResponse>;
}
