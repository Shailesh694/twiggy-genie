import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";

import { ApiError, conversationApi, messageFromError, streamChatTurn } from "../lib/api";
import { cuisineGradient, formatCurrency, priceBand } from "../lib/format";
import type { RestaurantSearchItem } from "../lib/types";
import { useAuth } from "../state/AuthContext";
import { useConversations } from "../state/ConversationContext";
import { ConversationHistory } from "./ConversationHistory";
import {
  AlertIcon,
  CartIcon,
  CheckIcon,
  CloseIcon,
  RefreshIcon,
  SearchIcon,
  SendIcon,
  SparkIcon,
  StarIcon,
} from "./icons";

interface ToolActivity {
  tool: string;
  status: string;
  result?: unknown;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tools: ToolActivity[];
  streaming?: boolean;
}

interface RestaurantRecommendation {
  kind: "restaurant";
  item: RestaurantSearchItem;
}

interface DishRecommendation {
  kind: "dish";
  id: string;
  name: string;
  restaurantId: string;
  price: string | number;
  vegType: string;
  spiceLevel: number;
  rating: string | number;
}

type Recommendation = RestaurantRecommendation | DishRecommendation;

interface ChatViewProps {
  onOpenRestaurant: (restaurantId: string) => void;
}

const SUGGESTIONS = [
  {
    title: "A vegetarian dinner under ₹350",
    text: "Find a vegetarian dinner without dairy under ₹350 that arrives quickly.",
  },
  {
    title: "Something spicy tonight",
    text: "Order something spicy under ₹300 that arrives in 30 minutes.",
  },
  {
    title: "Build my usual order",
    text: "Show me my active cart and suggest one dish to add.",
  },
  {
    title: "Healthy Jain meal",
    text: "Recommend a Jain-friendly meal with no peanuts.",
  },
];

let messageSeq = 0;
function nextId() {
  messageSeq += 1;
  return `m${Date.now()}-${messageSeq}`;
}

/** Extract real recommendation cards from an MCP tool result. */
function recommendationsFromTool(tool: ToolActivity): Recommendation[] {
  const payload = tool.result as Record<string, unknown> | null | undefined;
  if (!payload || typeof payload !== "object") return [];

  const cards: Recommendation[] = [];

  const restaurants = (payload as { results?: unknown }).results;
  if (Array.isArray(restaurants)) {
    for (const raw of restaurants) {
      const item = raw as RestaurantSearchItem;
      if (item && typeof item.id === "string" && typeof item.name === "string") {
        cards.push({ kind: "restaurant", item });
      }
    }
  }

  const items = (payload as { items?: unknown }).items;
  const restaurant = (payload as { restaurant?: { id?: string } }).restaurant;
  if (Array.isArray(items)) {
    for (const raw of items) {
      const dish = raw as {
        id?: string;
        name?: string;
        price?: string | number;
        veg_type?: string;
        spice_level?: number;
        rating?: string | number;
      };
      if (dish?.id && dish.name) {
        cards.push({
          kind: "dish",
          id: dish.id,
          name: dish.name,
          restaurantId: restaurant?.id ?? "",
          price: dish.price ?? 0,
          vegType: dish.veg_type ?? "veg",
          spiceLevel: dish.spice_level ?? 0,
          rating: dish.rating ?? 0,
        });
      }
    }
  }

  return cards.slice(0, 6);
}

