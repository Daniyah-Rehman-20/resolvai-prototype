import test from "node:test";
import assert from "node:assert/strict";
import { resolveApiBase } from "../src/lib/api-base.ts";

test("preview API is same-origin regardless of temporary hostname", () => {
  assert.equal(resolveApiBase("/api", { hostname: "example.trycloudflare.com", port: "" }), "/api");
  assert.equal(resolveApiBase("/api", { hostname: "localhost", port: "8080" }), "/api");
});
test("preview build preserves the original SSH-forwarded frontend", () => {
  assert.equal(resolveApiBase("/api", { hostname: "localhost", port: "3000" }), "http://localhost:8000");
});
test("existing hosted and local API settings remain unchanged", () => {
  assert.equal(resolveApiBase("http://127.0.0.1:8000"), "http://127.0.0.1:8000");
  assert.equal(resolveApiBase("api.example.com/"), "https://api.example.com");
});
