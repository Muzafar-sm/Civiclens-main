import { describe, expect, it } from "vitest";
import { markQueryWords, splitAtRange } from "@/lib/search";

const marked = (passage: string, query: string) =>
  markQueryWords(passage, query)
    .filter((part) => part.marked)
    .map((part) => part.text);

describe("markQueryWords", () => {
  it.each([
    ["Roads and roads, not railroads.", "roads", ["Roads", "roads"]],
    ["Rs. 48,50,000 under Order 14/2025", "48,50,000 14/2025", ["48,50,000", "14/2025"]],
    ["No. 1x5 or 1.5", "1.5", ["1.5"]],
    ["water pipe OR tap", "pipe OR tap -water", ["pipe", "tap"]],
    ["monthly progress reports", '"progress reports"', ["progress", "reports"]],
    ["समिति ने राशि मंजूर की", "राशि", ["राशि"]],
    ["राशियाँ", "राशि", []], // part of a longer word
    ["policies", "policy", []], // matched by the server, but not as typed
    ["a + b (c) [d]", "( [ + *", []],
  ])("in %j for %j marks %j", (passage, query, expected) => {
    expect(marked(passage, query)).toEqual(expected);
  });

  it("never changes the passage", () => {
    const passage = "The board\napproved <b>roads</b> & roads.";
    expect(markQueryWords(passage, "roads b").map((p) => p.text).join("")).toBe(passage);
  });
});

describe("splitAtRange", () => {
  it("counts characters like the server, including emoji", () => {
    expect(splitAtRange("📄 The council met", "2", "13")).toEqual(["📄 ", "The council", " met"]);
  });

  it.each([
    [null, "3"], ["1", null], ["-1", "3"], ["3", "3"], ["1", "99"], ["x", "3"], ["1.5", "3"],
  ])("rejects %j to %j", (from, to) => {
    expect(splitAtRange("short text", from, to)).toBeNull();
  });
});
