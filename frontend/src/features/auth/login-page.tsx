import { ArrowRight, Calendar, Lock, Mail, Sparkles } from "lucide-react";
import { type FormEvent, useState } from "react";
import { BrandMark } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { ApiError } from "@/lib/api/client";
import { useLogin, useSetup, useSetupStatus } from "./api";

const HIGHLIGHTS = [
  { icon: Mail, text: "Drafts and sends email from your Gmail, after you confirm" },
  { icon: Calendar, text: "Finds free time and books meetings with Meet links" },
  { icon: Sparkles, text: "A team of specialist agents, on Claude, OpenAI or open models" },
  { icon: Lock, text: "Self-hosted. Your mailbox never leaves your machine's control" },
];

function errorMessage(error: unknown): string | null {
  if (!error) return null;
  if (error instanceof ApiError) return error.detail ? `${error.title}. ${error.detail}` : error.title;
  return "Something went wrong. Is the server running?";
}

export function LoginPage() {
  const setup = useSetupStatus();
  const needsSetup = setup.data?.needs_setup ?? false;
  const login = useLogin();
  const createOwner = useSetup();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");

  const pending = login.isPending || createOwner.isPending;
  const error = errorMessage(needsSetup ? createOwner.error : login.error);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (needsSetup) createOwner.mutate({ email, password, display_name: name });
    else login.mutate({ email, password });
  }

  return (
    <div className="grid min-h-dvh lg:grid-cols-[1.1fr_1fr]">
      <aside className="relative hidden overflow-hidden border-r bg-surface lg:flex lg:flex-col lg:justify-between lg:p-12">
        <div
          aria-hidden
          className="pointer-events-none absolute -left-32 -top-32 size-[520px] rounded-full bg-primary/20 blur-3xl"
        />
        <div className="relative flex items-center gap-3">
          <BrandMark />
          <span className="text-lg font-semibold tracking-tight">Meridian</span>
        </div>
        <div className="relative max-w-md space-y-8">
          <h1 className="text-4xl font-semibold leading-tight tracking-tight">
            Your chief of staff,
            <br />
            <span className="text-muted-foreground">running on your own machine.</span>
          </h1>
          <ul className="space-y-4">
            {HIGHLIGHTS.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-start gap-3 text-sm text-muted-foreground">
                <span className="mt-0.5 grid size-7 place-items-center rounded-md bg-primary-soft text-primary">
                  <Icon className="size-4" />
                </span>
                <span className="pt-1">{text}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-muted-foreground">
          Nothing is sent without your one-click approval.
        </p>
      </aside>

      <main className="flex items-center justify-center p-6">
        <form onSubmit={onSubmit} className="w-full max-w-sm space-y-6 animate-rise" aria-busy={pending}>
          <div className="space-y-2">
            <BrandMark className="lg:hidden" />
            <h2 className="text-2xl font-semibold tracking-tight">
              {needsSetup ? "Create your account" : "Welcome back"}
            </h2>
            <p className="text-sm text-muted-foreground">
              {needsSetup
                ? "Meridian has a single owner. This account is yours."
                : "Sign in to continue to your assistant."}
            </p>
          </div>

          <div className="space-y-4">
            {needsSetup && (
              <div className="space-y-2">
                <Label htmlFor="name">Your name</Label>
                <Input
                  id="name"
                  autoComplete="name"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
            )}
            <div className="space-y-2">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete={needsSetup ? "new-password" : "current-password"}
                minLength={needsSetup ? 12 : undefined}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={Boolean(error)}
              />
              {needsSetup && <p className="text-xs text-muted-foreground">At least 12 characters.</p>}
            </div>
          </div>

          {error && (
            <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">
              {error}
            </p>
          )}

          <Button type="submit" size="lg" className="w-full" disabled={pending || setup.isLoading}>
            {pending ? <Spinner /> : null}
            {needsSetup ? "Create account" : "Sign in"}
            {!pending && <ArrowRight />}
          </Button>
        </form>
      </main>
    </div>
  );
}
