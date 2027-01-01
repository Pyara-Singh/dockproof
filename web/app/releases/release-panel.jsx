"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, request, sessionExpiredEvent } from "@/lib/api";

const activeStates = new Set(["queued", "building", "validating", "deploying", "verifying", "reconciling"]);

const labels = {
  preview_busy: "Another request holds the shared preview. Check Environments for its owner.",
  preview_expired: "The preview expired. Request a new preview before approving it.",
  revision_changed: "The PR revision or eligibility changed. Open the current review.",
  required_ci_failed: "A required CI check did not pass. Review its GitHub logs.",
  required_ci_missing: "GitHub has no required check for this commit yet.",
  required_ci_pending: "Required CI is still running on this commit.",
  required_ci_ambiguous: "More than one GitHub check uses a required name.",
  required_ci_unconfigured: "An operator needs to configure required CI.",
  github_ci_unavailable: "GitHub CI could not be verified. Try again.",
  preview_verification_unavailable: "The worker could not verify the live preview. Try again when it is online.",
  digest_already_staged: "Staging is already serving this image digest.",
  preview_unverified: "The active preview could not be verified.",
  github_revision_unavailable: "GitHub could not confirm the current PR. Try again.",
  staging_busy: "Staging already has an operation in progress.",
  render_update_failed: "Render could not bring the staging deployment online.",
  staging_version_changed: "Staging changed. Review the current release before restoring.",
  restore_target_changed: "The previous release changed. Review the new restore target.",
};

function message(error) {
  return labels[error.code] || error.message;
}

function statusLabel(state) {
  return state?.replaceAll("_", " ") || "Unassigned";
}

export function releaseVerdict(release, reviewer = false) {
  if (release.lifecycle === "closed") return ["PR closed", "Reopen the pull request to release a revision."];
  if (release.lifecycle === "merged") return ["PR merged", "This pull request is part of the release history."];
  if (release.lifecycle === "draft") return ["Draft PR", "Mark the pull request ready for review."];
  if (!release.current) return ["Superseded revision", "Open the current revision from the review queue."];
  if (!release.eligible) return ["Ineligible PR", "Use an allowed branch in the connected repository."];
  if (release.promotion_status === "succeeded") return ["Promotion verified", "This revision was verified in staging. See Environments for the current deployment."];
  if (activeStates.has(release.promotion_status)) return ["Promoting", "Verifying staging against the approved digest."];
  if (release.promotion_status === "failed" || release.promotion_status === "superseded") {
    const title = release.promotion_status === "failed" ? "Staging promotion failed" : "Staging promotion stopped";
    return [title, labels[release.promotion_error] || "See the staging deployment timeline for details."];
  }
  if (release.ci?.state !== "passed") return [
    release.ci?.state === "failed" ? "Blocked by CI" : "Waiting for required CI",
    labels[release.ci?.state === "unavailable" ? "github_ci_unavailable" : `required_ci_${release.ci?.state}`] ||
      "GitHub CI evidence is required for this commit.",
  ];
  const ready = release.preview_ready && Date.parse(release.expires_at) > Date.now();
  if (!ready && activeStates.has(release.preview_status)) {
    return ["Verifying preview", "DockProof is building or verifying this commit in Render."];
  }
  if (!ready && release.preview_slot?.busy && !release.reserved) {
    return ["Preview slot occupied", "Wait for the shared preview to become available."];
  }
  if (!ready) return ["Preview required", release.reserved
    ? "Wait for the preview to verify, or inspect the deployment below."
    : "Deploy this commit to the shared preview."];
  if (!release.approval) return ["Approval required", reviewer
    ? "Open the verified preview and approve its exact image digest."
    : "A release reviewer must approve the verified image digest."];
  return ["Ready for staging", "Promote the approved image digest."];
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

export function SignIn({ config, onSignIn, returnTo = "/" }) {
  const actions = useActions();
  return <section className="release-panel">
    <h2>Release dashboard</h2>
    {config.oauth && <a className="secondary-button" href={`/api/v1/auth/login?return_to=${encodeURIComponent(returnTo)}`}>Sign in with GitHub</a>}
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
  const [step, setStep] = useState(0);
  const states = [
    ["Required CI passed", "GitHub Actions passed for the candidate commit.", "Deploy preview"],
    ["Preview verified", "The preview serves commit 29bb120 from image digest sha256:82c1…7a04.", "Approve this digest"],
    ["Digest approved", "The preview image is eligible for staging.", "Promote to staging"],
    ["Staging verified", "Staging now serves commit 29bb120 from the approved image.", "Restore previous release"],
    ["Previous release restored", "Staging is serving the baseline commit 71ead30 again.", "Restart demo"],
  ];
  const [title, description, action] = states[step];
  return <section className="release-panel" aria-label="Interactive release demo">
    <h2>Try a release</h2>
    <p>Simulation. Your actions stay in this browser.</p>
    <div className="release-verdict" role="status">
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
    <div className="release-buttons">
      <button className="secondary-button" onClick={() => setStep((step + 1) % states.length)}>{action}</button>
      <a href="https://github.com/Pyara-Singh/dockproof/blob/main/docs/hosted-demo-evidence.md">View hosted release evidence</a>
    </div>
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
        <time dateTime={event.at}>{new Date(event.at).toLocaleString()}</time>{" "}
        <strong>{statusLabel(event.kind)}</strong> · {event.actor ? `GitHub user ${event.actor}` : "Release worker"}
        {event.detail.status && ` · ${statusLabel(event.detail.status)}`}
        {(event.detail.reason || event.detail.error) && ` · ${statusLabel(event.detail.reason || event.detail.error)}`}
        {event.detail.digest && <div>Image <code>{event.detail.digest}</code></div>}
        {event.detail.preview_id && <div>Preview <code>{event.detail.preview_id}</code></div>}
        {event.detail.fallback_verified === true && <div>Previous staging image verified</div>}
        {event.detail.fallback_verified === false && <div>Previous staging image could not be verified</div>}
        {event.detail.ci && <div>
          CI {statusLabel(event.detail.ci.state)} · <code>{event.detail.ci.head_sha}</code>
          <ul>{event.detail.ci.checks?.map((check) => <li key={check.name}>
            {check.url ? <a href={check.url} target="_blank" rel="noreferrer">{check.name}</a> : check.name}
            {" · "}{statusLabel(check.state)}
          </li>)}</ul>
        </div>}
      </li>)}</ol>
    </details>}
  </div>;
}

