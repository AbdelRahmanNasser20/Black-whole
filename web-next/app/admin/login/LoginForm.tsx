"use client";

/**
 * One login for the admin: the site's ADMIN_PASSWORD (+ TOTP once per device).
 * Posts to the Python site's /api/auth/login (same origin through the
 * rewrite), which sets the bw_session cookie on this origin.
 */
import * as React from "react";
import { useSearchParams } from "next/navigation";

import { safeNext } from "@/lib/paths";

type Status = { auth_enabled: boolean; authenticated: boolean; totp_enabled: boolean };

export default function LoginForm() {
  const params = useSearchParams();
  const next = safeNext(params?.get("next"));
  const [password, setPassword] = React.useState("");
  const [totp, setTotp] = React.useState("");
  const [needTotp, setNeedTotp] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    fetch("/api/auth/status", { credentials: "include" })
      .then((r) => (r.ok ? (r.json() as Promise<Status>) : null))
      .then((s) => {
        if (s?.authenticated) window.location.replace(next);
      })
      .catch(() => setError("The site is not answering. Try again."));
  }, [next]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "include",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(needTotp ? { password, totp_code: totp } : { password }),
      });
      const body = await res.json().catch(() => ({}));
      if (res.ok && body.ok) {
        window.location.assign(next);
        return;
      }
      if (res.ok && body.totp_required) {
        setNeedTotp(true);
        return;
      }
      const detail = typeof body.detail === "string" ? body.detail : "";
      setError(
        detail === "bad_totp"
          ? "Wrong code."
          : detail === "auth_disabled"
            ? "Sign-in is off on this site (ADMIN_PASSWORD is not set)."
            : "Wrong password."
      );
    } catch {
      setError("The site is not answering. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-full items-center justify-center p-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm space-y-4 rounded-lg border bg-card p-6 shadow-sm"
      >
        <h1 className="text-lg font-semibold">Black Whole admin</h1>
        <label className="block space-y-1 text-sm">
          <span className="text-muted-foreground">Password</span>
          <input
            type="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="h-9 w-full rounded-md border bg-background px-3"
          />
        </label>
        {needTotp && (
          <label className="block space-y-1 text-sm">
            <span className="text-muted-foreground">6-digit code</span>
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]{6}"
              required
              value={totp}
              onChange={(e) => setTotp(e.target.value)}
              className="h-9 w-full rounded-md border bg-background px-3"
            />
          </label>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        <button
          type="submit"
          disabled={busy}
          className="h-9 w-full rounded-md bg-primary text-sm font-medium text-primary-foreground disabled:opacity-60"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
