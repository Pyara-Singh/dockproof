"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, request } from "@/lib/api";

const activeStates = new Set(["queued", "building", "validating", "deploying", "verifying", "reconciling"]);

const labels = {
  preview_busy: "Another request holds the shared preview. Check Environments for its owner.",
  preview_expired: "The preview expired. Request a new preview before approving it.",
  revision_changed: "The PR revision or eligibility changed. Open the current review.",
  required_test_missing_or_failed: "The required base-versus-head test needs passing head evidence.",
  review_approval_required: "Record the human review decision before approving the release.",
  github_revision_unavailable: "GitHub could not confirm the current PR. Try again.",
  staging_busy: "Staging already has an operation in progress.",
  staging_version_changed: "Staging changed. Review the current release before restoring.",
  restore_target_changed: "The previous release changed. Review the new restore target.",
};

function message(error) {
  return labels[error.code] || error.message;
}

function statusLabel(state) {
  return state?.replaceAll("_", " ") || "Unassigned";
}

/** @typedef {{id: string, status: string, head_sha: string, digest: ?string, url: string}} Deployment */

function useOperation(initial = null) {
  const [operation, setOperation] = useState(initial);
  const [error, setError] = useState("");
  const inspect = useCallback(async (id) => {
    try {
      const next = await request(`/deployments/${id}`);
      setOperation(next);
      setError("");
      return next;
    } catch (failure) {
      setError(message(failure));
      return null;
    }
  }, []);
  useEffect(() => {
    if (!operation?.id || !activeStates.has(operation.status)) return;
    const poll = () => { if (!document.hidden) void inspect(operation.id); };
    const timer = setInterval(poll, 5000);
    document.addEventListener("visibilitychange", poll);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [operation?.id, operation?.status, inspect]);
  return { operation, error, inspect };
}

function useActions() {
  const running = useRef(false);
  const keys = useRef(new Map());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function act(operation) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      await operation();
    } catch (failure) {
      setError(message(failure));
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  async function post(path, payload) {
    const attempt = JSON.stringify([path, payload]);
    if (!keys.current.has(attempt)) keys.current.set(attempt, crypto.randomUUID());
    const result = await request(path, {
      method: "POST",
      headers: { "Idempotency-Key": keys.current.get(attempt) },
      body: JSON.stringify(payload ?? {}),
    });
    keys.current.delete(attempt);
    return result;
  }
  return { act, post, busy, error };
}

export function SignIn({ config, onSignIn, onGitHubSignIn }) {
  const actions = useActions();
  return <section className="release-panel">
    <h2>Release dashboard</h2>
    {config.oauth && <a className="secondary-button" href="/api/v1/auth/login" onClick={onGitHubSignIn}>Sign in with GitHub</a>}
    {config.fake && <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
      await fetch("/api/v1/auth/local", { method: "POST" }).then((response) => {
        if (!response.ok) throw new Error("Local sign-in failed");
      });
      await onSignIn();
    })}>Start local demo session</button>}
    {actions.error && <p role="alert">{actions.error}</p>}
  </section>;
}

export function PublicDemo() {
  return <section className="release-panel">
    <h2>Sample release</h2>
    <dl>
      <dt>PR #12</dt><dd>Reviewed · base test failed, head test passed</dd>
      <dt>Preview</dt><dd>Ready · revision <code>29bb120</code></dd>
      <dt>Staging</dt><dd>Verified · revision <code>29bb120</code></dd>
    </dl>
    <p>Synthetic data for the portfolio demo.</p>
  </section>;
}

function Expiration({ date }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const update = () => setSeconds(Math.max(0, Math.ceil((Date.parse(date) - Date.now()) / 1000)));
    update();
    const timer = setInterval(update, 1000);
    return () => clearInterval(timer);
  }, [date]);
  return <time dateTime={date} title={new Date(date).toLocaleString()}>
    {seconds > 0 ? `${Math.floor(seconds / 60)}m ${seconds % 60}s remaining` : "Expired"}
  </time>;
}

