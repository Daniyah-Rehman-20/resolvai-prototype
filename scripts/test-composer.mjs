import assert from "node:assert/strict";
import test from "node:test";
import { handleComposerKeyDown } from "../src/lib/composer-keyboard.ts";

function keyEvent(overrides = {}) {
  let count = 0;
  let prevented = false;
  const event = {
    key: "Enter", shiftKey: false, ctrlKey: false, altKey: false, metaKey: false,
    repeat: false, nativeEvent: { isComposing: false, keyCode: 13 },
    currentTarget: { form: { requestSubmit() { count++; } } },
    preventDefault() { prevented = true; },
    ...overrides,
  };
  return { event, result: () => ({ count, prevented }) };
}

test("plain Enter submits the existing form exactly once", () => {
  const { event, result } = keyEvent();
  handleComposerKeyDown(event, true);
  assert.deepEqual(result(), { count: 1, prevented: true });
});

for (const [name, overrides] of [
  ["Shift+Enter", { shiftKey: true }],
  ["Control+Enter", { ctrlKey: true }],
  ["Alt+Enter", { altKey: true }],
  ["Meta+Enter", { metaKey: true }],
  ["other key", { key: "a" }],
  ["IME composition", { nativeEvent: { isComposing: true, keyCode: 13 } }],
  ["legacy IME key code", { nativeEvent: { isComposing: false, keyCode: 229 } }],
]) {
  test(name + " preserves native behavior", () => {
    const { event, result } = keyEvent(overrides);
    handleComposerKeyDown(event, true);
    assert.deepEqual(result(), { count: 0, prevented: false });
  });
}

test("repeated Enter does not submit a second message", () => {
  const { event, result } = keyEvent({ repeat: true });
  handleComposerKeyDown(event, true);
  assert.deepEqual(result(), { count: 0, prevented: true });
});

test("empty, busy, recording, or consent-blocked messages do not submit", () => {
  const { event, result } = keyEvent();
  handleComposerKeyDown(event, false);
  assert.deepEqual(result(), { count: 0, prevented: true });
});

test("a detached composer fails safely", () => {
  const { event, result } = keyEvent({ currentTarget: { form: null } });
  handleComposerKeyDown(event, true);
  assert.deepEqual(result(), { count: 0, prevented: true });
});
