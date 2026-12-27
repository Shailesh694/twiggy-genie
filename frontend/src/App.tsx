import { useCallback, useEffect, useState } from "react";

import { AuthScreen } from "./components/AuthScreen";
import { CartPanel } from "./components/CartPanel";
import { ChatView } from "./components/ChatView";
import { DiscoverView } from "./components/DiscoverView";
import { OrdersView } from "./components/OrdersView";
import { ProfileView } from "./components/ProfileView";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { useAuth } from "./state/AuthContext";
import { useCart } from "./state/CartContext";

export type View = "conversations" | "discover" | "orders" | "profile";

export default function App() {
  const { token, ready } = useAuth();
  const { cart, load } = useCart();
  const [view, setView] = useState<View>("conversations");
  const [openRestaurantId, setOpenRestaurantId] = useState<string | null>(null);
  const [cartOpen, setCartOpen] = useState(false);

  // A cart is scoped to a restaurant; restore whichever cart is active when
  // the menu is opened from a chat recommendation.
  const openRestaurant = useCallback(
    (restaurantId: string) => {
      setOpenRestaurantId(restaurantId);
      setView("discover");
      void load(restaurantId);
    },
    [load],
  );

  useEffect(() => {
    if (!token) {
      setOpenRestaurantId(null);
    }
  }, [token]);

  if (!ready) {
    return <div className="empty-state">Loading Twiggy Genie…</div>;
  }

  if (!token) {
    return <AuthScreen />;
  }

  const cartBadge = cart?.total_quantity ?? 0;

  return (
    <div className="app-shell">
      <Sidebar view={view} onChange={setView} cartCount={cartBadge} />

      <div className="main">
        <TopBar
          view={view}
          cartCount={cartBadge}
          onOpenCart={() => setCartOpen(true)}
          onNavigate={setView}
        />

        {view === "conversations" && <ChatView onOpenRestaurant={openRestaurant} />}
        {view === "discover" && (
          <DiscoverView
            restaurantId={openRestaurantId}
            onSelectRestaurant={openRestaurant}
            onBack={() => setOpenRestaurantId(null)}
          />
        )}
        {view === "orders" && <OrdersView />}
        {view === "profile" && <ProfileView />}
      </div>

      <aside className="cart-rail" aria-label="Cart">
        <CartPanel />
      </aside>

      {cartOpen && (
        <div className="sheet-backdrop" onClick={() => setCartOpen(false)}>
          <div className="sheet" onClick={(event) => event.stopPropagation()}>
            <CartPanel onClose={() => setCartOpen(false)} />
          </div>
        </div>
      )}
    </div>
  );
}
