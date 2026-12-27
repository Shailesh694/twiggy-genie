import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { conversationApi } from "../lib/api";
import type { Conversation } from "../lib/types";
import { useAuth } from "./AuthContext";

export interface OpenRequest {
  id: string;
  nonce: number;
}

interface ConversationState {
  conversations: Conversation[];
  loading: boolean;
  error: string | null;
  activeId: string | null;
  openRequest: OpenRequest | null;
  newChatNonce: number;
  setActiveId: (id: string | null) => void;
  refresh: () => Promise<void>;
  openConversation: (id: string) => void;
  startNewChat: () => void;
}

const ConversationContext = createContext<ConversationState | null>(null);

/**
 * Shared conversation history for the sidebar and chat view.
 *
 * The history is always sourced from the backend so it survives a refresh,
 * while starting a new chat only clears the local message view — persisted
 * history is never overwritten.
 */
export function ConversationProvider({ children }: { children: ReactNode }) {
  const { token } = useAuth();
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [openRequest, setOpenRequest] = useState<OpenRequest | null>(null);
  const [newChatNonce, setNewChatNonce] = useState(0);
  const nonceRef = useRef(0);

  const refresh = useCallback(async () => {
    if (!token) {
      setConversations([]);
      return;
    }

    setLoading(true);

    try {
      setConversations(await conversationApi.list(token));
      setError(null);
    } catch {
      setError("Conversation history couldn't be loaded.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!token) {
      setConversations([]);
      setActiveId(null);
      setOpenRequest(null);
    }
  }, [token]);

  const openConversation = useCallback((id: string) => {
    nonceRef.current += 1;
    setActiveId(id);
    setOpenRequest({ id, nonce: nonceRef.current });
  }, []);

  const startNewChat = useCallback(() => {
    setActiveId(null);
    setNewChatNonce((value) => value + 1);
  }, []);

  const value = useMemo<ConversationState>(
    () => ({
      conversations,
      loading,
      error,
      activeId,
      openRequest,
      newChatNonce,
      setActiveId,
      refresh,
      openConversation,
      startNewChat,
    }),
    [
      conversations,
      loading,
      error,
      activeId,
      openRequest,
      newChatNonce,
      refresh,
      openConversation,
      startNewChat,
    ],
  );

  return (
    <ConversationContext.Provider value={value}>
      {children}
    </ConversationContext.Provider>
  );
}

export function useConversations(): ConversationState {
  const context = useContext(ConversationContext);
  if (!context) {
    throw new Error("useConversations must be used within ConversationProvider");
  }
  return context;
}
