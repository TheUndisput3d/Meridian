import { Bot, Brain, Plus, Trash2, User, Users } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { PageHeader } from "@/features/google/page-header";
import { ApiError } from "@/lib/api/client";
import {
  type Fact,
  type Person,
  type Profile,
  useAddFact,
  useAddPerson,
  useDeleteFact,
  useDeletePerson,
  useMemory,
  useSaveProfile,
} from "./api";

const ZONES: string[] = (() => {
  try {
    return Intl.supportedValuesOf("timeZone");
  } catch {
    return [];
  }
})();

function failed(error: unknown) {
  toast.error(error instanceof ApiError ? (error.detail ?? error.title) : "Something went wrong");
}

function Section({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon: typeof User;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded-xl border bg-surface" aria-label={title}>
      <header className="flex items-start gap-3 border-b px-5 py-4">
        <span className="grid size-8 shrink-0 place-items-center rounded-md bg-primary-soft text-primary">
          <Icon className="size-4" />
        </span>
        <div>
          <h2 className="text-sm font-semibold">{title}</h2>
          <p className="text-xs text-muted-foreground">{description}</p>
        </div>
      </header>
      {children}
    </section>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

function ProfileForm({ profile }: { profile: Profile }) {
  const [draft, setDraft] = useState(profile);
  const save = useSaveProfile();
  useEffect(() => setDraft(profile), [profile]);
  const dirty = (Object.keys(profile) as (keyof Profile)[]).some((k) => draft[k] !== profile[k]);
  const set = (k: keyof Profile) => (e: { target: { value: string } }) =>
    setDraft((d) => ({ ...d, [k]: k === "meeting_minutes" ? Number(e.target.value) : e.target.value }));

  function submit(event: FormEvent) {
    event.preventDefault();
    const changes = Object.fromEntries(
      (Object.keys(profile) as (keyof Profile)[])
        .filter((k) => draft[k] !== profile[k])
        .map((k) => [k, draft[k]]),
    );
    save.mutate(changes, { onSuccess: () => toast.success("Profile saved"), onError: failed });
  }

  return (
    <form onSubmit={submit} className="grid gap-4 p-5 sm:grid-cols-2">
      <Field label="Name">{(id) => <Input id={id} value={draft.name} onChange={set("name")} />}</Field>
      <Field label="Timezone" hint="Empty uses the server default.">
        {(id) => (
          <>
            <Input
              id={id}
              list={`${id}-zones`}
              value={draft.timezone}
              onChange={set("timezone")}
              placeholder="Europe/London"
            />
            <datalist id={`${id}-zones`}>
              {ZONES.map((z) => (
                <option key={z} value={z} />
              ))}
            </datalist>
          </>
        )}
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Work starts">
          {(id) => <Input id={id} type="time" value={draft.working_start} onChange={set("working_start")} />}
        </Field>
        <Field label="Work ends">
          {(id) => <Input id={id} type="time" value={draft.working_end} onChange={set("working_end")} />}
        </Field>
      </div>
      <Field label="Default meeting length (minutes)">
        {(id) => (
          <Input
            id={id}
            type="number"
            min={5}
            max={480}
            step={5}
            value={draft.meeting_minutes}
            onChange={set("meeting_minutes")}
          />
        )}
      </Field>
      <div className="sm:col-span-2">
        <Field label="Email signature" hint="How agents sign emails they draft for you.">
          {(id) => <Input id={id} value={draft.signature} onChange={set("signature")} placeholder="Alex" />}
        </Field>
      </div>
      <div className="flex justify-end gap-2 sm:col-span-2">
        <Button type="button" variant="ghost" disabled={!dirty} onClick={() => setDraft(profile)}>
          Reset
        </Button>
        <Button type="submit" disabled={!dirty || save.isPending}>
          {save.isPending && <Spinner />} Save profile
        </Button>
      </div>
    </form>
  );
}

function PeopleList({ people }: { people: Person[] }) {
  const add = useAddPerson();
  const remove = useDeletePerson();
  const [draft, setDraft] = useState({ alias: "", name: "", email: "" });

  function submit(event: FormEvent) {
    event.preventDefault();
    add.mutate(draft, { onSuccess: () => setDraft({ alias: "", name: "", email: "" }), onError: failed });
  }

  return (
    <>
      {people.length > 0 && (
        <ul className="divide-y">
          {people.map((p) => (
            <li key={p.id} className="flex items-center gap-3 px-5 py-2.5 text-sm">
              <span className="font-medium">“{p.alias}”</span>
              <span className="text-muted-foreground">→</span>
              <span className="min-w-0 flex-1 truncate">
                {p.name && <span>{p.name} </span>}
                <span className="text-muted-foreground">&lt;{p.email}&gt;</span>
              </span>
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Forget ${p.alias}`}
                onClick={() => remove.mutate(p.id, { onError: failed })}
              >
                <Trash2 className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={submit} className="grid gap-2 border-t p-4 sm:grid-cols-[1fr_1fr_1.4fr_auto]">
        <Input
          aria-label="What you call them"
          placeholder="my landlord"
          value={draft.alias}
          onChange={(e) => setDraft({ ...draft, alias: e.target.value })}
          required
        />
        <Input
          aria-label="Their name"
          placeholder="Tom Hale"
          value={draft.name}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        />
        <Input
          aria-label="Their email"
          type="email"
          placeholder="tom@example.com"
          value={draft.email}
          onChange={(e) => setDraft({ ...draft, email: e.target.value })}
          required
        />
        <Button type="submit" variant="secondary" disabled={add.isPending}>
          <Plus className="size-4" /> Add
        </Button>
      </form>
    </>
  );
}

function FactList({ facts }: { facts: Fact[] }) {
  const add = useAddFact();
  const remove = useDeleteFact();
  const [text, setText] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    add.mutate(text, { onSuccess: () => setText(""), onError: failed });
  }

  return (
    <>
      {facts.length > 0 && (
        <ul className="divide-y">
          {facts.map((f) => (
            <li key={f.id} className="flex items-center gap-3 px-5 py-2.5 text-sm">
              <span className="min-w-0 flex-1">{f.text}</span>
              <span
                className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground"
                title={f.source === "agent" ? "Saved by an agent when you asked it to" : "Added by you"}
              >
                {f.source === "agent" ? <Bot className="size-3" /> : <User className="size-3" />}
                {f.source === "agent" ? "Agent" : "You"}
              </span>
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Forget: ${f.text}`}
                onClick={() => remove.mutate(f.id, { onError: failed })}
              >
                <Trash2 className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={submit} className="flex gap-2 border-t p-4">
        <Input
          aria-label="New fact"
          placeholder="I don't take meetings on Fridays."
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={500}
          required
        />
        <Button type="submit" variant="secondary" disabled={add.isPending}>
          <Plus className="size-4" /> Remember
        </Button>
      </form>
    </>
  );
}

export function MemoryPage() {
  const memory = useMemory();
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Memory"
        description="What Meridian knows about you. Agents read it before every task; change anything here."
      />
      <div className="flex-1 overflow-y-auto">
        {memory.isPending ? (
          <div className="grid place-items-center py-16">
            <Spinner />
          </div>
        ) : memory.isError ? (
          <p className="p-6 text-sm text-danger">Couldn't load memory.</p>
        ) : (
          <div className="mx-auto grid max-w-3xl gap-6 p-6">
            <Section icon={User} title="Profile" description="Used for times, scheduling and signing emails.">
              <ProfileForm profile={memory.data.profile} />
            </Section>
            <Section
              icon={Users}
              title="People"
              description="What you call someone, so “email my landlord” goes to the right address."
            >
              <PeopleList people={memory.data.people} />
            </Section>
            <Section
              icon={Brain}
              title="Facts and preferences"
              description="Say “remember …” in chat, or add them here. Never store passwords or codes."
            >
              <FactList facts={memory.data.facts} />
            </Section>
          </div>
        )}
      </div>
    </div>
  );
}
