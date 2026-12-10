// 1.6.7 (#378): the Playground shows a streamed chat answer's thinking from either engine's field (FY-WEB-993).
import { describe, expect, it } from "vitest";

import { deltaText } from "./playground";

describe("a streamed chat delta's text", () => {
  it("FY-WEB-993 reads the answer, else vLLM's `reasoning`, else llama.cpp's `reasoning_content`", () => {
    expect(deltaText({ content: "Paris" })).toBe("Paris");
    expect(deltaText({ content: null, reasoning: "Let me think" })).toBe("Let me think");
    expect(deltaText({ reasoning_content: "Thinking" })).toBe("Thinking");
    expect(deltaText({ content: "", reasoning: "a", reasoning_content: "b" })).toBe("a");
    expect(deltaText({ content: "x", reasoning: "a" })).toBe("x");
    expect(deltaText({ tool_calls: [] } as never)).toBe("");
    expect(deltaText(undefined)).toBe("");
  });
});
