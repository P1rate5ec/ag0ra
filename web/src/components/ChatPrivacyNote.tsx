"use client";
import { WhenEnabled } from "./WhenEnabled";

/**
 * OPSEC P0-2: shown wherever group chat is offered. Group chat is readable by the server operators; Secure messages
 * are end-to-end encrypted. Never name the chat engine here. Secure messages are pointed to only while that module
 * is on for the member (a switched-off feature is never mentioned).
 */
export const CHAT_PRIVACY_TEXT = "Private to the group — not end-to-end encrypted.";
export const CHAT_PRIVACY_SECURE_HINT = "Use Secure messages for sensitive work.";

export function ChatPrivacyNote() {
  return (
    <p className="chat-privacy" role="note" data-testid="chat-privacy">
      {CHAT_PRIVACY_TEXT}<WhenEnabled module="securemsg"> {CHAT_PRIVACY_SECURE_HINT}</WhenEnabled>
    </p>
  );
}
