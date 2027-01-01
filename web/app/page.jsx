"use client";
import { Activity, AlertTriangle, ArrowUpRight, Check, ChevronRight, FlaskConical, GitPullRequest, LoaderCircle, Menu, Play, RefreshCw, Search, ShieldCheck, Sparkles, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL, api } from "@/lib/api";
import { DemoReleases, PublicDemo, ReviewRelease, SignIn, useDashboardSession } from "./releases/release-panel";
import SystemStatus from "./system-status";

const pendingReviewKey = "dockproof:pending-review";
const scenarioLabels = {
    "secure-fix": "Verified fix",
    "incomplete-fix": "Incomplete fix",
    "risky-change": "Security regression",
};
function statusLabel(status) {
    return status.replaceAll("_", " ");
}

function HistoricalEvidence({ tasks }) {
    if (!tasks.length) return null;
    return <details className="release-panel">
      <summary>Historical review evidence</summary>
      {tasks.map((task) => <details className="raw-evidence" key={task.id}>
        <summary>{task.title} · {statusLabel(task.status)}</summary>
        <p>{task.summary}</p>
        {task.findings.map((finding, index) => <p key={index}>
          <strong>{finding.severity} · {finding.title}</strong> {finding.detail}
        </p>)}
        <pre>{JSON.stringify(task.evidence, null, 2)}</pre>
      </details>)}
    </details>;
}

