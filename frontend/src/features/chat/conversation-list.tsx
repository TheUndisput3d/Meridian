import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { Trash2 } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { useConversations, useDeleteConversation } from "./api";

export function ConversationList() {
  const conversations = useConversations();
  const remove = useDeleteConversation();
  const navigate = useNavigate();
  const params = useParams({ strict: false }) as { conversationId?: string };

  if (!conversations.data?.length) return null;
  return (
    <div className="space-y-0.5">
      <p className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground/70">
        Recent
      </p>
      <ul>
        {conversations.data.map((c) => (
          <li key={c.id} className="group relative">
            <Link
              to="/c/$conversationId"
              params={{ conversationId: c.id }}
              className={cn(
                "flex h-8 items-center rounded-md pr-8 pl-2.5 text-sm text-muted-foreground transition-colors",
                "hover:bg-muted hover:text-foreground data-[status=active]:bg-muted data-[status=active]:text-foreground",
              )}
            >
              <span className="truncate">{c.title || "New conversation"}</span>
            </Link>
            <button
              type="button"
              aria-label={`Delete “${c.title || "New conversation"}”`}
              onClick={() =>
                remove.mutate(c.id, {
                  onSuccess: () => {
                    toast.success("Conversation deleted");
                    if (params.conversationId === c.id) void navigate({ to: "/" });
                  },
                })
              }
              className="absolute top-1 right-1 hidden size-6 place-items-center rounded text-muted-foreground hover:bg-surface-raised hover:text-danger group-hover:grid focus-visible:grid"
            >
              <Trash2 className="size-3.5" />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
