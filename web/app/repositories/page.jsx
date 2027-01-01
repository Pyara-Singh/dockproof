"use client";

import Link from "next/link";
import { ArrowUpRight, FolderGit2, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { releaseVerdict, SignIn, useDashboardSession } from "../releases/release-panel";

export default function RepositoriesPage() {
    const { config, session, refresh } = useDashboardSession();
    const [repositories, setRepositories] = useState([]);
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(true);
    const canRead = Boolean(config && (!config.hosted || session));

    useEffect(() => {
        if (!canRead) {
            setRepositories([]);
            setError("");
            return;
        }
        let stale = false;
        async function load() {
            try {
                const { items } = await api.listReviews({ limit: 100 });
                const latestByRepository = new Map();
                for (const review of items) {
                    const name = review.pull_request.repository;
                    if (!latestByRepository.has(name)) latestByRepository.set(name, review);
                }
                const rows = await Promise.all([...latestByRepository].map(async ([name, latest]) => {
                    let status = latest.status.replaceAll("_", " ");
                    if (latest.managed) {
                        const release = await api.getRelease(latest.id);
                        status = releaseVerdict(release, session?.reviewer)[0];
                    }
                    return { name, latest, status };
                }));
                if (!stale) {
                    setRepositories(rows);
                    setError("");
                }
            } catch (reason) {
                if (!stale && reason.status !== 401) setError(reason.message);
            } finally {
                if (!stale) setLoading(false);
            }
        }
        setLoading(true);
        void load();
        const timer = setInterval(() => { if (!document.hidden) void load(); }, 15000);
        return () => { stale = true; clearInterval(timer); };
    }, [canRead, session?.reviewer]);

    return <main className="utility-page">
      <header className="utility-header">
        <div><p className="eyebrow">Workspace</p><h1>Repositories</h1></div>
        <nav className="utility-nav">
          <Link href="/">Review queue</Link>
          {config?.hosted === false && <Link href="/coding">Coding agent</Link>}
          <Link href="/policies">Policies</Link>
        </nav>
      </header>
      {config?.hosted && !session ? <SignIn config={config} onSignIn={refresh} returnTo="/repositories" />
        : error ? <p role="alert" className="coding-error">{error}</p>
        : loading ? <p className="utility-empty"><LoaderCircle className="spin" /> Loading repositories…</p>
        : canRead && !repositories.length ? <p className="utility-empty">No pull-request reviews have been received yet.</p>
        : canRead && <section className="repository-grid">
          {repositories.map(({ name, latest, status }) => <article className="repository-card" key={name}>
            <FolderGit2 /><div><h2>{name}</h2><p>PR #{latest.pull_request.number} · {status}</p>
              <Link href={`/?review=${latest.id}`}>Open latest review <ArrowUpRight /></Link>
            </div>
          </article>)}
        </section>}
    </main>;
}
