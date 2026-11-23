import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

export interface Profile {
  name: string;
  timezone: string;
  working_start: string;
  working_end: string;
  meeting_minutes: number;
  signature: string;
}

export interface Person {
  id: string;
  alias: string;
  name: string;
  email: string;
}

export interface Fact {
  id: string;
  text: string;
  source: "owner" | "agent";
}

export interface Memory {
  profile: Profile;
  people: Person[];
  facts: Fact[];
}

const key = ["memory"] as const;

export function useMemory() {
  return useQuery({ queryKey: key, queryFn: () => api<Memory>("/api/memory") });
}

function useMemoryMutation<V>(request: (vars: V) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: request, onSuccess: () => void qc.invalidateQueries({ queryKey: key }) });
}

export const useSaveProfile = () =>
  useMemoryMutation((changes: Partial<Profile>) =>
    api<Profile>("/api/memory/profile", { method: "PATCH", json: changes }),
  );
export const useAddFact = () =>
  useMemoryMutation((text: string) => api<Fact>("/api/memory/facts", { json: { text } }));
export const useDeleteFact = () =>
  useMemoryMutation((id: string) => api<void>(`/api/memory/facts/${id}`, { method: "DELETE" }));
export const useAddPerson = () =>
  useMemoryMutation((person: Omit<Person, "id">) => api<Person>("/api/memory/people", { json: person }));
export const useDeletePerson = () =>
  useMemoryMutation((id: string) => api<void>(`/api/memory/people/${id}`, { method: "DELETE" }));
