import { addDays, isoDay } from "@/lib/format";
import type { Task } from "./types";

export type TaskGroup = { id: "overdue" | "today" | "week" | "later" | "none"; label: string; tasks: Task[] };

/** Group open tasks by when they are due, relative to `now` (in the browser's timezone). */
export function groupTasks(tasks: Task[], now = new Date()): TaskGroup[] {
  const today = isoDay(now);
  const weekEnd = isoDay(addDays(now, 7));
  const groups: TaskGroup[] = [
    { id: "overdue", label: "Overdue", tasks: [] },
    { id: "today", label: "Today", tasks: [] },
    { id: "week", label: "Next 7 days", tasks: [] },
    { id: "later", label: "Later", tasks: [] },
    { id: "none", label: "No due date", tasks: [] },
  ];
  const by = Object.fromEntries(groups.map((g) => [g.id, g])) as Record<TaskGroup["id"], TaskGroup>;
  for (const task of tasks) {
    const due = task.due?.slice(0, 10);
    if (!due) by.none.tasks.push(task);
    else if (due < today) by.overdue.tasks.push(task);
    else if (due === today) by.today.tasks.push(task);
    else if (due <= weekEnd) by.week.tasks.push(task);
    else by.later.tasks.push(task);
  }
  return groups.filter((g) => g.tasks.length > 0);
}
