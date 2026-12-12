"use client";

import { useCallback, useEffect, useState } from "react";

import { AlertCircle, CheckCircle2, RefreshCw, XCircle } from "lucide-react";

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

type Check = {
  label: string;
  detail: string;
  state: "ok" | "error" | "warning";
};

function StateIcon({ state }: { state: Check["state"] }) {
  if (state === "ok") {
    return <CheckCircle2 size={18} className="text-[#2f9e6e]" />;
  }

  if (state === "error") {
    return <XCircle size={18} className="text-[#dc6262]" />;
  }

  return <AlertCircle size={18} className="text-[#d19a2f]" />;
}

export default function DiagnosticsPage() {
  const [data, setData] = useState<GoogleHealthPayload | null>(null);
  const [origin, setOrigin] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setOrigin(window.location.origin);

    try {
      const response = await fetch("/api/health/google", {
        cache: "no-store",
      });

      setData((await response.json()) as GoogleHealthPayload);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Initial diagnostic load.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const checks: Check[] = data
    ? [
        {
          label: "Client ID Google côté frontend",
          detail: data.frontend_client_id ?? "NEXT_PUBLIC_GOOGLE_CLIENT_ID manquant",
          state: data.frontend_client_id ? "ok" : "error",
        },
        {
          label: "Client ID Google côté backend",
          detail: data.backend_client_id ?? "GOOGLE_CLIENT_ID manquant",
          state: data.backend_client_id ? "ok" : "error",
        },
        {
          label: "Les deux Client ID sont identiques",
          detail: data.client_ids_match
            ? "Frontend et backend utilisent le même projet Google."
            : "Ils diffèrent : le backend rejettera tous les jetons (401).",
          state: data.client_ids_match ? "ok" : "error",
        },
        {
          label: "Clés de signature Google accessibles",
          detail:
            data.gsi_reachable === true
              ? "oauth2/v3/certs répond : le backend peut vérifier les jetons."
              : "Google injoignable depuis le serveur (réseau, proxy ou pare-feu).",
          state: data.gsi_reachable ? "ok" : "error",
        },
        {
          label: "Backend DocuFlow joignable",
          detail: data.backend_reachable
            ? data.frontend_url ?? ""
            : data.error ?? "Backend injoignable.",
          state: data.backend_reachable ? "ok" : "error",
        },
        {
          label: "Origine du navigateur",
          detail: origin
            ? `${origin} — doit figurer dans « Authorized JavaScript origins ».`
            : "",
          state: "warning",
        },
        {
          label: "SMTP configuré (emails de vérification)",
          detail: data.smtp_configured
            ? "Les emails sont réellement envoyés."
            : "Aucun SMTP : les emails restent dans les logs du backend.",
          state: data.smtp_configured ? "ok" : "warning",
        },
        {
          label: "Vérification email obligatoire",
          detail: data.require_email_verification
            ? "Un compte non vérifié ne peut pas se connecter."
            : "La vérification email est désactivée.",
          state: "ok",
        },
      ]
    : [];

  return (
    <main className="min-h-screen bg-[#f7f9fc] px-6 py-10">
      <div className="mx-auto w-full max-w-3xl">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs font-bold tracking-[0.12em] text-[#5072d8]">
              DIAGNOSTIC
            </p>
            <h1 className="mt-2 text-2xl font-bold text-[#1b2233]">
              Google Sign-In &amp; emails
            </h1>
            <p className="mt-2 text-sm text-[#778197]">
              Vérifications en lecture seule. Seules des informations
              publiques (Client ID, origines) sont affichées.
            </p>
          </div>

          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="flex items-center gap-2 rounded-lg border border-[#e3e8f0] bg-white px-3 py-2 text-sm font-semibold text-[#3b465c] disabled:opacity-60"
          >
            <RefreshCw size={16} />
            {loading ? "Vérification..." : "Relancer"}
          </button>
        </div>

        {!data && !loading ? (
          <p className="mt-8 rounded-xl border border-[#f1d5d5] bg-[#fdf3f3] px-4 py-3 text-sm text-[#b34444]">
            Impossible de joindre le diagnostic. Vérifiez que le backend
            tourne sur le port 8000.
          </p>
        ) : null}

        <div className="mt-8 overflow-hidden rounded-xl border border-[#e9edf4] bg-white">
          {checks.map((check) => (
            <div
              key={check.label}
              className="flex items-start gap-3 border-b border-[#f1f4f9] px-5 py-4 last:border-b-0"
            >
              <div className="mt-0.5">
                <StateIcon state={check.state} />
              </div>

              <div className="min-w-0">
                <p className="text-sm font-semibold text-[#232c3f]">
                  {check.label}
                </p>
                <p className="mt-1 break-all text-xs text-[#7d879c]">
                  {check.detail}
                </p>
              </div>
            </div>
          ))}
        </div>

        <section className="mt-8 rounded-xl border border-[#e9edf4] bg-white px-5 py-5">
          <h2 className="text-sm font-bold text-[#232c3f]">
            Si le bouton Google affiche « origin is not allowed »
          </h2>

          <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm text-[#5b6579]">
            <li>
              Ouvrez{" "}
              <a
                className="text-[#5072d8] underline"
                href="https://console.cloud.google.com/apis/credentials"
                target="_blank"
                rel="noreferrer"
              >
                Google Cloud Console → Credentials
              </a>{" "}
              et sélectionnez le bon projet.
            </li>
            <li>
              Ouvrez le client OAuth (celui dont le Client ID est
              affiché ci-dessus).
            </li>
            <li>
              Dans <strong>Authorized JavaScript origins</strong>, ajoutez
              l&apos;origine affichée dans « Origine du navigateur », sans
              slash final ni chemin.
            </li>
            <li>
              Vérifiez que <strong>OAuth consent screen</strong> n&apos;est
              pas en mode <em>Testing</em> sans votre compte dans les
              utilisateurs de test.
            </li>
            <li>Enregistrez, attendez quelques minutes, puis relancez.</li>
          </ol>
        </section>
      </div>
    </main>
  );
}
