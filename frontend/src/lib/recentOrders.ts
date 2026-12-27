import type { Order } from "./types";

/**
 * The backend exposes order tracking by id but no list endpoint, so the app
 * remembers the identifiers of orders placed in this browser. Only real,
 * backend-confirmed orders are ever stored.
 */
const KEY = "twiggy.recentOrders";

export interface RecentOrder {
  id: string;
  restaurant_name: string;
  total_amount: string | number;
  placed_at: string;
  status: string;
}

export function recordOrder(order: Order): void {
  const existing = listRecentOrders().filter((item) => item.id !== order.id);
  const next: RecentOrder[] = [
    {
      id: order.id,
      restaurant_name: order.restaurant_name,
      total_amount: order.total_amount,
      placed_at: order.placed_at,
      status: order.status,
    },
    ...existing,
  ].slice(0, 25);

  localStorage.setItem(KEY, JSON.stringify(next));
}

export function listRecentOrders(): RecentOrder[] {
  const raw = localStorage.getItem(KEY);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as RecentOrder[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function isKnownOrder(id: string): boolean {
  return listRecentOrders().some((item) => item.id === id);
}
