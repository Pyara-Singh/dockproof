"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

const workerLabels = {
  online: "Release worker online",
  offline: "Release worker offline · requests stay queued",
  unknown: "Release worker status unavailable",
  disabled: "Release worker disabled",
};

export default function SystemStatus() {
  const [status, setStatus] = useState();
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (document.hidden || pending) return;
      pending = true;
      try {
        const next = await api.systemStatus(
          AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
        );
        if (!controller.signal.aborted) setStatus(next);
      } catch {
        if (!controller.signal.aborted) setStatus(null);
      } finally {
        pending = false;
      }
    }
    void refresh();
    const timer = setInterval(refresh, 15000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  return <div className="system-card" role="status">
    {status ? <>
      <div>API online</div>
      <p>Database {status.database}</p>
      <p>{workerLabels[status.release_worker] ?? workerLabels.unknown}</p>
    </> : <div>{status === null ? "API status unavailable" : "Checking system status…"}</div>}
  </div>;
}
