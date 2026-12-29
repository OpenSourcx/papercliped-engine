/// <reference types="vitest/jsdom" />
import { expect, it, vi } from "vitest";

it("uses the actual browser stores, even when Node supplies its own storage globals", () => {
  expect(localStorage).toBe(jsdom.window.localStorage);
  expect(sessionStorage).toBe(jsdom.window.sessionStorage);
  expect(window.localStorage).toBe(localStorage);
  expect(window.sessionStorage).toBe(sessionStorage);

  localStorage.setItem("console-test", "local");
  sessionStorage.setItem("console-test", "session");
  expect(localStorage.getItem("console-test")).toBe("local");
  expect(sessionStorage.getItem("console-test")).toBe("session");
  expect(localStorage.length).toBe(1);
  localStorage.removeItem("console-test");
  expect(localStorage.getItem("console-test")).toBeNull();
  expect(sessionStorage.getItem("console-test")).toBe("session");

  localStorage.setItem("console-test", "local");
  localStorage.clear();
  expect(localStorage.length).toBe(0);
  expect(sessionStorage.length).toBe(1);

  vi.stubGlobal("fetch", vi.fn());
  vi.unstubAllGlobals();
  expect(localStorage).toBe(jsdom.window.localStorage);
  expect(sessionStorage).toBe(jsdom.window.sessionStorage);

  // Deliberately leave both stores populated for the next test.
  localStorage.setItem("console-test", "local");
});

it("starts each test with empty browser stores", () => {
  expect(localStorage.length).toBe(0);
  expect(sessionStorage.length).toBe(0);
  expect(localStorage.getItem("console-test")).toBeNull();
  expect(sessionStorage.getItem("console-test")).toBeNull();
});