function Operation({ operation }) {
  if (!operation) return null;
  return <div className="release-operation">
    <p><strong>{operation.action}</strong> · {statusLabel(operation.status)}</p>
    <dl>
      <dt>Revision</dt><dd><code>{operation.head_sha}</code></dd>
      {operation.digest && <><dt>Digest</dt><dd><code>{operation.digest}</code></dd></>}
      {operation.status === "ready" && operation.expires_at &&
        <><dt>Expires</dt><dd><Expiration date={operation.expires_at} /></dd></>}
      {operation.error && <><dt>Result</dt><dd>{statusLabel(operation.error.code)}</dd></>}
    </dl>
    {operation.status === "failed" && operation.environment === "staging" && <p>
      {operation.fallback_verified ? "Previous version still live, verified by the worker."
        : "No fallback version was verified for this attempt."}
    </p>}
    <div className="release-buttons">
      {operation.status === "ready" && <a href={operation.url} target="_blank" rel="noreferrer">Open preview</a>}
      {operation.build_url && <a href={operation.build_url} target="_blank" rel="noreferrer">Build logs</a>}
      {operation.provider_url && <a href={operation.provider_url} target="_blank" rel="noreferrer">Render deployment</a>}
    </div>
    {operation.timeline?.length > 0 && <details>
      <summary>Deployment timeline</summary>
      <ol>{operation.timeline.map((event, index) => <li key={index}>
        <time dateTime={event.at}>{new Date(event.at).toLocaleTimeString()}</time> {statusLabel(event.kind)}
        {event.detail.status && ` · ${statusLabel(event.detail.status)}`}
      </li>)}</ol>
    </details>}
  </div>;
}

export function ReviewRelease({ review, session }) {
  const [release, setRelease] = useState(null);
  const [approvalPrompt, setApprovalPrompt] = useState(false);
  const [promotionId, setPromotionId] = useState(null);
  const preview = useOperation();
  const promotion = useOperation();
  const actions = useActions();
  const refresh = useCallback(async () => {
    const next = await request(`/reviews/${review.id}/release`);
    setRelease(next);
    return next;
  }, [review.id]);
  useEffect(() => {
    const poll = async () => {
      if (document.hidden) return;
      try {
        await refresh();
      } catch {
        // The explicit deployment actions report server errors.
      }
    };
    void poll();
    const timer = setInterval(poll, 15000);
    return () => clearInterval(timer);
  }, [refresh]);
  useEffect(() => {
    if (release?.preview_id) void preview.inspect(release.preview_id);
  }, [release?.preview_id, release?.reserved, preview.inspect]);
  if (!release || release.legacy) return null;
  const assertions = { base_sha: release.base_sha, head_sha: release.head_sha };
  const operation = release.preview_id === preview.operation?.id ? preview.operation : null;
  const ready = operation?.status === "ready" && release.reserved && Date.parse(release.expires_at) > Date.now();
  return <section className="release-panel" aria-label="Release">
    <h2>Release this revision</h2>
    <dl>
      <dt>Base</dt><dd><code>{assertions.base_sha}</code></dd>
      <dt>Head</dt><dd><code>{assertions.head_sha}</code></dd>
    </dl>
    {!release.current && <p>Historical snapshot. Select the current revision to deploy.</p>}
    {release.current && !release.eligible && <p>This PR is outside the registered executable branch policy.</p>}
    <div className="release-buttons">
      {release.current && release.eligible && !release.reserved &&
        <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
          const result = await actions.post(`/reviews/${review.id}/preview`, assertions);
          await preview.inspect(result.deployment_id);
          await refresh();
        })}>Deploy preview</button>}
      <Link href="/releases">View environments</Link>
    </div>
    <Operation operation={operation} />
    {ready && release.current && session.reviewer && review.status === "approved" && !release.approval && (
      approvalPrompt ? <div className="release-operation">
        <p>Approve <code>{assertions.head_sha}</code> with digest <code>{operation.digest}</code> for staging.</p>
        <div className="release-buttons">
          <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
            await actions.post(`/deployments/${operation.id}/approval`, { ...assertions, digest: operation.digest });
            setApprovalPrompt(false);
            await refresh();
          })}>Confirm release approval</button>
          <button className="secondary-button" onClick={() => setApprovalPrompt(false)}>Cancel</button>
        </div>
      </div> : <button className="secondary-button" onClick={() => setApprovalPrompt(true)}>Approve for staging</button>
    )}
    {ready && release.current && release.approval && !activeStates.has(promotion.operation?.status) &&
      <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
        const result = await actions.post(`/approvals/${release.approval.id}/promote`);
        setPromotionId(result.deployment_id);
        await promotion.inspect(result.deployment_id);
      })}>Promote to staging</button>}
    {promotionId && <Operation operation={promotion.operation} />}
    {(actions.error || preview.error || promotion.error) && <p role="alert">{actions.error || preview.error || promotion.error}</p>}
  </section>;
}

export function DemoReleases({ projectId, onReview }) {
  const actions = useActions();
  return <section className="release-panel">
    <h2>Local release fixtures</h2>
    <div className="release-buttons">
      {[["baseline", "Baseline"], ["update", "Updated release"], ["staging-failure", "Staging health failure"]].map(([variant, label]) =>
        <button className="secondary-button" key={variant} disabled={actions.busy} onClick={() => actions.act(async () => {
          const result = await request(`/projects/${projectId}/demo-review?variant=${variant}`, { method: "POST" });
          await onReview(result.review_id);
        })}>{label}</button>)}
    </div>
    {actions.error && <p role="alert">{actions.error}</p>}
  </section>;
}

