import { describe, expect, it } from "vitest";
import { groupTasks } from "./task-groups";

const task = (id: string, due?: string) => ({ id, list_id: "l", title: id, due });

describe("groupTasks", () => {
  it("groups by due date relative to today and drops empty groups", () => {
    const now = new Date(2026, 11, 9, 15);
    const groups = groupTasks(
      [
        task("late", "2026-12-08"),
        task("now", "2026-12-09"),
        task("soon", "2026-12-16"),
        task("far", "2026-12-17"),
        task("open"),
      ],
      now,
    );
    expect(groups.map((g) => [g.id, g.tasks.map((t) => t.id)])).toEqual([
      ["overdue", ["late"]],
      ["today", ["now"]],
      ["week", ["soon"]],
      ["later", ["far"]],
      ["none", ["open"]],
    ]);
    expect(groupTasks([task("open")], now).map((g) => g.id)).toEqual(["none"]);
  });
});
