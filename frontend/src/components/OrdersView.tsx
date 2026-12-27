import { useCallback, useEffect, useState } from "react";

import { messageFromError, orderApi } from "../lib/api";
import { formatCurrency, relativeTime } from "../lib/format";
import { listRecentOrders, type RecentOrder } from "../lib/recentOrders";
import type { Order } from "../lib/types";
import { useAuth } from "../state/AuthContext";
import { AlertIcon, ReceiptIcon, RefreshIcon } from "./icons";

const PIPELINE = [
  { key: "PLACED", label: "Placed" },
  { key: "ACCEPTED", label: "Accepted" },
  { key: "PREPARING", label: "Preparing" },
  { key: "OUT_FOR_DELIVERY", label: "On the way" },
  { key: "DELIVERED", label: "Delivered" },
];

export function OrdersView() {
  const { token } = useAuth();
  const [orders, setOrders] = useState<RecentOrder[]>([]);
  const [selected, setSelected] = useState<Order | null>(null);
  const [lookupId, setLookupId] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const recent = listRecentOrders();
    setOrders(recent);
    if (recent.length > 0) {
      void track(recent[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const track = useCallback(
    async (orderId: string) => {
      if (!token || !orderId.trim()) return;
      setLoading(true);
      setError(null);
      try {
        setSelected(await orderApi.track(token, orderId.trim()));
      } catch (err) {
        setError(messageFromError(err));
        setSelected(null);
      } finally {
        setLoading(false);
      }
    },
    [token],
  );

  const cancel = useCallback(
    async (orderId: string) => {
      if (!token) return;
      setLoading(true);
      setError(null);
      try {
        setSelected(await orderApi.cancel(token, orderId, "Changed my mind"));
        setOrders(listRecentOrders());
      } catch (err) {
        setError(messageFromError(err));
      } finally {
        setLoading(false);
      }
    },
    [token],
  );

  const currentIndex = selected ? PIPELINE.findIndex((s) => s.key === selected.status) : -1;
  const cancelled = selected?.status === "CANCELLED";

  return (
    <div className="content">
      <div className="view-header">
        <div>
          <h1>Orders</h1>
          <p>Track the orders you have placed.</p>
        </div>
        <button
          className="btn ghost small"
          onClick={() => selected && void track(selected.id)}
          disabled={!selected || loading}
        >
          <RefreshIcon size={15} /> Refresh
        </button>
      </div>

      <div className="row" style={{ marginBottom: 16 }}>
        <input
          className="input"
          placeholder="Track any order by its ID…"
          value={lookupId}
          onChange={(event) => setLookupId(event.target.value)}
        />
        <button
          className="btn ghost"
          style={{ flex: "0 0 auto" }}
          onClick={() => void track(lookupId)}
          disabled={!lookupId.trim() || loading}
        >
          Track
        </button>
      </div>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 260px) minmax(0, 1fr)",
          gap: 20,
        }}
      >
        <div className="stack" style={{ gap: 8 }}>
          <div className="section-title">Placed this session</div>
          {orders.length === 0 ? (
            <div className="banner info">
              <ReceiptIcon size={16} />
              <span>No orders placed here yet. Your next order will appear here.</span>
            </div>
          ) : (
            orders.map((order) => (
              <button
                key={order.id}
                className={`nav-item${selected?.id === order.id ? " active" : ""}`}
                style={{ width: "100%" }}
                onClick={() => void track(order.id)}
              >
                <div style={{ minWidth: 0, textAlign: "left", flex: 1 }}>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>
                    {order.restaurant_name}
                  </div>
                  <div className="faint">
                    {formatCurrency(order.total_amount)} ·{" "}
                    {relativeTime(order.placed_at)}
                  </div>
                </div>
              </button>
            ))
          )}
        </div>

        <div>
          {!selected ? (
            <div className="empty-state" style={{ minHeight: 240 }}>
              <div className="glyph">
                <ReceiptIcon size={22} />
              </div>
              <strong>Select an order</strong>
              <p style={{ margin: 0, fontSize: 13.5 }}>
                Choose an order to see its live status.
              </p>
            </div>
          ) : (
            <div className="stack">
              <div
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--radius-lg)",
                  background: "var(--surface)",
                  padding: 20,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                  }}
                >
                  <div>
                    <h3 style={{ fontSize: 18 }}>{selected.restaurant_name}</h3>
                    <div className="faint">
                      {formatCurrency(selected.total_amount)} ·{" "}
                      {relativeTime(selected.placed_at)}
                    </div>
                  </div>
                  <span
                    className={`badge${
                      cancelled
                        ? " terra"
                        : selected.status === "DELIVERED"
                          ? " sage"
                          : " outline"
                    }`}
                  >
                    {selected.status.replace(/_/g, " ").toLowerCase()}
                  </span>
                </div>

                {!cancelled && (
                  <div
                    style={{
                      display: "flex",
                      gap: 6,
                      marginTop: 18,
                      flexWrap: "wrap",
                    }}
                  >
                    {PIPELINE.map((step, index) => (
                      <div
                        key={step.key}
                        style={{
                          flex: 1,
                          minWidth: 84,
                          textAlign: "center",
                          fontSize: 11.5,
                        }}
                      >
                        <div
                          style={{
                            height: 6,
                            borderRadius: 999,
                            background:
                              index <= currentIndex
                                ? "var(--terracotta)"
                                : "var(--surface-3)",
                            marginBottom: 8,
                          }}
                        />
                        <span
                          className={index <= currentIndex ? "" : "faint"}
                          style={{ fontWeight: index === currentIndex ? 700 : 500 }}
                        >
                          {step.label}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {cancelled && selected.cancellation_reason && (
                  <div className="banner warn" style={{ marginTop: 16 }}>
                    <AlertIcon size={16} />
                    <span>Cancelled: {selected.cancellation_reason}</span>
                  </div>
                )}
              </div>

              <div
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--radius-lg)",
                  background: "var(--surface)",
                  padding: 20,
                }}
              >
                <div className="section-title">Items</div>
                <div className="stack" style={{ gap: 8 }}>
                  {selected.items.map((item, index) => (
                    <div className="total-row" key={`${item.dish_id}-${index}`}>
                      <span>
                        {item.quantity} × {item.dish_name}
                      </span>
                      <span>{formatCurrency(item.line_total)}</span>
                    </div>
                  ))}
                </div>
                <div className="total-row grand" style={{ marginTop: 12 }}>
                  <span>Total</span>
                  <span>{formatCurrency(selected.total_amount)}</span>
                </div>
              </div>

              {!cancelled && selected.status === "PLACED" && (
                <button
                  className="btn ghost"
                  onClick={() => void cancel(selected.id)}
                  disabled={loading}
                >
                  Cancel order
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
