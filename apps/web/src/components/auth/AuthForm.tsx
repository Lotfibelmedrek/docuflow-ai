
"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Eye, EyeOff, ShieldCheck } from "lucide-react";

import AuthShell from "./AuthShell";
import GoogleSignInButton from "./GoogleSignInButton";

type AuthFormProps = {
  mode: "login" | "register";
};

export default function AuthForm({ mode }: AuthFormProps) {
  const router = useRouter();

  const isRegister = mode === "register";

  const [fullName, setFullName] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [unverifiedEmail, setUnverifiedEmail] = useState("");

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    setError("");
    setUnverifiedEmail("");
    setLoading(true);

    try {
      const endpoint = isRegister
        ? "/api/auth/register"
        : "/api/auth/login";

      const payload = isRegister
        ? {
            full_name: fullName.trim(),
            email: email.trim(),
            password,
            organization_name: organizationName.trim(),
          }
        : {
            email: email.trim(),
            password,
          };

      const response = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
        cache: "no-store",
      });

      const data = await response.json().catch(() => null);

      if (!response.ok) {
        const detail = data?.detail;

        const message =
          typeof detail === "string"
            ? detail
            : typeof detail?.message === "string"
              ? detail.message
              : "Please verify your information and try again.";

        if (detail?.code === "email_not_verified") {
          setUnverifiedEmail(email.trim());
        }

        throw new Error(message);
      }

      if (isRegister) {
        router.replace(
          `/check-email?email=${encodeURIComponent(
            email.trim()
          )}`
        );
        return;
      }

      router.replace("/");
      router.refresh();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "An unexpected error occurred."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthShell>
      <div className="auth-heading">
        <div className="auth-eyebrow">
          {isRegister ? "GET STARTED" : "WELCOME BACK"}
        </div>

        <h2>
          {isRegister ? "Create your account" : "Sign in to DocuFlow"}
        </h2>

        <p>
          {isRegister
            ? "Create your workspace and start managing documents."
            : "Enter your credentials to access your workspace."}
        </p>
      </div>

      <form onSubmit={handleSubmit} className="auth-form">
        {isRegister && (
          <>
            <div className="auth-field">
              <label htmlFor="fullName">Full name</label>
              <input
                id="fullName"
                type="text"
                placeholder="Your full name"
                autoComplete="name"
                minLength={2}
                maxLength={160}
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
                required
              />
            </div>

            <div className="auth-field">
              <label htmlFor="organizationName">
                Organization name
              </label>
              <input
                id="organizationName"
                type="text"
                placeholder="Your company name"
                autoComplete="organization"
                minLength={2}
                maxLength={160}
                value={organizationName}
                onChange={(event) =>
                  setOrganizationName(event.target.value)
                }
                required
              />
            </div>
          </>
        )}

        <div className="auth-field">
          <label htmlFor="email">Email address</label>

          <input
            id="email"
            type="email"
            placeholder="you@company.com"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </div>

        <div className="auth-field">
          <div className="auth-label-row">
            <label htmlFor="password">Password</label>

            {!isRegister && (
              <Link
                href="/forgot-password"
                className="auth-text-link"
              >
                Forgot password?
              </Link>
            )}
          </div>

          <div className="password-input-wrap">
            <input
              id="password"
              type={showPassword ? "text" : "password"}
              placeholder={
                isRegister
                  ? "At least 12 characters"
                  : "Enter your password"
              }
              autoComplete={
                isRegister ? "new-password" : "current-password"
              }
              minLength={isRegister ? 12 : undefined}
              maxLength={128}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />

            <button
              type="button"
              className="password-toggle"
              onClick={() => setShowPassword((previous) => !previous)}
              aria-label={
                showPassword ? "Hide password" : "Show password"
              }
            >
              {showPassword ? (
                <EyeOff size={18} />
              ) : (
                <Eye size={18} />
              )}
            </button>
          </div>
        </div>

        {error && (
          <div className="auth-error" role="alert">
            {error}
          </div>
        )}

        {unverifiedEmail && (
          <div className="auth-switch auth-inline-action">
            <Link
              href={`/check-email?email=${encodeURIComponent(
                unverifiedEmail
              )}`}
            >
              Resend verification email
            </Link>
          </div>
        )}

        <button
          type="submit"
          className="auth-submit"
          disabled={loading}
        >
          {loading
            ? "Please wait..."
            : isRegister
              ? "Create account"
              : "Sign in"}

          {!loading && <ArrowRight size={17} />}
        </button>
      </form>

      <div className="auth-divider">
        <span />
        <p>OR CONTINUE WITH</p>
        <span />
      </div>

      <GoogleSignInButton />

      <div className="auth-switch">
        {isRegister ? (
          <>
            Already have an account?{" "}
            <Link href="/login">Sign in</Link>
          </>
        ) : (
          <>
            Don&apos;t have an account?{" "}
            <Link href="/register">Create account</Link>
          </>
        )}
      </div>

      <div className="auth-security-note">
        <ShieldCheck size={15} />
        Your account and workspace are protected.
      </div>
    </AuthShell>
  );
}
