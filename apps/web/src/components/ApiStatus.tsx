
"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, AlertCircle, LoaderCircle } from "lucide-react";
import { getApiHealth } from "@/lib/api";

type Status = "checking" | "online" | "offline";

export default function ApiStatus() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    const controller = new AbortController();

    getApiHealth()
      .then(() => setStatus("online"))
      .catch(() => setStatus("offline"));

    return () => controller.abort();
  }, []);

  const styles = {
    checking: "bg-blue-50 text-blue-700",
    online: "bg-green-50 text-green-700",
    offline: "bg-red-50 text-red-700",
  };

  return (
    <div
      className={`inline-flex items-center gap-2 rounded-full px-3 py-2 text-xs font-medium ${styles[status]}`}
    >
      {status === "checking" && (
        <LoaderCircle size={15} className="animate-spin" />
      )}

      {status === "online" && <CheckCircle2 size={15} />}

      {status === "offline" && <AlertCircle size={15} />}

      {status === "checking" && "Checking API..."}

      {status === "online" && "API Online"}

      {status === "offline" && "API Offline"}
    </div>
  );
}
