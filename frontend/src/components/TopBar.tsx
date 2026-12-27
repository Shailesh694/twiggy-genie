import type { View } from "../App";
import { CartIcon, ChatIcon, CompassIcon, ReceiptIcon, UserIcon } from "./icons";

interface TopBarProps {
  view: View;
  cartCount: number;
  onOpenCart: () => void;
  onNavigate: (view: View) => void;
}

const NAV: { key: View; label: string; Icon: typeof ChatIcon }[] = [
  { key: "conversations", label: "Chat", Icon: ChatIcon },
  { key: "discover", label: "Discover", Icon: CompassIcon },
  { key: "orders", label: "Orders", Icon: ReceiptIcon },
  { key: "profile", label: "Profile", Icon: UserIcon },
];

export function TopBar({ view, cartCount, onOpenCart, onNavigate }: TopBarProps) {
  return (
    <header className="topbar">
      <div className="brand-mark" style={{ width: 30, height: 30, fontSize: 17 }}>
        T
      </div>
      <div className="brand-name">Twiggy Genie</div>

      <div className="topbar-actions">
        <div style={{ display: "flex", gap: 2 }}>
          {NAV.map(({ key, label, Icon }) => (
            <button
              key={key}
              className={`nav-item${view === key ? " active" : ""}`}
              onClick={() => onNavigate(key)}
              aria-label={label}
              style={{ padding: 8 }}
            >
              <Icon size={18} />
            </button>
          ))}
        </div>
        <button className="icon-btn" onClick={onOpenCart} aria-label="Open cart">
          <span style={{ position: "relative", display: "grid", placeItems: "center" }}>
            <CartIcon size={18} />
            {cartCount > 0 && (
              <span
                style={{
                  position: "absolute",
                  top: -8,
                  right: -10,
                  background: "var(--terracotta)",
                  color: "#fff",
                  borderRadius: 999,
                  fontSize: 10,
                  fontWeight: 700,
                  padding: "1px 5px",
                }}
              >
                {cartCount}
              </span>
            )}
          </span>
        </button>
      </div>
    </header>
  );
}
