"use client";
import Link from "next/link";
import { CheckCircle2, LoaderCircle, ShieldCheck, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
function State({ enabled }) {
    return enabled ? <span className="policy-state enabled"><CheckCircle2 /> Enabled</span> : <span className="policy-state"><XCircle /> Disabled</span>;
}
export default function PoliciesPage() {
    const [policies, setPolicies] = useState(null);
    const [error, setError] = useState("");
    useEffect(() => { void api.getPolicies().then(setPolicies).catch((reason) => setError(reason instanceof Error ? reason.message : "Could not load policies")); }, []);
    return <main className="utility-page"><header className="utility-header"><div><p className="eyebrow">System configuration</p><h1>Policies</h1></div><nav className="utility-nav"><Link href="/">Review queue</Link><Link href="/repositories">Repositories</Link>{policies?.app_mode === "local" && <Link href="/coding">Coding agent</Link>}</nav></header>
    {error && <p className="coding-error">{error}</p>}
    {!policies && !error ? <p className="utility-empty"><LoaderCircle className="spin"/> Loading active policies…</p> : null}
    {policies && <section className="policy-grid">
      <article className="policy-card"><ShieldCheck /><h2>Review gate</h2>
        <p>Staging requires passing GitHub CI for the exact commit, a verified preview, and approval of the image digest.</p>
        <p>Webhook signature <strong>{policies.review.webhook_signature_required ? "required" : "unconfigured"}</strong></p>
      </article>
      <article className="policy-card"><ShieldCheck /><h2>Sandbox</h2>
        <p>API execution backend <strong>{policies.execution.backend}</strong></p>
        {policies.execution.network_access && <p>{policies.execution.network_access}</p>}
        {policies.execution.backend !== "disabled" && <p>Timeout <strong>{policies.execution.timeout_seconds}s</strong></p>}
      </article>
      <article className="policy-card"><ShieldCheck /><h2>Coding agent</h2>
        {policies.app_mode === "hosted" ? <p>Available in a local DockProof installation.</p> : <>
          <p>Maximum proposed files <strong>{policies.coding_agent.maximum_proposed_files}</strong></p>
          <p>Clean Git repository required</p>
          <State enabled={policies.coding_agent.enabled} />
          <p>Remote push <strong>{policies.coding_agent.remote_push_enabled ? "allowed" : "disabled"}</strong></p>
        </>}
      </article>
    </section>}
  </main>;
}
