export const API_URL = "/api/v1";
let csrf;
export const sessionExpiredEvent = "dockproof:session-expired";

export async function request(path, options) {
    const response = await fetch(`${API_URL}${path}`, {
        ...options,
        headers: { "Content-Type": "application/json", ...(csrf && { "X-CSRF-Token": csrf }), ...options?.headers },
        cache: "no-store",
    });
    if (!response.ok) {
        if (response.status === 401 && path !== "/auth/session") {
            csrf = undefined;
            window.dispatchEvent(new Event(sessionExpiredEvent));
        }
        const body = await response.json().catch(() => ({ detail: "Request failed" }));
        const code = typeof body.detail === "object" ? body.detail?.code : null;
        const error = new Error(code?.replaceAll("_", " ") ||
            (typeof body.detail === "string" ? body.detail : `Request failed (${response.status})`));
        error.code = code;
        error.status = response.status;
        throw error;
    }
    return response.json();
}
export const api = {
    releaseConfig: () => request("/release-config"),
    systemStatus: (signal) => request("/system/status", { signal }),
    session: async () => {
        csrf = undefined;
        const session = await request("/auth/session");
        csrf = session.csrf;
        return session;
    },
    logout: () => fetch(`${API_URL}/auth/logout`, { method: "POST", headers: { "X-CSRF-Token": csrf || "" } }),
    listReviews: ({ q = "", offset = 0, limit = 50 } = {}) =>
        request(`/reviews?${new URLSearchParams({ q, offset, limit })}`),
    getReview: (id) => request(`/reviews/${encodeURIComponent(id)}`),
    getRelease: (id) => request(`/reviews/${encodeURIComponent(id)}/release`),
    createDemo: (scenario) => request("/reviews/demo", { method: "POST", body: JSON.stringify({ scenario }) }),
    decide: (reviewId, decision, note = "") => request(`/reviews/${reviewId}/decision`, {
        method: "POST",
        body: JSON.stringify({ decision, reviewer: "dashboard-reviewer", note }),
    }),
    rerun: (reviewId) => request(`/reviews/${reviewId}/rerun`, { method: "POST" }),
    createCodingJob: (prompt, repositoryPath) => request("/coding/jobs", {
        method: "POST",
        body: JSON.stringify({ prompt, repository_path: repositoryPath }),
    }),
    getCodingJob: (jobId) => request(`/coding/jobs/${jobId}`),
    decideCodingJob: (jobId, approvedPaths, commitMessage, push = false) => request(`/coding/jobs/${jobId}/decision`, {
        method: "POST",
        body: JSON.stringify({ approved_paths: approvedPaths, commit_message: commitMessage, push }),
    }),
    getPolicies: () => request("/system/policies"),
};
