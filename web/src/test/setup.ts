import "@testing-library/jest-dom/vitest";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import { closeKeystore } from "@/lib/keystore/keystore";

afterEach(async () => {
  cleanup();
  window.sessionStorage.clear();
  window.localStorage.clear();
  // Fresh IndexedDB (and keystore connection) per test.
  await closeKeystore();
  globalThis.indexedDB = new IDBFactory();
});
