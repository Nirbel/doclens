"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import { applyLang, savedLang, useStore, useT } from "@/lib/store";

export default function LoginPage() {
  const t = useT();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [guestOn, setGuestOn] = useState(false);

  useEffect(() => {
    const lang = savedLang();
    useStore.setState({ lang });
    applyLang(lang);
    // Someone who is already signed in, or a server with no account set, goes straight in.
    void api.me().then(
      () => router.replace("/"),
      () => undefined,
    );
    void api.health().then(
      (health) => setGuestOn(health.guest === "on"),
      () => undefined,
    );
  }, [router]);

  const enterAsGuest = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.guest();
      router.replace("/");
    } catch {
      setError(t("serverUnreachable"));
      setBusy(false);
    }
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.login(email, password);
      router.replace("/");
    } catch (failure) {
      if (failure instanceof ApiError) {
        setError(
          failure.status === 429
            ? t("tooMany", { n: failure.retryAfter ?? 60 })
            : failure.status === 401
              ? t("wrongCreds")
              : failure.message,
        );
      } else {
        setError(t("serverUnreachable"));
      }
      setBusy(false);
    }
  };

  return (
    <main className="grid min-h-dvh place-items-center px-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm space-y-5 rounded-2xl border bg-card p-8"
      >
        <div className="space-y-1 text-center">
          <span className="mx-auto grid size-10 place-items-center rounded-lg bg-primary font-semibold text-primary-foreground">
            D
          </span>
          <h1 className="pt-2 text-xl font-semibold">{t("signInTitle")}</h1>
        </div>
        <label className="block space-y-1.5 text-sm">
          {t("email")}
          <Input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            dir="ltr"
          />
        </label>
        <label className="block space-y-1.5 text-sm">
          {t("password")}
          <Input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            dir="ltr"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <Button type="submit" size="lg" className="w-full" disabled={busy}>
          {busy ? t("signingIn") : t("signIn")}
        </Button>
        {guestOn && (
          <div className="space-y-2 border-t pt-4 text-center">
            <Button
              type="button"
              variant="outline"
              size="lg"
              className="w-full"
              disabled={busy}
              onClick={() => void enterAsGuest()}
            >
              {t("tryGuest")}
            </Button>
            <p className="text-sm text-muted-foreground">{t("guestHint")}</p>
          </div>
        )}
      </form>
    </main>
  );
}
