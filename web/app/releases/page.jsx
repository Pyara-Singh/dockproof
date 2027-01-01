"use client";

import Link from "next/link";
import { Environments, SignIn, useDashboardSession } from "./release-panel";

export default function ReleasesPage() {
  const { config, session, refresh } = useDashboardSession();
  return <main className="release-page">
    <Link href="/">Back to review queue</Link>
    {!config ? <p>Loading release settings…</p> : !config.enabled ? <p>Releases are disabled.</p>
      : session ? <Environments config={config} session={session} />
        : <SignIn config={config} onSignIn={refresh} returnTo="/releases" />}
  </main>;
}
