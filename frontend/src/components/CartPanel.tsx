import { useCallback, useState } from "react";

import { messageFromError, orderApi } from "../lib/api";
import { formatCurrency, vegTypeLabel } from "../lib/format";
import { recordOrder } from "../lib/recentOrders";
import type { Order, OrderPreview } from "../lib/types";
import { useAuth } from "../state/AuthContext";
import { useCart } from "../state/CartContext";
import { AlertIcon, CartIcon, CheckIcon, CloseIcon, MinusIcon, PlusIcon } from "./icons";

interface CartPanelProps {
  onClose?: () => void;
}

/**
 * Live cart, order preview and explicit checkout.
 *
 * The UI never claims an order was placed until the backend returns
 * state "PLACED"; a high-value order stays in AWAITING_HIGH_VALUE_ACK until a
 * second, deliberate acknowledgement is sent.
 */
export function CartPanel({ onClose }: CartPanelProps) {
  const { token } = useAuth();
  const {
    cart,
    restaurantId,
    loading,
    busy,
    error,
    setQuantity,
    removeItem,
    clear,
    refresh,
  } = useCart();

  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [placing, setPlacing] = useState(false);
  const [placingError, setPlacingError] = useState<string | null>(null);
  const [placedOrder, setPlacedOrder] = useState<Order | null>(null);
  const [awaitingAck, setAwaitingAck] = useState(false);

  const resetCheckout = useCallback(() => {
    setPreview(null);
    setPlacingError(null);
    setAwaitingAck(false);
  }, []);

  const beginCheckout = useCallback(async () => {
    if (!token || !restaurantId) return;
    setPlacing(true);
    setPlacingError(null);
    setPlacedOrder(null);
    try {
      const result = await orderApi.preview(token, restaurantId);
      setPreview(result);
      setAwaitingAck(false);
    } catch (err) {
      setPlacingError(messageFromError(err));
    } finally {
      setPlacing(false);
    }
  }, [token, restaurantId]);

  const confirmOrder = useCallback(
    async (acknowledge: boolean) => {
      if (!token || !restaurantId || !preview) return;
      setPlacing(true);
      setPlacingError(null);
      try {
        const result = await orderApi.place(
          token,
          restaurantId,
          preview.confirmation_token,
          acknowledge,
        );
        if (result.state === "AWAITING_HIGH_VALUE_ACK") {
          setAwaitingAck(true);
        } else if (result.order) {
          recordOrder(result.order);
          setPlacedOrder(result.order);
          setPreview(null);
          void refresh();
        }
      } catch (err) {
        setPlacingError(messageFromError(err));
      } finally {
        setPlacing(false);
      }
    },
    [token, restaurantId, preview, refresh],
  );

  if (placedOrder) {
    return (
      <div className="cart-body">
        <div className="banner info" style={{ alignItems: "center" }}>
          <CheckIcon size={18} />
          <div>
            <strong>Order placed</strong>
            <div style={{ marginTop: 2, fontSize: 12.5 }}>
              {placedOrder.restaurant_name} · {formatCurrency(placedOrder.total_amount)}
            </div>
          </div>
        </div>
        <div style={{ fontSize: 13 }} className="muted">
          Track your order from the Orders tab. The restaurant will confirm
          shortly.
        </div>
        <button className="btn ghost block" onClick={() => setPlacedOrder(null)}>
          Back to cart
        </button>
      </div>
    );
  }

  if (!cart) {
    return (
      <div className="empty-state">
        <div className="glyph">
          <CartIcon size={24} />
        </div>
        <strong>Your cart is empty</strong>
        <p style={{ margin: 0, fontSize: 13.5, maxWidth: 220 }}>
          Open a restaurant and add a dish, or ask Genie to build an order for
          you.
        </p>
      </div>
    );
  }

  return (
    <>
      <div className="cart-head">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <h2>Your order</h2>
          {onClose && (
            <button className="icon-btn" onClick={onClose} aria-label="Close cart">
              <CloseIcon size={16} />
            </button>
          )}
        </div>
        <div className="faint" style={{ marginTop: 4 }}>
          {cart.restaurant_name} · {cart.item_count} item
          {cart.item_count === 1 ? "" : "s"}
        </div>
      </div>

      <div className="cart-body">
        {error && <div className="banner error">{error}</div>}

        {loading ? (
          <div className="stack">
            <div className="skeleton" style={{ height: 44 }} />
            <div className="skeleton" style={{ height: 44 }} />
          </div>
        ) : (
          cart.items.map((item) => (
            <div className="cart-item" key={item.dish_id}>
              <div className="ci-main">
                <div className="ci-name">{item.name}</div>
                <div className="ci-price">
                  {formatCurrency(item.unit_price)} · {vegTypeLabel(item.veg_type)}
                </div>
              </div>
              <div className="qty-stepper">
                <button
                  onClick={() =>
                    item.quantity > 1
                      ? void setQuantity(item.dish_id, item.quantity - 1)
                      : void removeItem(item.dish_id)
                  }
                  disabled={busy}
                  aria-label={`Decrease ${item.name}`}
                >
                  <MinusIcon size={14} />
                </button>
                <span aria-label={`Quantity ${item.quantity}`}>{item.quantity}</span>
                <button
                  onClick={() => void setQuantity(item.dish_id, item.quantity + 1)}
                  disabled={busy || item.quantity >= 99}
                  aria-label={`Increase ${item.name}`}
                >
                  <PlusIcon size={14} />
                </button>
              </div>
            </div>
          ))
        )}
      </div>

      <div className="cart-foot">
        <div className="total-row">
          <span>Subtotal</span>
          <span>{formatCurrency(cart.subtotal)}</span>
        </div>
        <div className="total-row grand">
          <span>Total</span>
          <span>{formatCurrency(cart.subtotal)}</span>
        </div>

        <button
          className="btn primary block"
          onClick={() => void beginCheckout()}
          disabled={placing || busy || cart.items.length === 0}
        >
          {placing ? "Preparing…" : "Review & place order"}
        </button>

        <button
          className="btn subtle small block"
          onClick={() => void clear()}
          disabled={busy}
        >
          Clear cart
        </button>
      </div>

      {(preview || placingError) && (
        <div className="modal-backdrop" onClick={resetCheckout}>
          <div className="modal" onClick={(event) => event.stopPropagation()}>
            <div className="modal-head">
              <h2>Confirm your order</h2>
              <button
                className="icon-btn"
                onClick={resetCheckout}
                aria-label="Cancel checkout"
              >
                <CloseIcon size={16} />
              </button>
            </div>

            <div className="modal-body">
              {placingError && (
                <div className="banner error" style={{ marginBottom: 12 }}>
                  <AlertIcon size={16} />
                  <span>{placingError}</span>
                </div>
              )}

              {preview && (
                <>
                  <div className="stack" style={{ gap: 10, marginBottom: 14 }}>
                    {preview.items.map((item) => (
                      <div className="total-row" key={item.dish_id}>
                        <span>
                          {item.quantity} × {item.dish_name}
                        </span>
                        <span>{formatCurrency(item.line_total)}</span>
                      </div>
                    ))}
                  </div>

                  <div className="total-row" style={{ marginBottom: 10 }}>
                    <span>Delivering to</span>
                    <span style={{ textAlign: "right", maxWidth: 200 }}>
                      {preview.delivery_address.label} —{" "}
                      {preview.delivery_address.address_line1},{" "}
                      {preview.delivery_address.city}
                    </span>
                  </div>

                  <div className="total-row grand" style={{ marginBottom: 14 }}>
                    <span>Total</span>
                    <span>{formatCurrency(preview.total_amount)}</span>
                  </div>

                  {awaitingAck ? (
                    <div className="banner warn" style={{ marginBottom: 12 }}>
                      <AlertIcon size={16} />
                      <span>
                        This is a high-value order. Confirm the amount once more
                        to place it.
                      </span>
                    </div>
                  ) : preview.requires_high_value_acknowledgement ? (
                    <div className="banner warn" style={{ marginBottom: 12 }}>
                      <AlertIcon size={16} />
                      <span>
                        This order requires a two-step confirmation. You will be
                        asked to acknowledge it again.
                      </span>
                    </div>
                  ) : null}

                  <button
                    className="btn primary block"
                    onClick={() => void confirmOrder(awaitingAck)}
                    disabled={placing}
                  >
                    {placing
                      ? "Placing…"
                      : awaitingAck
                        ? "Acknowledge & place order"
                        : preview.requires_high_value_acknowledgement
                          ? "Continue to confirmation"
                          : "Place order"}
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
