"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import AuthShell from "./AuthShell";

export default function ResetPasswordForm() {
  const searchParams = useSearchParams();

  const token = searchParams.get("token");

  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    setError("");
    setMessage("");

    if (!token) {
      setError("This password reset link is missing its token.");
      return;
    }

    if (password.length < 12) {
      setError("Use at least 12 characters for your new password.");
      return;
    }

    if (password !== confirmation) {
      setError("The passwords do not match.");
      return;
    }

    setLoading(true);

    try {
      const response = await fetch(
        "/api/auth/reset-password",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            token,
            new_password: password,
          }),
          cache: "no-store",
        },
      );

      const data = await response.json().catch(() => null);

      if (!response.ok) {
        const detail = data?.detail;

        throw new Error(
          typeof detail === "string"
            ? detail
            : "Unable to reset your password."
        );
      }

      setMessage(
        typeof data?.message === "string"
          ? data.message
          : "Your password has been updated."
      );

      setPassword("");
      setConfirmation("");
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
        <div className="auth-eyebrow">NEW PASSWORD</div>

        <h2>Choose a new password</h2>

        <p>
          Your reset link is single-use and expires after
          60 minutes.
        </p>
      </div>

      {message ? (
        <>
          <div className="auth-success" role="status">
            {message}
          </div>

          <div className="auth-switch">
            <Link href="/login">
              Sign in with your new password
            </Link>
          </div>
        </>
      ) : (
        <form onSubmit={handleSubmit} className="auth-form">
          <div className="auth-field">
            <label htmlFor="password">New password</label>

            <input
              id="password"
              type="password"
              placeholder="At least 12 characters"
              autoComplete="new-password"
              minLength={12}
              maxLength={128}
              value={password}
              onChange={(event) =>
                setPassword(event.target.value)
              }
              required
            />
          </div>

          <div className="auth-field">
            <label htmlFor="confirmation">
              Confirm new password
            </label>

            <input
              id="confirmation"
              type="password"
              placeholder="Repeat your new password"
              autoComplete="new-password"
              minLength={12}
              maxLength={128}
              value={confirmation}
              onChange={(event) =>
                setConfirmation(event.target.value)
              }
              required
            />
          </div>

          {error && (
            <div className="auth-error" role="alert">
              {error}
            </div>
          )}

          <button
            type="submit"
            className="auth-submit"
            disabled={loading}
          >
            {loading ? "Updating..." : "Update password"}
          </button>
        </form>
      )}

      <div className="auth-switch">
        Back to <Link href="/login">sign in</Link>
      </div>
    </AuthShell>
  );
}
