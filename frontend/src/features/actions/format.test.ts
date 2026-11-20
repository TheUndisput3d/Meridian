import { describe, expect, it } from "vitest";
import { asList, formatRange, splitAddresses, wallClock } from "./format";

describe("proposal formatting", () => {
  it("reads agent times as wall-clock times", () => {
    const d = wallClock("2027-01-15T14:00");
    expect(d?.getHours()).toBe(14);
    expect(wallClock("2027-01-15T14:00:00+00:00")?.getHours()).toBe(14);
    expect(wallClock("garbage")).toBeNull();
  });

  it("formats a range with its length", () => {
    expect(formatRange("2027-01-15T14:00", "2027-01-15T14:30")).toMatch(/30 min\)$/);
    expect(formatRange("2027-01-15T14:00", "2027-01-15T15:30")).toMatch(/1 h 30 min\)$/);
  });

  it("splits and normalises address lists", () => {
    expect(splitAddresses(" a@b.co, c@d.co;e@f.co ")).toEqual(["a@b.co", "c@d.co", "e@f.co"]);
    expect(asList(null)).toEqual([]);
  });
});
