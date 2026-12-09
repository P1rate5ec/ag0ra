import "@testing-library/jest-dom/vitest";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import { closeKeystore } from "@/lib/keystore/keystore";
import { clearQueryCache } from "@/lib/queryCache";

afterEach(async () => {
  cleanup();
  clearQueryCache();  // each test starts with no cached API data
  window.sessionStorage.clear();
  window.localStorage.clear();
  // Fresh IndexedDB (and keystore connection) per test.
  await closeKeystore();
  globalThis.indexedDB = new IDBFactory();
});
