import { NextResponse, type NextRequest } from "next/server";

const isDev = process.env.NODE_ENV === "development";

function contentSecurityPolicy(): string {
  // Google Identity Services loads its widget script from
  // accounts.google.com and pulls assets from *.gstatic.com. Both must
  // be allowed here, otherwise the Google button never renders.
  const googleScriptSrc =
    "https://accounts.google.com https://*.gstatic.com";

  const scriptSrc = isDev
    ? `'self' 'unsafe-inline' 'unsafe-eval' ${googleScriptSrc}`
    : `'self' 'unsafe-inline' ${googleScriptSrc}`;

  return [
    "default-src 'self'",
    `script-src ${scriptSrc}`,
    "style-src 'self' 'unsafe-inline' https://accounts.google.com",
    "img-src 'self' data: blob: https://*.google.com https://*.gstatic.com",
    "font-src 'self' data:",
    "connect-src 'self' https://accounts.google.com https://*.google.com https://*.gstatic.com wss://accounts.google.com",
    "frame-src https://accounts.google.com https://*.google.com",
    "frame-ancestors 'self'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
    ...(isDev ? [] : ["upgrade-insecure-requests"]),
  ].join("; ");
}

function applySecurityHeaders(
  request: NextRequest,
  response: NextResponse,
): void {
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set(
    "Permissions-Policy",
    "camera=(), microphone=(), geolocation=()",
  );

  if (!isDev) {
    response.headers.set(
      "Strict-Transport-Security",
      "max-age=63072000; includeSubDomains",
    );
  }

  response.headers.set("Content-Security-Policy", contentSecurityPolicy());

  if (request.nextUrl.pathname.startsWith("/api/")) {
    response.headers.set("Cache-Control", "no-store");
  }
}

export function proxy(request: NextRequest) {
  const response = NextResponse.next();

  applySecurityHeaders(request, response);

  return response;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
