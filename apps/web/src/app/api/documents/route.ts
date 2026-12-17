import { NextRequest, NextResponse } from "next/server";

import {
  clearSessionCookies,
  setSessionCookies,
  forwardBackendCall,
  forwardBackendMultipart,
  isSameOriginRequest,
  noStore,
} from "@/lib/auth-server";

export async function GET(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const organizationId = request.nextUrl.searchParams.get(
    "organization_id",
  );

  if (!organizationId) {
    return noStore(
      NextResponse.json(
        { detail: "organization_id is required." },
        { status: 400 },
      ),
    );
  }

  const backendParams = new URLSearchParams({
    organization_id: organizationId,
  });

  for (const key of [
    "limit",
    "offset",
    "q",
    "status",
    "document_type",
    "validation_status",
    "sort",
  ]) {
    const value = request.nextUrl.searchParams.get(key);

    if (value !== null && value !== "") {
      backendParams.set(key, value);
    }
  }

  const result = await forwardBackendCall(
    request,
    `/api/v1/documents?${backendParams.toString()}`,
  );

  const response = NextResponse.json(
    result.payload ?? { detail: "Invalid backend response." },
    { status: result.status },
  );

  if (result.sessionPayload && result.status !== 401) {
    setSessionCookies(response, result.sessionPayload);
  }

  if (result.status === 401) {
    clearSessionCookies(response);
  }

  return noStore(response);
}

export async function POST(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const result = await forwardBackendMultipart(
    request,
    "/api/v1/documents/upload",
  );

  const response = NextResponse.json(
    result.payload ?? { detail: "Invalid backend response." },
    { status: result.status },
  );

  if (result.sessionPayload && result.status !== 401) {
    setSessionCookies(response, result.sessionPayload);
  }

  if (result.status === 401) {
    clearSessionCookies(response);
  }

  return noStore(response);
}
