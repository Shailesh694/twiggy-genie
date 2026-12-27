import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { ApiError, cartApi } from "../lib/api";
import type { Cart } from "../lib/types";
import { useAuth } from "./AuthContext";

interface CartState {
  cart: Cart | null;
  restaurantId: string | null;
  loading: boolean;
  busy: boolean;
  error: string | null;
  load: (restaurantId: string) => Promise<void>;
  addItem: (restaurantId: string, dishId: string, quantity?: number) => Promise<void>;
  setQuantity: (dishId: string, quantity: number) => Promise<void>;
  removeItem: (dishId: string) => Promise<void>;
  clear: () => Promise<void>;
  refresh: () => Promise<void>;
  reset: () => void;
}

const CartContext = createContext<CartState | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const { token } = useAuth();
  const [cart, setCart] = useState<Cart | null>(null);
  const [restaurantId, setRestaurantId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const requireToken = useCallback((): string => {
    if (!token) throw new Error("Not authenticated");
    return token;
  }, [token]);

  const load = useCallback(
    async (rid: string) => {
      setRestaurantId(rid);
      setLoading(true);
      setError(null);
      try {
        const result = await cartApi.get(requireToken(), rid);
        setCart(result);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not load the cart.");
      } finally {
        setLoading(false);
      }
    },
    [requireToken],
  );

  const refresh = useCallback(async () => {
    if (!restaurantId) return;
    await load(restaurantId);
  }, [restaurantId, load]);

  // A version conflict means another request changed the cart; reload it
  // rather than mutating from a stale baseline.
  const handleConflict = useCallback(
    async (err: unknown) => {
      if (err instanceof ApiError && err.status === 409 && restaurantId) {
        await load(restaurantId);
        return;
      }
      throw err;
    },
    [restaurantId, load],
  );

  const addItem = useCallback(
    async (rid: string, dishId: string, quantity = 1) => {
      setBusy(true);
      setError(null);
      try {
        const result = await cartApi.addItem(requireToken(), rid, dishId, quantity);
        setRestaurantId(rid);
        setCart(result);
      } catch (err) {
        await handleConflict(err);
        setError(err instanceof Error ? err.message : "Could not add that dish.");
      } finally {
        setBusy(false);
      }
    },
    [requireToken, handleConflict],
  );

  const setQuantity = useCallback(
    async (dishId: string, quantity: number) => {
      if (!restaurantId || !cart) return;
      setBusy(true);
      setError(null);
      try {
        const result = await cartApi.updateItem(
          requireToken(),
          restaurantId,
          dishId,
          quantity,
          cart.version,
        );
        setCart(result);
      } catch (err) {
        await handleConflict(err);
        setError(err instanceof Error ? err.message : "Could not update the cart.");
      } finally {
        setBusy(false);
      }
    },
    [restaurantId, cart, requireToken, handleConflict],
  );

  const removeItem = useCallback(
    async (dishId: string) => {
      if (!restaurantId || !cart) return;
      setBusy(true);
      setError(null);
      try {
        const result = await cartApi.removeItem(
          requireToken(),
          restaurantId,
          dishId,
          cart.version,
        );
        setCart(result);
      } catch (err) {
        await handleConflict(err);
        setError(err instanceof Error ? err.message : "Could not update the cart.");
      } finally {
        setBusy(false);
      }
    },
    [restaurantId, cart, requireToken, handleConflict],
  );

  const clear = useCallback(async () => {
    if (!restaurantId || !cart) return;
    setBusy(true);
    setError(null);
    try {
      const result = await cartApi.clear(requireToken(), restaurantId, cart.version);
      setCart(result);
    } catch (err) {
      await handleConflict(err);
      setError(err instanceof Error ? err.message : "Could not clear the cart.");
    } finally {
      setBusy(false);
    }
  }, [restaurantId, cart, requireToken, handleConflict]);

  const reset = useCallback(() => {
    setCart(null);
    setRestaurantId(null);
    setError(null);
  }, []);

  const value = useMemo<CartState>(
    () => ({
      cart,
      restaurantId,
      loading,
      busy,
      error,
      load,
      addItem,
      setQuantity,
      removeItem,
      clear,
      refresh,
      reset,
    }),
    [
      cart,
      restaurantId,
      loading,
      busy,
      error,
      load,
      addItem,
      setQuantity,
      removeItem,
      clear,
      refresh,
      reset,
    ],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart(): CartState {
  const context = useContext(CartContext);
  if (!context) throw new Error("useCart must be used within CartProvider");
  return context;
}
