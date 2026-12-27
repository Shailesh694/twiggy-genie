import { useState } from "react";

import { relativeTime } from "../lib/format";
import { useConversations } from "../state/ConversationContext";
import { PlusIcon } from "./icons";

const COLLAPSED_COUNT = 5;

interface ConversationHistoryProps {
  variant?: "sidebar" | "sheet";
  /** Called after opening or starting a conversation (used to close sheets). */
  onSelect?: () => void;
}

export function ConversationHistory({
  variant = "sidebar",
  onSelect,
}: ConversationHistoryProps) {
  const {
    conversations,
    loading,
    error,
    activeId,
    openConversation,
    startNewChat,
    refresh,
  } = useConversations();
  const [showAll, setShowAll] = useState(false);

  const visible = showAll ? conversations : conversations.slice(0, COLLAPSED_COUNT);
  const isLoading = loading && conversations.length === 0;

  const handleNewChat = () => {
    startNewChat();
    onSelect?.();
  };

  return (
    <div className={`history history-${variant}`}>
      <button
        className="btn primary small block new-chat"
        onClick={handleNewChat}
      >
        <PlusIcon size={15} /> New chat
      </button>

      <div className="history-head">
        <span>Recent</span>
        <button
          className="link"
          onClick={() => void refresh()}
          disabled={loading}
          aria-label="Refresh conversation history"
        >
          Refresh
        </button>
      </div>

      <div
        className={`history-list${showAll ? " expanded" : ""}`}
        role="list"
        aria-label="Recent conversations"
      >
        {isLoading ? (
          <>
            <div className="skeleton" style={{ height: 46 }} />
            <div className="skeleton" style={{ height: 46 }} />
            <div className="skeleton" style={{ height: 46 }} />
          </>
        ) : error && conversations.length === 0 ? (
          <div className="history-state">
            <span>{error}</span>
            <button className="link" onClick={() => void refresh()}>
              Try again
            </button>
          </div>
        ) : conversations.length === 0 ? (
          <div className="history-state faint">
            No conversations yet. Start a new chat to see it here.
          </div>
        ) : (
          visible.map((conversation) => (
            <button
              key={conversation.id}
              className={`history-item${
                activeId === conversation.id ? " active" : ""
              }`}
              role="listitem"
              aria-current={activeId === conversation.id ? "true" : undefined}
              onClick={() => {
                openConversation(conversation.id);
                onSelect?.();
              }}
            >
              <span className="history-title">
                {conversation.title ?? "New conversation"}
              </span>
              <span className="history-time faint">
                {relativeTime(
                  conversation.last_message_at ?? conversation.updated_at,
                )}
              </span>
            </button>
          ))
        )}
      </div>

      {conversations.length > COLLAPSED_COUNT && (
        <button
          className="link history-toggle"
          onClick={() => setShowAll((value) => !value)}
          aria-expanded={showAll}
        >
          {showAll
            ? "Show fewer"
            : `View all (${conversations.length})`}
        </button>
      )}
    </div>
  );
}
