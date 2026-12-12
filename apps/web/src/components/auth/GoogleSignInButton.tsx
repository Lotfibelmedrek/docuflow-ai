
"use client";

import Script from "next/script";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";

type GoogleCredentialResponse = {
  credential: string;
};

type GoogleButtonOptions = {
  theme?: "outline" | "filled_blue" | "filled_black";
  size?: "large" | "medium" | "small";
  text?: "signin_with" | "signup_with" | "continue_with";
  shape?: "rectangular" | "pill" | "circle" | "square";
  width?: number;
  logo_alignment?: "left" | "center";
};

type GoogleIdentityAPI = {
  initialize: (config: {
    client_id: string;
    callback: (response: GoogleCredentialResponse) => void;
    auto_select?: boolean;
    ux_mode?: "popup";
  }) => void;

  renderButton: (
    parent: HTMLElement,
    options: GoogleButtonOptions
  ) => void;
};

declare global {
  interface Window {
    google?: {
      accounts: {
        id: GoogleIdentityAPI;
      };
    };
  }
}

type GoogleSignInButtonProps = {
  /**
   * "login" starts a session, "link" attaches the Google identity to
   * the account that is already signed in.
   */
  mode?: "login" | "link";
  onLinked?: () => void;
  width?: number;
};

export default function GoogleSignInButton({
  mode = "login",
  onLinked,
  width = 350,
}: GoogleSignInButtonProps) {
  const router = useRouter();
  const buttonRef = useRef<HTMLDivElement>(null);
  const initializedRef = useRef(false);

  const [scriptLoaded, setScriptLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const clientId = process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID;

  const handleGoogleCredential = useCallback(
    async (response: GoogleCredentialResponse) => {
      if (!response.credential) {
        setError("Google did not return a valid credential.");
        return;
      }

      setLoading(true);
      setError("");
      setSuccess("");

      try {
        const result = await fetch(
          mode === "link"
            ? "/api/auth/google/link"
            : "/api/auth/google",
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              credential: response.credential,
            }),
            cache: "no-store",
          },
        );

        const data = await result.json().catch(() => null);

        if (!result.ok) {
          const detail = data?.detail;

          throw new Error(
            typeof detail === "string"
              ? detail
              : typeof detail?.message === "string"
                ? detail.message
                : "Google authentication failed."
          );
        }

        if (mode === "link") {
          setSuccess(
            "Google account linked. You can now sign in with Google."
          );
          onLinked?.();
          return;
        }

        router.replace("/");
        router.refresh();
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : "Unable to connect to the authentication service."
        );
      } finally {
        setLoading(false);
      }
    },
    [mode, onLinked, router]
  );

  const initializeGoogle = useCallback(() => {
    if (
      !scriptLoaded ||
      !clientId ||
      !window.google ||
      !buttonRef.current ||
      initializedRef.current
    ) {
      return;
    }

    try {
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: (response) => {
          void handleGoogleCredential(response);
        },
        auto_select: false,
        ux_mode: "popup",
      });

      buttonRef.current.replaceChildren();

      window.google.accounts.id.renderButton(
        buttonRef.current,
        {
          theme: "outline",
          size: "large",
          text: "continue_with",
          shape: "rectangular",
          width,
          logo_alignment: "left",
        }
      );

      initializedRef.current = true;
    } catch {
      setError("Unable to initialize Google Sign-In.");
    }
  }, [scriptLoaded, clientId, handleGoogleCredential, width]);

  useEffect(() => {
    // Initializes the third-party Google widget; setError only runs
    // if the widget cannot be initialized.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    initializeGoogle();
  }, [initializeGoogle]);

  if (!clientId) {
    return (
      <p className="auth-error">
        Google Client ID is not configured.
      </p>
    );
  }

  return (
    <div className="google-auth-container">
      <Script
        src="https://accounts.google.com/gsi/client"
        strategy="afterInteractive"
        onLoad={() => setScriptLoaded(true)}
        onError={() =>
          setError("Unable to load Google authentication.")
        }
      />

      <div
        ref={buttonRef}
        className="google-button-wrapper"
        aria-busy={loading}
      />

      {loading && (
        <p className="auth-hint">
          {mode === "link"
            ? "Linking your Google account..."
            : "Signing in with Google..."}
        </p>
      )}

      {success && (
        <p className="auth-hint" role="status">
          {success}
        </p>
      )}

      {error && (
        <p className="auth-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
