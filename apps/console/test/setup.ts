/// <reference types="vitest/jsdom" />
import { beforeEach } from "vitest";

// Node 26 supplies its own localStorage global, which Vitest 3 does not
// replace with jsdom's Storage. window is an alias of globalThis in Vitest;
// use the actual jsdom window instead of reading the Node global again.
for (const name of ["localStorage", "sessionStorage"] as const) {
  const storage: Storage = jsdom.window[name];
  Object.defineProperty(globalThis, name, { configurable: true, writable: true, value: storage });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

// jsdom has no canvas: say so quietly (getContext returns null) instead of printing "Not implemented" in every test that renders a PinField.
if (typeof HTMLCanvasElement !== "undefined") {
  Object.defineProperty(HTMLCanvasElement.prototype, "getContext", { configurable: true, writable: true, value: () => null });
}
