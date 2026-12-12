import { NextResponse } from "next/server";

import { getBackendUrl, noStore } from "@/lib/auth-server";

// Same-origin proxy for the backend health check. The browser must not
// call the API directly: the CSP `connect-src` does not allow the
// backend origin, which made the "API Online" badge report offline
// even when the backend was up.
export async function GET() {
  try {
    const response = await fetch(getBackendUrl("/health"), {
      cache: "no-store",
    });

    if (!response.ok) {
      throw new Error(`Backend responded with ${response.status}.`);
    }

    const payload: unknown = await response.json();

    return noStore(NextResponse.json(payload));
  } catch {
    return noStore(
      NextResponse.json(
        { status: "error", service: "docuflow-api" },
        { status: 503 },
      ),
    );
  }
}
