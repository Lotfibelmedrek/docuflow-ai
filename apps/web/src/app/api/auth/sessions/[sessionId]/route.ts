
import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE,
  clearSessionCookies,
  getBackendUrl,
  isSameOriginRequest,
  noStore,
} from "@/lib/auth-server";

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ sessionId: string }> },
) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const params = await context.params;

  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;

  if (!accessToken) {
    const response = NextResponse.json(
      { detail: "Not authenticated." },
      { status: 401 },
    );

    clearSessionCookies(response);

    return noStore(response);
  }

  const backendResponse = await fetch(
    `${getBackendUrl("")}/api/v1/auth/sessions/${params.sessionId}`,
    {
      method: "DELETE",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      cache: "no-store",
    },
  );

  const response =
    backendResponse.status === 204
      ? new NextResponse(null, { status: 204 })
      : NextResponse.json(
          { detail: "Invalid backend response." },
          { status: backendResponse.status },
        );

  if (backendResponse.status === 401) {
    clearSessionCookies(response);
  }

  return noStore(response);
}