export function ChatView({ onOpenRestaurant }: ChatViewProps) {
  const { token } = useAuth();
  const {
    activeId,
    setActiveId,
    openRequest,
    newChatNonce,
    refresh,
    openConversation,
  } = useConversations();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastPrompt, setLastPrompt] = useState<string | null>(null);
  const [loadingConversation, setLoadingConversation] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const handledRequest = useRef(0);
  const handledNewChat = useRef(0);

  useEffect(() => {
    const node = scrollRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages]);

  // Restore a persisted conversation when it is selected from the sidebar.
  useEffect(() => {
    if (!openRequest || !token) return;
    if (openRequest.nonce === handledRequest.current) return;
    handledRequest.current = openRequest.nonce;

    let cancelled = false;
    setError(null);
    setLoadingConversation(true);

    conversationApi
      .get(token, openRequest.id)
      .then((detail) => {
        if (cancelled) return;
        setMessages(
          detail.messages
            .filter((m) => m.role === "user" || m.role === "assistant")
            .map((m) => ({
              id: m.id,
              role: m.role as "user" | "assistant",
              content: m.content ?? "",
              tools: [],
            })),
        );
      })
      .catch((err) => {
        if (!cancelled) setError(messageFromError(err));
      })
      .finally(() => {
        if (!cancelled) setLoadingConversation(false);
      });

    return () => {
      cancelled = true;
    };
  }, [openRequest, token]);

  // Clear the local view for a new chat without touching persisted history.
  useEffect(() => {
    if (newChatNonce === handledNewChat.current) return;
    handledNewChat.current = newChatNonce;
    setMessages([]);
    setError(null);
  }, [newChatNonce]);

  // Reload the active conversation when the chat view is remounted.
  useEffect(() => {
    if (activeId) {
      openConversation(activeId);
    }
    // Intentionally run only on mount; openConversation is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const send = useCallback(
    async (rawMessage: string) => {
      const message = rawMessage.trim();
      if (!message || !token || sending) return;

      setError(null);
      setLastPrompt(message);
      setInput("");
      setSending(true);

      const userMessage: ChatMessage = {
        id: nextId(),
        role: "user",
        content: message,
        tools: [],
      };
      const assistantId = nextId();
      const assistantMessage: ChatMessage = {
        id: assistantId,
        role: "assistant",
        content: "",
        tools: [],
        streaming: true,
      };
      setMessages((prev) => [...prev, userMessage, assistantMessage]);

      const controller = new AbortController();
      abortRef.current = controller;

      const patchAssistant = (patch: Partial<ChatMessage>) => {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, ...patch } : m)),
        );
      };

      try {
        await streamChatTurn(
          token,
          { conversation_id: activeId, message },
          (event) => {
            const data = event.data;
            if (event.event === "turn_started") {
              const conversationId = data.conversation_id;
              if (typeof conversationId === "string") setActiveId(conversationId);
            } else if (event.event === "tool_started") {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        tools: [
                          ...m.tools,
                          { tool: String(data.tool ?? "tool"), status: "RUNNING" },
                        ],
                      }
                    : m,
                ),
              );
            } else if (event.event === "tool_completed") {
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id !== assistantId) return m;
                  const tool = String(data.tool ?? "tool");
                  const status = String(data.status ?? "UNKNOWN");
                  const tools = [...m.tools];
                  const index = tools
                    .map((t) => t.tool)
                    .lastIndexOf(tool);
                  if (index >= 0) {
                    tools[index] = { ...tools[index], status, result: data.result };
                  } else {
                    tools.push({ tool, status, result: data.result });
                  }
                  return { ...m, tools };
                }),
              );
            } else if (event.event === "assistant_message") {
              patchAssistant({ content: String(data.message ?? "") });
            } else if (event.event === "error") {
              throw new StreamError(
                String(data.code ?? "GENIE_ERROR"),
                String(data.message ?? "The chat request failed."),
              );
            }
          },
          controller.signal,
        );
        patchAssistant({ streaming: false });
        void refresh();
      } catch (err) {
        if (err instanceof StreamError) {
          setError(err.message);
        } else if (err instanceof ApiError) {
          setError(messageFromError(err));
        } else {
          setError("The chat request was interrupted. Please try again.");
        }
        // Drop the empty assistant placeholder; the user can retry.
        setMessages((prev) => prev.filter((m) => m.id !== assistantId));
      } finally {
        setSending(false);
        abortRef.current = null;
      }
    },
    [token, sending, activeId, refresh, setActiveId],
  );

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send(input);
    }
  };

  const isEmpty = messages.length === 0;

  return (
    <div className="chat">
      <div className="chat-head">
        <span className="chat-head-title">
          {activeId ? "Conversation" : "New chat"}
        </span>
        <button
          className="btn ghost small mobile-only"
          onClick={() => setHistoryOpen(true)}
          aria-label="Open conversation history"
        >
          History
        </button>
      </div>

      <div className="chat-scroll" ref={scrollRef}>
        {loadingConversation ? (
          <div className="empty-state">
            <div className="spinner-lg" />
            <span>Loading conversation…</span>
          </div>
        ) : isEmpty ? (
          <div className="welcome">
            <div
              className="glyph"
              style={{
                width: 56,
                height: 56,
                borderRadius: 18,
                background: "var(--terracotta)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                margin: "0 auto",
              }}
            >
              <SparkIcon size={26} />
            </div>
            <h1>What are you in the mood for?</h1>
            <p>
              Genie finds restaurants, respects your diet and allergies, and
              builds your order — with your confirmation before anything is
              placed.
            </p>

            <div className="suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion.title}
                  className="suggestion-card"
                  onClick={() => void send(suggestion.text)}
                >
                  <strong>{suggestion.title}</strong>
                  <span>{suggestion.text}</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((message) => (
            <MessageBubble
              key={message.id}
              message={message}
              onOpenRestaurant={onOpenRestaurant}
            />
          ))
        )}
      </div>

      {error && (
        <div style={{ padding: "0 32px 8px" }}>
          <div className="banner error">
            <AlertIcon size={16} />
            <div style={{ flex: 1 }}>
              <div>{error}</div>
              {lastPrompt && (
                <button
                  className="link"
                  style={{ marginTop: 6, display: "inline-flex", gap: 6 }}
                  onClick={() => void send(lastPrompt)}
                >
                  <RefreshIcon size={14} /> Retry
                </button>
              )}
            </div>
            <button
              className="link"
              onClick={() => setError(null)}
              aria-label="Dismiss error"
            >
              <CloseIcon size={14} />
            </button>
          </div>
        </div>
      )}

      <div className="composer">
        <div className="composer-inner">
          <textarea
            rows={1}
            value={input}
            placeholder="Ask Genie for restaurants, dishes or your order…"
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={onKeyDown}
            disabled={sending}
            aria-label="Message Genie"
          />
          <button
            className="send"
            onClick={() => void send(input)}
            disabled={sending || !input.trim()}
            aria-label="Send message"
          >
            <SendIcon size={18} />
          </button>
        </div>
      </div>

      {historyOpen && (
        <div className="sheet-backdrop" onClick={() => setHistoryOpen(false)}>
          <div className="sheet" onClick={(event) => event.stopPropagation()}>
            <div className="mobile-sheet-head">
              <strong>Conversations</strong>
              <button
                className="icon-btn"
                onClick={() => setHistoryOpen(false)}
                aria-label="Close conversation history"
              >
                <CloseIcon size={16} />
              </button>
            </div>
            <ConversationHistory
              variant="sheet"
              onSelect={() => setHistoryOpen(false)}
            />
          </div>
        </div>
      )}
    </div>
  );
}

