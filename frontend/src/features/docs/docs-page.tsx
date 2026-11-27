import {
  AlertCircle,
  BookOpen,
  ExternalLink,
  FileText,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { type DragEvent, useDeferredValue, useRef, useState } from "react";
import { toast } from "sonner";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { PageHeader } from "@/features/google/page-header";
import { ApiError } from "@/lib/api/client";
import { shortDate } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  ACCEPT,
  type DocumentInfo,
  fileUrl,
  formatSize,
  type SearchHit,
  useDocument,
  useDocuments,
  useReindex,
  useRemove,
  useSearch,
  useUpload,
} from "./api";

function failed(error: unknown) {
  toast.error(error instanceof ApiError ? (error.detail ?? error.title) : "Something went wrong");
}

function Status({ doc }: { doc: DocumentInfo }) {
  if (doc.status === "processing")
    return (
      <span className="inline-flex items-center gap-1 text-warning">
        <Spinner className="size-3" /> Indexing…
      </span>
    );
  if (doc.status === "failed")
    return (
      <span className="inline-flex items-center gap-1 text-danger" title={doc.error ?? ""}>
        <AlertCircle className="size-3" /> Failed
      </span>
    );
  return (
    <span>
      {doc.pages > 1 ? `${doc.pages} pages · ` : ""}
      {doc.chunk_count} passages
    </span>
  );
}

function DocumentRow({
  doc,
  selected,
  onSelect,
}: {
  doc: DocumentInfo;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-current={selected || undefined}
        className={cn(
          "flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-muted",
          selected && "bg-muted",
        )}
      >
        <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium">{doc.title}</span>
          <span className="flex flex-wrap gap-x-1.5 text-xs text-muted-foreground">
            <Status doc={doc} />
            <span>·</span>
            <span>{formatSize(doc.size_bytes)}</span>
          </span>
        </span>
      </button>
    </li>
  );
}

// Words too common to be worth highlighting (the search ignores them too).
const STOPWORDS = new Set(
  "a an and are as at be but by can do does for from had has have how i in is it its my of on or so than that the their them then there these they this to was we what when where which who why will with you your".split(
    " ",
  ),
);