export function Environments({ config, session }) {
  const [targets, setTargets] = useState(null);
  const [history, setHistory] = useState({ items: [], next_offset: null });
  const [restore, setRestore] = useState(null);
  const [error, setError] = useState("");
  const { operation, inspect } = useOperation();
  const actions = useActions();
  const root = `/projects/${config.project_id}`;
  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try {
      const next = await request(`${root}/environments`);
      setTargets(next);
      setError("");
    } catch (failure) {
      setError(message(failure));
    }
  }, [root]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  }, [refresh]);

  const latest = targets?.items.map((target) => `${target.latest?.id}:${target.latest?.status}`).join();
  const staging = targets?.items.find((target) => target.name === "staging");
  const restoreChanged = restore && (Boolean(staging?.active_id) ||
    staging?.live?.id !== restore.liveId || staging?.restore_target?.id !== restore.release.id);
  useEffect(() => {
    let cancelled = false;
    request(`${root}/deployments`).then((next) => {
      if (!cancelled) setHistory(next);
    }, (failure) => { if (!cancelled) setError(message(failure)); });
    return () => { cancelled = true; };
  }, [root, latest]);

  return <section className="release-panel">
    <h1>Environments</h1>
    {targets && <p>{targets.worker_online ? "Worker online" : "Worker offline · requests stay queued"}
      {targets.worker_seen && ` · Last heartbeat ${new Date(targets.worker_seen).toLocaleTimeString()}`}</p>}
    <div className="release-targets">
      {targets?.items.map((target) => <article className="release-operation" key={target.name}>
        <h2>{statusLabel(target.name)}</h2>
        <a href={target.url} target="_blank" rel="noreferrer">Open {target.name}</a>
        <p>Last verified live revision <code>{target.live?.head_sha || "None"}</code></p>
        {target.live?.digest && <p><code>{target.live.digest}</code></p>}
        <p>Latest attempt {target.latest ? `${target.latest.action} · ${statusLabel(target.latest.status)}` : "None"}</p>
        {target.owner_review_id && <Link href={`/?review=${target.owner_review_id}`}>Open assigned PR review</Link>}
        {target.expires_at && <p>Preview expires {new Date(target.expires_at).toLocaleString()}</p>}
        {target.name === "staging" && session.reviewer && (restore ? (
          <section aria-label="Confirm staging restore">
            <h3>Restore this release to staging</h3>
            <dl>
              <dt>Revision</dt><dd><code>{restore.release.head_sha}</code></dd>
              <dt>Image digest</dt><dd><code>{restore.release.digest}</code></dd>
            </dl>
            {restoreChanged && <p role="status">Staging changed. Cancel and review the current restore target.</p>}
            <div className="release-buttons">
              <button className="secondary-button" disabled={actions.busy || restoreChanged} onClick={() => actions.act(async () => {
                const next = await actions.post(`${root}/staging/restore`, {
                  live_deployment_id: restore.liveId, restore_deployment_id: restore.release.id,
                });
                setRestore(null);
                await inspect(next.deployment_id);
                await refresh();
              })}>Confirm restore</button>
              <button className="secondary-button" disabled={actions.busy} onClick={() => setRestore(null)}>Cancel</button>
            </div>
          </section>
        ) : target.restore_target && target.live && !target.active_id && (
          <button className="secondary-button" onClick={() => setRestore({
            liveId: target.live.id, release: target.restore_target,
          })}>Restore previous release</button>
        ))}
      </article>)}
    </div>
    <h2>Deployment history</h2>
    <ul className="release-history">{history.items.map((item) => <li key={item.id}>
      <button className="secondary-button" onClick={() => void inspect(item.id)}>
        {item.environment} · {item.action} · {statusLabel(item.status)} · {item.head_sha.slice(0, 7)}
      </button>
    </li>)}</ul>
    {history.next_offset !== null && <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
      const next = await request(`${root}/deployments?offset=${history.next_offset}`);
      setHistory({ ...next, items: [...history.items, ...next.items] });
    })}>Load earlier deployments</button>}
    <Operation operation={operation} />
    {(error || actions.error) && <p role="alert">{error || actions.error}</p>}
  </section>;
}

export function useDashboardSession() {
  const [session, setSession] = useState(null);
  const [config, setConfig] = useState(null);
  const refresh = useCallback(async () => {
    const next = await api.releaseConfig().catch(() => null);
    setConfig(next);
    const identity = next?.enabled ? await api.session().catch(() => null) : null;
    setSession(identity);
    return identity;
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  return { config, session, refresh };
}
