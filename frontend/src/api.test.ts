import { describe, expect, it } from "vitest";
import manifest from "../public/manifest.webmanifest?raw";
import { API_BASE } from "./api";

describe("API configuration", () => {
  it("uses a real backend endpoint by default", () => {
    expect(API_BASE).toBe("http://localhost:8000/api");
  });

  it("provides an installable PWA manifest", () => {
    const parsed = JSON.parse(manifest);
    expect(parsed.name).toBe("Codex OS");
    expect(parsed.display).toBe("standalone");
    expect(parsed.start_url).toBe("/");
  });
});