/** Marks words that start with a query word ("end" marks "ending"), skipping stopwords. */
export function Highlighted({ text, query }: { text: string; query: string }) {
  const words = [
    ...new Set(
      query
        .toLowerCase()
        .split(/\W+/)
        .filter((w) => w.length > 1 && !STOPWORDS.has(w)),
    ),
  ];
  if (words.length === 0) return <>{text}</>;
  const escaped = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  // One capture group: matches land at the odd indices of the split.
  const parts = text.split(new RegExp(`\\b((?:${escaped.join("|")})\\w*)`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: parts of one static string
          <mark key={i} className="rounded-sm bg-primary-soft px-0.5 text-foreground">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

function Results({
  query,
  docs,
  onOpen,
}: {
  query: string;
  docs: DocumentInfo[];
  onOpen: (id: string) => void;
}) {
  const search = useSearch(query);
  if (search.isPending) return <Spinner className="m-6" />;
  if (search.isError) return <p className="p-6 text-sm text-danger">Search failed.</p>;
  if (search.data.length === 0)
    return <EmptyState icon={Search} title="No matching passages" description="Try other words." />;
  return (
    <ol className="divide-y" aria-label="Search results">
      {search.data.map((hit: SearchHit) => {
        const doc = docs.find((d) => d.id === hit.document_id);
        return (
          <li key={hit.passage_id} className="px-6 py-4">
            <div className="mb-1 flex items-center gap-2 text-xs text-muted-foreground">
              <button
                type="button"
                className="font-medium text-foreground hover:underline"
                onClick={() => onOpen(hit.document_id)}
              >
                {hit.title}
              </button>
              {doc && doc.pages > 1 && <span>p. {hit.page}</span>}
              {doc && (
                <a
                  href={fileUrl(doc, hit.page)}
                  target="_blank"
                  rel="noreferrer"
                  className="ml-auto inline-flex items-center gap-1 hover:text-foreground"
                >
                  Open <ExternalLink className="size-3" />
                </a>
              )}
            </div>
            <p className="whitespace-pre-line text-sm leading-relaxed">
              <Highlighted text={hit.text} query={query} />
            </p>
          </li>
        );
      })}
    </ol>
  );
}

function Detail({ id, onRemoved }: { id: string; onRemoved: () => void }) {
  const detail = useDocument(id);
  const remove = useRemove();
  const reindex = useReindex();
  if (detail.isPending) return <Spinner className="m-6" />;
  if (detail.isError) return <p className="p-6 text-sm text-danger">Couldn't load this document.</p>;
  const doc = detail.data;
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b px-6 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="truncate font-semibold">{doc.title}</h2>
          <p className="text-xs text-muted-foreground">
            {doc.filename} · added {shortDate(doc.created_at)}
          </p>
        </div>
        <Button variant="secondary" size="sm" asChild>
          <a href={fileUrl(doc)} target="_blank" rel="noreferrer">
            <ExternalLink className="size-4" /> Original
          </a>
        </Button>
        <Button
          variant="ghost"
          size="sm"
          disabled={doc.status === "processing" || reindex.isPending}
          onClick={() =>
            reindex.mutate(doc.id, { onSuccess: () => toast.success("Re-indexing"), onError: failed })
          }
        >
          <RefreshCw className="size-4" /> Re-index
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Delete ${doc.title}`}
          onClick={() =>
            remove.mutate(doc.id, {
              onSuccess: () => {
                toast.success(`Removed ${doc.title}`);
                onRemoved();
              },
              onError: failed,
            })
          }
        >
          <Trash2 className="size-4" />
        </Button>
      </div>
      {doc.error && (
        <p className="mx-6 mt-4 rounded-md border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
          {doc.error}
        </p>
      )}
      <ol className="divide-y" aria-label="Passages">
        {doc.passages.map((p) => (
          <li key={p.id} className="grid grid-cols-[3rem_1fr] gap-3 px-6 py-3">
            <span className="pt-0.5 text-xs tabular-nums text-muted-foreground">
              {doc.pages > 1 ? `p. ${p.page}` : `#${p.ordinal + 1}`}
            </span>
            <p className="whitespace-pre-line text-sm leading-relaxed">{p.text}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function DocsPage() {
  const documents = useDocuments();
  const upload = useUpload();
  const input = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const deferred = useDeferredValue(query.trim());
  const [dragging, setDragging] = useState(false);

  function send(files: FileList | null) {
    for (const file of Array.from(files ?? [])) {
      upload.mutate(file, {
        onSuccess: (doc) => {
          setSelected(doc.id);
          toast.success(
            doc.duplicate ? `${doc.title} is already in your documents` : `Indexing ${doc.title}…`,
          );
        },
        onError: failed,
      });
    }
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    send(event.dataTransfer.files);
  }

  const docs = documents.data ?? [];
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: drag-and-drop is an extra; the Upload button is the accessible path
    <div
      className="relative flex h-full flex-col"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
      <PageHeader
        title="Docs"
        description="Documents the agents can search and quote, with page citations. Indexed on this machine."
        actions={
          <>
            <input
              ref={input}
              type="file"
              accept={ACCEPT}
              multiple
              hidden
              onChange={(e) => send(e.target.files)}
            />
            <Button onClick={() => input.current?.click()} disabled={upload.isPending}>
              {upload.isPending ? <Spinner /> : <Upload className="size-4" />} Upload
            </Button>
          </>
        }
      />
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center border-2 border-dashed border-primary bg-background/80 text-sm font-medium">
          Drop PDF, Word, Markdown or text files to add them
        </div>
      )}
      {documents.isPending ? (
        <Spinner className="m-6" />
      ) : docs.length === 0 ? (
        <EmptyState
          icon={BookOpen}
          title="No documents yet"
          description="Upload a lease, contract or notes (PDF, .docx, Markdown, text; up to 20 MB), then ask about them in chat."
        />
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[18rem_1fr]">
          <aside className="flex min-h-0 flex-col border-b md:border-b-0 md:border-r">
            <div className="relative p-3">
              <Search className="pointer-events-none absolute left-6 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                aria-label="Search documents"
                placeholder="Search all documents"
                className="pl-9"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <ul className="min-h-0 flex-1 overflow-y-auto" aria-label="Documents">
              {docs.map((doc) => (
                <DocumentRow
                  key={doc.id}
                  doc={doc}
                  selected={!deferred && doc.id === selected}
                  onSelect={() => {
                    setQuery("");
                    setSelected(doc.id);
                  }}
                />
              ))}
            </ul>
          </aside>
          <section className="min-h-0 overflow-y-auto">
            {deferred ? (
              <Results
                query={deferred}
                docs={docs}
                onOpen={(id) => {
                  setQuery("");
                  setSelected(id);
                }}
              />
            ) : selected && docs.some((d) => d.id === selected) ? (
              <Detail id={selected} onRemoved={() => setSelected(null)} />
            ) : (
              <EmptyState
                icon={FileText}
                title="Pick a document"
                description="Or search across all of them."
              />
            )}
          </section>
        </div>
      )}
    </div>
  );
}
