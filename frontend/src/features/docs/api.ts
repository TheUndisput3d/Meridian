import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

export interface DocumentInfo {
  id: string;
  title: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  status: "processing" | "ready" | "failed";
  error: string | null;
  pages: number;
  chunk_count: number;
  created_at: string;
  indexed_at: string | null;
}

export interface PassageInfo {
  id: string;
  ordinal: number;
  page: number;
  text: string;
}

export interface DocumentDetail extends DocumentInfo {
  passages: PassageInfo[];
}

export interface SearchHit {
  passage_id: string;
  document_id: string;
  title: string;
  page: number;
  text: string;
  score: number;
}

export const ACCEPT = ".pdf,.docx,.md,.markdown,.txt";
const keys = {
  list: ["documents"] as const,
  detail: (id: string) => ["documents", id] as const,
  search: (q: string) => ["documents", "search", q] as const,
};

export function useDocuments() {
  return useQuery({
    queryKey: keys.list,
    queryFn: () => api<DocumentInfo[]>("/api/documents"),
    // Poll while something is being indexed.
    refetchInterval: (query) => (query.state.data?.some((d) => d.status === "processing") ? 2_000 : false),
  });
}

export function useDocument(id: string | null) {
  return useQuery({
    queryKey: keys.detail(id ?? ""),
    queryFn: () => api<DocumentDetail>(`/api/documents/${id}`),
    enabled: id !== null,
  });
}

export function useSearch(q: string) {
  return useQuery({
    queryKey: keys.search(q),
    queryFn: () => api<SearchHit[]>(`/api/documents/search?q=${encodeURIComponent(q)}`),
    enabled: q.trim().length > 0,
    staleTime: 30_000,
  });
}

export function useUpload() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api<DocumentInfo & { duplicate: boolean }>("/api/documents", { method: "POST", body: form });
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.list }),
  });
}

export function useRemove() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(`/api/documents/${id}`, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.list }),
  });
}

export function useReindex() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<DocumentInfo>(`/api/documents/${id}/reindex`, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.list }),
  });
}

export function fileUrl(doc: { id: string; media_type: string }, page?: number) {
  const base = `/api/documents/${doc.id}/file`;
  return doc.media_type === "application/pdf" && page ? `${base}#page=${page}` : base;
}

export function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