export function ReviewRelease({ review, session, refreshRevision }) {
  const [release, setRelease] = useState(null);
  const [approvalPrompt, setApprovalPrompt] = useState(null);
  const [refreshError, setRefreshError] = useState("");
  const preview = useOperation();
  const promotion = useOperation();
  const actions = useActions();
  const refresh = useCallback(async () => {
    const next = await api.getRelease(review.id);
    setRelease(next);
    setRefreshError("");
    return next;
  }, [review.id]);
  useEffect(() => {
    const poll = async () => {
      if (document.hidden) return;
      try {
        await refresh();
      } catch (failure) {
        setRefreshError(message(failure));
      }
    };
    void poll();
    const timer = setInterval(poll, 15000);
    return () => clearInterval(timer);
  }, [refresh]);
  useEffect(() => {
    if (release?.preview_id) void preview.inspect(release.preview_id);
  }, [release?.preview_id, release?.reserved, preview.inspect]);
  useEffect(() => {
    if (release?.promotion_id) void promotion.inspect(release.promotion_id);
  }, [release?.promotion_id, promotion.inspect]);
  if (!release) return <section className="release-panel">
    <h2>Release gate</h2>
    <p role="status">{refreshError || "Loading release evidence…"}</p>
  </section>;
  if (release.legacy) return null;
  const assertions = { base_sha: release.base_sha, head_sha: release.head_sha };
  const operation = release.preview_id === preview.operation?.id ? preview.operation : null;
  const current = release.current && release.eligible;
  const ready = current && release.preview_ready && operation?.status === "ready" &&
    operation.head_sha === assertions.head_sha && Date.parse(release.expires_at) > Date.now();
  const ci = release.ci;
  const approved = ready && release.approval?.digest === operation.digest &&
    release.approval.head_sha === operation.head_sha;
  const canApprove = ready && ci?.state === "passed" && !refreshError && session.reviewer;
  const promotionOperation = release.promotion_id === promotion.operation?.id ? promotion.operation : null;
  const promotionStatus = promotionOperation?.status ?? release.promotion_status;
  const promotionError = promotionOperation ? promotionOperation.error?.code : release.promotion_error;
  const verdict = refreshError ? ["Evidence unavailable", "Retry when the release API is reachable."] :
    releaseVerdict({
      ...release,
      approval: approved ? release.approval : null,
      preview_ready: ready,
      preview_status: operation?.status || release.preview_status,
      promotion_status: promotionStatus,
      promotion_error: promotionError,
    }, session.reviewer);
  return <section className="release-panel" aria-label="Release gate">
    <h2>Release gate</h2>
    <div className="release-verdict" role="status">
      <strong>{verdict[0]}</strong>
      <p>{verdict[1]}</p>
    </div>
    <dl>
      <dt>Commit</dt><dd><code>{assertions.head_sha}</code></dd>
      <dt>Required CI</dt><dd>{ci ? statusLabel(ci.state) : "Unavailable for this revision"}{ci?.simulated && " · simulated"}</dd>
      <dt>Preview</dt><dd>{ready ? "Verified" : operation ? statusLabel(operation.status) : "Required"}</dd>
      <dt>Digest approval</dt><dd>{approved ? "Recorded for this digest" : release.approval
        ? "Recorded for a previous preview" : "Required"}</dd>
    </dl>
    {ci?.checks?.length > 0 && <ul className="release-checks" aria-label="Required check results">
      {ci.checks.map((check) => <li key={check.name}>
        {check.url ? <a href={check.url} target="_blank" rel="noreferrer">{check.name}</a> : check.name}
        {" · "}{statusLabel(check.state)}
      </li>)}
    </ul>}
    <div className="release-buttons">
      {current && !release.reserved &&
        <button className="secondary-button" disabled={actions.busy || release.preview_slot?.busy} onClick={() => actions.act(async () => {
          const result = await actions.post(`/reviews/${review.id}/preview`, assertions);
          await preview.inspect(result.deployment_id);
          await refresh();
        })}>Deploy preview</button>}
      {refreshRevision && <button className="secondary-button" onClick={refreshRevision}>Refresh PR from GitHub</button>}
      <Link href="/releases">View environments</Link>
    </div>
    {release.preview_slot?.busy && !release.reserved && <p>
      {release.preview_slot.owner_pr ? <>Preview reserved by <Link href={`/?review=${release.preview_slot.owner_review_id}`}>PR #{release.preview_slot.owner_pr}</Link></> : "Preview is being reset"}
      {release.preview_slot.expires_at && <> · <Expiration date={release.preview_slot.expires_at} /></>}
    </p>}
    <Operation operation={operation} />
    {canApprove && !approved && (approvalPrompt === operation.id ? <div className="release-operation">
      <p>Approve digest <code>{operation.digest}</code> for staging.</p>
      <div className="release-buttons">
        <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
          await actions.post(`/deployments/${operation.id}/approval`, { ...assertions, digest: operation.digest });
          setApprovalPrompt(null);
          await refresh();
        })}>Confirm release approval</button>
        <button className="secondary-button" onClick={() => setApprovalPrompt(null)}>Cancel</button>
      </div>
    </div> : <button className="secondary-button" onClick={() => setApprovalPrompt(operation.id)}>Approve for staging</button>)}
    {canApprove && approved && promotionStatus !== "succeeded" && !activeStates.has(promotionStatus) &&
      <button className="secondary-button" disabled={actions.busy} onClick={() => actions.act(async () => {
        await actions.post(`/approvals/${release.approval.id}/promote`);
        await refresh();
      })}>{promotionStatus === "failed" || promotionStatus === "superseded"
        ? "Retry staging promotion" : "Promote to staging"}</button>}
    <Operation operation={promotionOperation} />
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
  useEffect(() => {
    const clear = () => setSession(null);
    window.addEventListener(sessionExpiredEvent, clear);
    void refresh();
    return () => window.removeEventListener(sessionExpiredEvent, clear);
  }, [refresh]);
  useEffect(() => {
    if (!session?.expires_at) return;
    const expires = Date.parse(session.expires_at);
    const expire = () => {
      if (Date.now() >= expires) setSession(null);
    };
    const timeout = setTimeout(expire, Math.max(0, expires - Date.now()));
    document.addEventListener("visibilitychange", expire);
    return () => {
      clearTimeout(timeout);
      document.removeEventListener("visibilitychange", expire);
    };
  }, [session?.expires_at]);
  return { config, session, refresh };
}
