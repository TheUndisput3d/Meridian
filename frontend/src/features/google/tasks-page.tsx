import { Circle, ListTodo } from "lucide-react";
import { EmptyState } from "@/components/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";
import { useTasks } from "./api";
import { GoogleError } from "./google-error";
import { PageHeader } from "./page-header";
import { groupTasks } from "./task-groups";

const dueLabel = (due: string) =>
  new Date(`${due.slice(0, 10)}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
  });

export function TasksPage() {
  const tasks = useTasks();
  const groups = groupTasks(tasks.data?.tasks ?? []);
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Tasks"
        description="Open tasks from Google Tasks, by due date."
        actions={tasks.isFetching && <Spinner className="size-4 text-muted-foreground" />}
      />
      {tasks.isLoading ? (
        <div className="grid flex-1 place-items-center text-muted-foreground">
          <Spinner className="size-5" />
        </div>
      ) : tasks.error ? (
        <GoogleError error={tasks.error} onRetry={() => tasks.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState icon={ListTodo} title="All clear" description="You have no open tasks." />
      ) : (
        <div className="mx-auto w-full max-w-2xl space-y-6 px-6 py-5 animate-rise">
          {groups.map((group) => (
            <section key={group.id} aria-labelledby={`tasks-${group.id}`}>
              <h2
                id={`tasks-${group.id}`}
                className={cn(
                  "mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-muted-foreground",
                  group.id === "overdue" && "text-danger",
                )}
              >
                {group.label}
                <span className="rounded-full bg-muted px-1.5 text-[10px] tabular-nums">
                  {group.tasks.length}
                </span>
              </h2>
              <ul className="divide-y rounded-lg border bg-surface">
                {group.tasks.map((task) => (
                  <li key={task.id} className="flex items-start gap-3 px-4 py-3">
                    <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
                    <div className="min-w-0 flex-1">
                      <p className="text-sm">{task.title}</p>
                      {task.notes && (
                        <p className="line-clamp-2 text-xs text-muted-foreground">{task.notes}</p>
                      )}
                    </div>
                    {task.due && (
                      <span
                        className={cn(
                          "shrink-0 text-xs tabular-nums text-muted-foreground",
                          group.id === "overdue" && "text-danger",
                        )}
                      >
                        {dueLabel(task.due)}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
