import type { KeyboardEvent } from "react";

/** Submit the same form as Send; preserve multiline and IME composition behavior. */
export function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>, canSend: boolean) {
  if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey ||
      event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;

  event.preventDefault();
  // Holding Enter must not send repeated messages, and locked/empty drafts stay unsent.
  if (canSend && !event.repeat) event.currentTarget.form?.requestSubmit();
}
