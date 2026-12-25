import { afterEach, describe, expect, it, vi } from "vitest";
import manifest from "../public/manifest.webmanifest?raw";
import { API_BASE, streamExecution } from "./api";

class MockEventSource {
  static latest: MockEventSource;
  listeners = new Map<string, EventListener>();
  close = vi.fn();
  onerror: ((event: Event) => void) | null = null;

  constructor(
    readonly url: string,
    readonly options: EventSourceInit,
  ) {
    MockEventSource.latest = this;
  }

  addEventListener(type: string, listener: EventListenerOrEventListenerObject) {
    if (typeof listener === "function") this.listeners.set(type, listener);
  }

  dispatch(type: string, data: Record<string, unknown>) {
    this.listeners.get(type)?.({
      data: JSON.stringify(data),
      lastEventId: "event-17",
    } as MessageEvent);
  }
}

afterEach(() => vi.unstubAllGlobals());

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

  it("streams authenticated execution events and closes on completion", () => {
    vi.stubGlobal("EventSource", MockEventSource);
    const onEvent = vi.fn();
    const close = streamExecution("execution/id", onEvent, vi.fn());
    const source = MockEventSource.latest;

    expect(source.url).toBe(`${API_BASE}/executions/execution%2Fid/events`);
    expect(source.options.withCredentials).toBe(true);
    source.dispatch("token", { text: "Working" });
    expect(onEvent).toHaveBeenCalledWith({
      id: "event-17",
      type: "token",
      data: { text: "Working" },
    });
    source.dispatch("complete", { response: "Done" });
    expect(source.close).toHaveBeenCalledOnce();
    close();
  });

  it("notifies the UI about a dropped progress connection", () => {
    vi.stubGlobal("EventSource", MockEventSource);
    const onDisconnect = vi.fn();
    streamExecution("run-2", vi.fn(), onDisconnect);
    MockEventSource.latest.onerror?.({} as Event);
    expect(onDisconnect).toHaveBeenCalledOnce();
    MockEventSource.latest.close();
  });

  it("delivers execution failures without treating them as connection errors", () => {
    vi.stubGlobal("EventSource", MockEventSource);
    const onEvent = vi.fn();
    const onDisconnect = vi.fn();
    streamExecution("run-3", onEvent, onDisconnect);
    const source = MockEventSource.latest;

    source.dispatch("execution_error", { message: "Provider unavailable" });

    expect(onEvent).toHaveBeenCalledWith({
      id: "event-17",
      type: "execution_error",
      data: { message: "Provider unavailable" },
    });
    expect(source.close).toHaveBeenCalledOnce();
    expect(onDisconnect).not.toHaveBeenCalled();
  });
});
