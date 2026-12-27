import type {
  Address,
  AuthResponse,
  Cart,
  Conversation,
  ConversationDetail,
  Order,
  OrderPreview,
  PlaceOrderResponse,
  Profile,
  RestaurantMenu,
  RestaurantSearchResponse,
  StreamEvent,
} from "./types";

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : "Request failed");
    this.status = status;
    this.detail = detail;
  }
}

export function messageFromError(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && "message" in detail) {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === "string") return message;
    }
    if (Array.isArray(detail) && detail.length) {
      const first = detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
    return error.message;
  }
  if (error instanceof Error) return error.message;
  return "Something went wrong. Please try again.";
}

interface RequestOptions {
  method?: string;
  token?: string | null;
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.token) headers["Authorization"] = `Bearer ${options.token}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  const response = await fetch(`${BASE_URL}${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  });

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  const data = text ? safeJson(text) : null;

  if (!response.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data
        ? (data as { detail: unknown }).detail
        : text;
    throw new ApiError(response.status, detail);
  }

  return data as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

// ---------- Auth ----------

export const auth = {
  login: (email: string, password: string) =>
    request<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: { email, password },
    }),
  signup: (email: string, password: string, diet: string) =>
    request<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: { email, password, diet },
    }),
  me: (token: string) => request<Profile>("/api/profile", { token }),
};

// ---------- Profile & addresses ----------

export const profileApi = {
  get: (token: string) => request<Profile>("/api/profile", { token }),
  update: (token: string, body: { diet?: string; preferred_budget?: number }) =>
    request<Profile>("/api/profile", { method: "PATCH", token, body }),
  getAllergens: (token: string) =>
    request<{ allergens: string[] }>("/api/profile/allergens", { token }),
  setAllergens: (token: string, allergens: string[]) =>
    request<{ allergens: string[] }>("/api/profile/allergens", {
      method: "PUT",
      token,
      body: { allergens },
    }),
  listAddresses: (token: string) =>
    request<Address[]>("/api/addresses", { token }),
  createAddress: (token: string, body: Record<string, unknown>) =>
    request<Address>("/api/addresses", { method: "POST", token, body }),
  setDefaultAddress: (token: string, id: string, version: number) =>
    request<Address>(`/api/addresses/${id}/default`, {
      method: "PUT",
      token,
      body: { version },
    }),
  deleteAddress: (token: string, id: string, version: number) =>
    request<{ deactivated: boolean }>(
      `/api/addresses/${id}${toQuery({ version })}`,
      { method: "DELETE", token },
    ),
};

// ---------- Discovery & menu ----------

export interface RestaurantQuery {
  city?: string;
  cuisine?: string;
  q?: string;
  max_price_band?: number;
  min_rating?: number;
  open_now?: boolean;
  veg_only?: boolean;
  max_eta_minutes?: number;
  limit?: number;
  offset?: number;
}

function toQuery(params: Record<string, unknown>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

export const catalogApi = {
  searchRestaurants: (token: string, query: RestaurantQuery) =>
    request<RestaurantSearchResponse>(
      `/api/restaurants${toQuery(query as Record<string, unknown>)}`,
      { token },
    ),
  menu: (token: string, restaurantId: string, query: Record<string, unknown> = {}) =>
    request<RestaurantMenu>(
      `/api/restaurants/${restaurantId}/menu${toQuery(query)}`,
      { token },
    ),
};

// ---------- Cart ----------

export const cartApi = {
  get: (token: string, restaurantId: string) =>
    request<Cart | null>(`/api/restaurants/${restaurantId}/cart`, { token }),
  addItem: (token: string, restaurantId: string, dishId: string, quantity = 1) =>
    request<Cart>(`/api/restaurants/${restaurantId}/cart/items`, {
      method: "POST",
      token,
      body: { dish_id: dishId, quantity },
    }),
  updateItem: (
    token: string,
    restaurantId: string,
    dishId: string,
    quantity: number,
    version: number,
  ) =>
    request<Cart>(`/api/restaurants/${restaurantId}/cart/items/${dishId}`, {
      method: "PATCH",
      token,
      body: { quantity, version },
    }),
  removeItem: (
    token: string,
    restaurantId: string,
    dishId: string,
    version: number,
  ) =>
    request<Cart>(
      `/api/restaurants/${restaurantId}/cart/items/${dishId}${toQuery({ version })}`,
      { method: "DELETE", token },
    ),
  clear: (token: string, restaurantId: string, version: number) =>
    request<Cart>(
      `/api/restaurants/${restaurantId}/cart${toQuery({ version })}`,
      { method: "DELETE", token },
    ),
};

// ---------- Orders ----------

export const orderApi = {
  preview: (token: string, restaurantId: string, addressId?: string) =>
    request<OrderPreview>(
      `/api/restaurants/${restaurantId}/orders/preview`,
      { method: "POST", token, body: { address_id: addressId ?? null } },
    ),
  place: (
    token: string,
    restaurantId: string,
    confirmationToken: string,
    highValueAcknowledged = false,
  ) =>
    request<PlaceOrderResponse>(`/api/restaurants/${restaurantId}/orders`, {
      method: "POST",
      token,
      body: {
        confirmation_token: confirmationToken,
        high_value_acknowledged: highValueAcknowledged,
      },
    }),
  track: (token: string, orderId: string) =>
    request<Order>(`/api/orders/${orderId}/track`, { token }),
  cancel: (token: string, orderId: string, reason?: string) =>
    request<Order>(`/api/orders/${orderId}/cancel`, {
      method: "POST",
      token,
      body: { reason: reason ?? null },
    }),
};

// ---------- Conversations & chat ----------

export const conversationApi = {
  list: (token: string) => request<Conversation[]>("/api/conversations", { token }),
  get: (token: string, id: string) =>
    request<ConversationDetail>(`/api/conversations/${id}`, { token }),
};

/**
 * Stream one chat turn. Calls `onEvent` for every SSE frame and resolves when
 * the stream ends. Provider/MCP errors arrive as an `error` event, not a throw.
 */
export async function streamChatTurn(
  token: string,
  body: { conversation_id: string | null; message: string },
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${BASE_URL}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok || !response.body) {
    const text = await response.text().catch(() => "");
    throw new ApiError(response.status, text || "The chat request failed.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const parsed = parseFrame(frame);
      if (parsed) onEvent(parsed);
      boundary = buffer.indexOf("\n\n");
    }
  }
}

function parseFrame(frame: string): StreamEvent | null {
  let event = "message";
  const dataLines: string[] = [];

  for (const rawLine of frame.split("\n")) {
    const line = rawLine.trimEnd();
    if (line.startsWith(":")) continue; // keep-alive comment
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }

  if (!dataLines.length) return null;

  try {
    const data = JSON.parse(dataLines.join("\n"));
    if (data && typeof data === "object") {
      return { event, data: data as Record<string, unknown> };
    }
  } catch {
    return null;
  }

  return null;
}
