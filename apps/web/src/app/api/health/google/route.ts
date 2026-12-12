import { NextResponse } from "next/server";

import { getBackendUrl, noStore } from "@/lib/auth-server";

type BackendGoogleHealth = {
  google_client_id?: string;
  frontend_url?: string;
  cors_origins?: string[];
  gsi_reachable?: boolean;
  smtp_configured?: boolean;
  require_email_verification?: boolean;
};

type GoogleHealthPayload = {
  frontend_client_id: string | null;
  backend_client_id: string | null;
  client_ids_match: boolean;
  frontend_url: string | null;
  cors_origins: string[];
  gsi_reachable: boolean | null;
  smtp_configured: boolean | null;
  require_email_verification: boolean | null;
  backend_reachable: boolean;
  error: string | null;
};

export async function GET() {
  const frontendClientId =
    process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID?.trim() ?? "";

  let backend: BackendGoogleHealth | null = null;
  let error: string | null = null;

  try {
    const response = await fetch(getBackendUrl("/health/google"), {
      cache: "no-store",
    });

    if (!response.ok) {
      throw new Error(`Backend responded with ${response.status}.`);
    }

    backend = (await response.json()) as BackendGoogleHealth;
  } catch (caught) {
    error =
      caught instanceof Error
        ? caught.message
        : "The backend is unreachable.";
  }

  const backendClientId = backend?.google_client_id?.trim() ?? "";

  const payload: GoogleHealthPayload = {
    frontend_client_id: frontendClientId || null,
    backend_client_id: backendClientId || null,
    client_ids_match:
      Boolean(frontendClientId) &&
      Boolean(backendClientId) &&
      frontendClientId === backendClientId,
    frontend_url: backend?.frontend_url ?? null,
    cors_origins: backend?.cors_origins ?? [],
    gsi_reachable: backend?.gsi_reachable ?? null,
    smtp_configured: backend?.smtp_configured ?? null,
    require_email_verification:
      backend?.require_email_verification ?? null,
    backend_reachable: backend !== null,
    error,
  };

  return noStore(NextResponse.json(payload));
}
