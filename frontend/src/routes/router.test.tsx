import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { NAV_SECTIONS } from "@/components/shell/nav";
import { buildRouter } from "./router";

// Importing the module builds the route tree: a route option read too early used to throw
// "Invariant failed" here and leave the app blank, with every page test still passing.
describe("router", () => {
  it("builds, with one route per navigation item and real pages for Memory and Docs", () => {
    const router = buildRouter(new QueryClient());
    const paths = Object.keys(router.routesByPath);
    for (const item of NAV_SECTIONS.flatMap((s) => s.items)) {
      expect(paths).toContain(item.to);
    }
    for (const page of ["/memory", "/docs"]) {
      expect(router.routesByPath[page as keyof typeof router.routesByPath].options.component).not.toBe(
        undefined,
      );
    }
  });
});
