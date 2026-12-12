
export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}

export async function getApiHealth(): Promise<HealthResponse> {
  // Same-origin BFF proxy (see app/api/health/route.ts). Calling the
  // backend directly from the browser is blocked by the CSP.
  const response = await fetch("/api/health", {
    cache: "no-store",
  });

  if (!response.ok) {
    throw new Error(`API error: ${response.status}`);
  }

  return response.json() as Promise<HealthResponse>;
}