function EmptyState({ onRun }) {
    return (<main className="empty-state">
      <div className="empty-mark"><FlaskConical aria-hidden/></div>
      <p className="eyebrow">Release dashboard</p>
      <h1>Don&apos;t trust the fix.<br /><em>Prove it.</em></h1>
      <p className="empty-copy">
        Try a sample pull request with simulated CI evidence.
      </p>
      <button className="primary-action" onClick={() => onRun("secure-fix")} type="button">
        <Play aria-hidden/> Run the verified-fix demo
      </button>
    </main>);
}
export default function Dashboard() {
    const { config, session, refresh: refreshSession } = useDashboardSession();
    const [reviews, setReviews] = useState([]);
    const [selectedId, setSelectedId] = useState(null);
    const [requestedReviewId, setRequestedReviewId] = useState(null);
    const [loading, setLoading] = useState(true);
    const [creating, setCreating] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [scenarioOpen, setScenarioOpen] = useState(false);
    const [mobileNav, setMobileNav] = useState(false);
    const selected = useMemo(() => reviews.find((review) => review.id === selectedId) ?? reviews[0] ?? null, [reviews, selectedId]);
    const loadReviews = useCallback(async () => {
        try {
            const data = await api.listReviews();
            setReviews(data.items);
            setSelectedId((current) => current ?? data.items[0]?.id ?? null);
            setError("");
        }
        catch (requestError) {
            setError(requestError.status === 401 ? "" : requestError.message);
        }
        finally {
            setLoading(false);
        }
    }, []);
    useEffect(() => {
        if (config?.hosted && !session) {
            setReviews([]);
            return;
        }
        void loadReviews();
        if (!config?.enabled || !session) return;
        const timer = setInterval(() => { if (!document.hidden) void loadReviews(); }, 15000);
        return () => clearInterval(timer);
    }, [loadReviews, config?.enabled, config?.hosted, session]);
    useEffect(() => {
        const review = new URLSearchParams(window.location.search).get("review");
        let previousReview = null;
        try {
            previousReview = sessionStorage.getItem(pendingReviewKey);
        } catch {
            // Review links still work with browser storage disabled.
        }
        setRequestedReviewId(review || previousReview);
    }, []);
    useEffect(() => {
        if (requestedReviewId && reviews.some((review) => review.id === requestedReviewId)) {
            setSelectedId(requestedReviewId);
            setRequestedReviewId(null);
            try {
                sessionStorage.removeItem(pendingReviewKey);
            } catch {
                // The review is already selected.
            }
        }
    }, [requestedReviewId, reviews]);
    function rememberReview() {
        if (!requestedReviewId) return;
        try {
            sessionStorage.setItem(pendingReviewKey, requestedReviewId);
        } catch {
            // Sign-in remains available with browser storage disabled.
        }
    }
    useEffect(() => {
        if (!selected || !["queued", "running"].includes(selected.status))
            return;
        const source = new EventSource(`${API_URL}/reviews/${selected.id}/events`);
        source.addEventListener("review", (event) => {
            const next = JSON.parse(event.data);
            setReviews((current) => [next, ...current.filter((item) => item.id !== next.id)]);
        });
        source.onerror = () => { source.close(); void loadReviews(); };
        return () => source.close();
    }, [selected?.id, selected?.status, loadReviews]);
    async function runDemo(scenario) {
        setCreating(true);
        setScenarioOpen(false);
        try {
            const review = await api.createDemo(scenario);
            setReviews((current) => [review, ...current]);
            setSelectedId(review.id);
            setError("");
        }
        catch (requestError) {
            setError(requestError instanceof Error ? requestError.message : "Could not create the demo");
        }
        finally {
            setCreating(false);
        }
    }
    async function decide(decision) {
        if (!selected)
            return;
        try {
            const next = await api.decide(selected.id, decision);
            setReviews((current) => current.map((item) => item.id === next.id ? next : item));
        }
        catch (requestError) {
            setError(requestError instanceof Error ? requestError.message : "Decision failed");
        }
    }
    async function rerun() {
        if (!selected)
            return;
        try {
            const next = await api.rerun(selected.id);
            setReviews((current) => current.map((item) => item.id === next.id ? next : item));
            if (next.managed) setNotice("GitHub refresh queued. New revisions appear in the review queue.");
        }
        catch (requestError) {
            setError(requestError instanceof Error ? requestError.message : "Rerun failed");
        }
    }
    return (<div className="app-shell">
      <aside className={`sidebar ${mobileNav ? "mobile-open" : ""}`}>
        <div className="brand-row">
          <div className="brand-mark"><ShieldCheck aria-hidden/></div>
          <div><strong>DockProof</strong><span>Evidence console</span></div>
          <button className="mobile-close" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X /></button>
        </div>

        <nav className="primary-nav" aria-label="Primary navigation">
          <Link className="nav-item active" href="/"><Activity aria-hidden/><span>Review queue</span><b>{reviews.length}</b></Link>
          <Link className="nav-item" href="/repositories"><GitPullRequest aria-hidden/><span>Repositories</span></Link>
          {config?.enabled && <Link className="nav-item" href="/releases"><Activity aria-hidden/><span>Environments</span></Link>}
          {config?.hosted === false && <Link className="nav-item" href="/coding"><FlaskConical aria-hidden/><span>Coding agent</span></Link>}
          <Link className="nav-item" href="/policies"><ShieldCheck aria-hidden/><span>Policies</span></Link>
        </nav>

        <div className="sidebar-section">
          <div className="section-label"><span>Recent reviews</span><Search aria-hidden/></div>
          <div className="review-list">
            {reviews.map((review) => (<button className={`review-item ${selected?.id === review.id ? "active" : ""}`} key={review.id} onClick={() => { setSelectedId(review.id); setMobileNav(false); }} type="button">
                <span className={`review-dot ${review.status}`}/>
                <span><strong>{review.pull_request.repository}</strong><small>PR #{review.pull_request.number} · {review.pull_request.head_sha?.slice(0, 7)}</small></span>
                <ChevronRight aria-hidden/>
              </button>))}
          </div>
        </div>

        <SystemStatus />
      </aside>

      <section className="workspace">
        <header className="topbar">
          <button className="mobile-menu" onClick={() => setMobileNav(true)} aria-label="Open navigation"><Menu /></button>
          <div className="breadcrumb"><span>Workspace</span><ChevronRight /><strong>Review queue</strong></div>
          {session && <button className="secondary-button" onClick={async () => {
              await api.logout();
              await refreshSession();
          }}>Sign out</button>}
          {config?.hosted === false && !config.enabled && <div className="demo-menu-wrap">
            <button className="run-button" onClick={() => setScenarioOpen((open) => !open)} disabled={creating} type="button">
              {creating ? <LoaderCircle className="spin"/> : <Sparkles />} Run demo <ChevronRight />
            </button>
            {scenarioOpen && (<div className="scenario-menu">
                {Object.keys(scenarioLabels).map((scenario) => (<button key={scenario} onClick={() => void runDemo(scenario)} type="button">
                    <span>{scenarioLabels[scenario]}</span><small>{scenario.replaceAll("-", " ")}</small>
                  </button>))}
              </div>)}
          </div>}
        </header>

        {error && <div className="error-banner"><AlertTriangle /> {error}<button onClick={() => setError("")}><X /></button></div>}
        {notice && <div className="release-panel" role="status">{notice} <button onClick={() => setNotice("")} aria-label="Dismiss notice"><X /></button></div>}

        {config?.enabled && !session && <SignIn config={config} onSignIn={refreshSession} onGitHubSignIn={rememberReview} />}
        {config?.fake && session && <DemoReleases projectId={config.project_id} onReview={async (id) => {
            setRequestedReviewId(null);
            await loadReviews();
            setSelectedId(id);
        }} />}
        {config?.hosted && !session ? <PublicDemo /> : loading ? (<div className="loading-screen"><LoaderCircle className="spin"/><span>Loading evidence console…</span></div>) : !selected ? (<EmptyState onRun={(scenario) => void runDemo(scenario)}/>) : (<main className="review-workspace">
            <section className="review-hero">
              <div className="hero-main">
                <div className="hero-kicker">
                  {!selected.managed && <span className={`status-pill ${selected.status}`}>{statusLabel(selected.status)}</span>}
                  <span>Trace {selected.trace_id.slice(0, 8)}</span>
                </div>
                <p className="repo-line"><GitPullRequest /> {selected.pull_request.repository} <span>/</span> PR #{selected.pull_request.number}</p>
                <h1>{selected.pull_request.title}</h1>
                <p className="hero-description">{selected.pull_request.description}</p>
                <div className="hero-meta">
                  <span className="avatar">{selected.pull_request.author.slice(0, 2).toUpperCase()}</span>
                  <span>Opened by <strong>{selected.pull_request.author}</strong></span>
                  <i />
                  <span>{selected.pull_request.head_ref} → {selected.pull_request.base_ref}</span>
                  {selected.pull_request.head_sha && <code title={selected.pull_request.head_sha}>{selected.pull_request.head_sha.slice(0, 7)}</code>}
                  {selected.pull_request.html_url && <a href={selected.pull_request.html_url} target="_blank" rel="noreferrer">Open PR <ArrowUpRight /></a>}
                </div>
              </div>
            </section>

            {selected.managed ? config?.enabled && session && <ReviewRelease
              key={selected.id}
              review={selected}
              session={session}
              refreshRevision={config.fake ? null : rerun}
            /> : <>
              <section className="release-panel">
                <h2>Required GitHub CI</h2>
                <p>{selected.summary}</p>
                {selected.tasks.some((task) => task.agent_role === "ci" && task.evidence?.simulated) &&
                  <p>Simulated CI evidence</p>}
              </section>
              <section className="approval-bar">
                <div>
                  <span className="approval-icon"><ShieldCheck /></span>
                  <div><h2>{selected.approval ? `Decision recorded: ${selected.approval.decision}` : "Review decision"}</h2></div>
                </div>
                <div className="approval-actions">
                  {selected.status === "awaiting_approval" ? (<>
                    {selected.overall_decision !== "pass" && <p role="status">
                      {selected.approval_invalidated ? "A previous approval is invalid because this review is blocked." : "Approval requires passing CI."}
                    </p>}
                    <button className="reject-button" disabled={(config?.hosted || selected.managed) && !session?.reviewer} onClick={() => void decide("reject")}><X /> Request changes</button>
                    {selected.overall_decision === "pass" &&
                      <button className="approve-button" disabled={(config?.hosted || selected.managed) && !session?.reviewer} onClick={() => void decide("approve")}><Check /> Approve change</button>}
                  </>) : selected.status === "running" || selected.status === "queued" ? (<span className="collecting"><LoaderCircle className="spin"/> Collecting evidence</span>) : !selected.managed && (<button className="secondary-button" onClick={() => void rerun()}><RefreshCw /> Run review again</button>)}
                </div>
              </section>
            </>}
            <HistoricalEvidence tasks={selected.tasks.filter((task) => task.agent_role !== "ci")} />
          </main>)}
      </section>
    </div>);
}