class StreamError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

function MessageBubble({
  message,
  onOpenRestaurant,
}: {
  message: ChatMessage;
  onOpenRestaurant: (restaurantId: string) => void;
}) {
  const [expandedTool, setExpandedTool] = useState<number | null>(null);

  const recommendations = message.tools.flatMap(recommendationsFromTool);

  return (
    <div className={`msg ${message.role}`}>
      <div className="who">{message.role === "user" ? "You" : "Genie"}</div>

      {message.role === "assistant" && message.tools.length > 0 && (
        <div className="tool-activity">
          {message.tools.map((tool, index) => (
            <div key={`${tool.tool}-${index}`}>
              <button
                className={`tool-chip${tool.result ? " clickable" : ""}`}
                onClick={() =>
                  tool.result
                    ? setExpandedTool(expandedTool === index ? null : index)
                    : undefined
                }
              >
                {tool.status === "RUNNING" ? (
                  <span className="spinner" />
                ) : tool.status === "SUCCEEDED" ? (
                  <CheckIcon size={13} className="status-ok" />
                ) : (
                  <AlertIcon size={13} className="status-fail" />
                )}
                <span>{tool.tool.replace(/_/g, " ")}</span>
                <span className="faint">{tool.status.toLowerCase()}</span>
              </button>

              {expandedTool === index && tool.result != null && (
                <div className="tool-result">
                  <pre>{JSON.stringify(tool.result, null, 2)}</pre>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {message.content && (
        <div className="bubble">
          {message.content}
          {message.streaming && <span className="faint"> …</span>}
        </div>
      )}

      {!message.content && message.streaming && (
        <div className="bubble faint" style={{ display: "flex", gap: 8 }}>
          <span className="spinner" style={{ marginTop: 6 }} /> Thinking…
        </div>
      )}

      {recommendations.length > 0 && (
        <div className="rec-cards">
          {recommendations.map((rec, index) =>
            rec.kind === "restaurant" ? (
              <button
                key={`r-${rec.item.id}-${index}`}
                className="rec-card"
                onClick={() => onOpenRestaurant(rec.item.id)}
              >
                <div
                  className="rc-media"
                  style={{ background: cuisineGradient(rec.item.cuisine) }}
                >
                  <SearchIcon size={22} />
                </div>
                <div className="rc-body">
                  <div className="rc-title">
                    <h3>{rec.item.name}</h3>
                  </div>
                  <div className="rc-meta">
                    <span>{rec.item.cuisine}</span>·<span>{priceBand(rec.item.price_band)}</span>
                  </div>
                  <div className="rc-meta">
                    <span className="rc-rating">
                      <StarIcon size={12} /> {Number(rec.item.rating).toFixed(1)}
                    </span>
                    ·<span>{rec.item.eta_minutes} min</span>
                  </div>
                </div>
              </button>
            ) : (
              <div key={`d-${rec.id}-${index}`} className="rec-card">
                <div
                  className="rc-media"
                  style={{ background: cuisineGradient(rec.name) }}
                >
                  <CartIcon size={20} />
                </div>
                <div className="rc-body">
                  <div className="rc-title">
                    <h3>{rec.name}</h3>
                  </div>
                  <div className="rc-meta">
                    <span>{formatCurrency(rec.price)}</span>·
                    <span>{rec.vegType}</span>
                  </div>
                </div>
              </div>
            ),
          )}
        </div>
      )}
    </div>
  );
}
