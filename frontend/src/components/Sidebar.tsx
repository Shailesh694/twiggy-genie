import type { View } from "../App";
import { initials } from "../lib/format";
import { useAuth } from "../state/AuthContext";
import { ConversationHistory } from "./ConversationHistory";
import {
  ChatIcon,
  CompassIcon,
  ReceiptIcon,
  UserIcon,
} from "./icons";

const ITEMS: { key: View; label: string; Icon: typeof ChatIcon }[] = [
  { key: "conversations", label: "Conversations", Icon: ChatIcon },
  { key: "discover", label: "Discover", Icon: CompassIcon },
  { key: "orders", label: "Orders", Icon: ReceiptIcon },
  { key: "profile", label: "Profile", Icon: UserIcon },
];

interface SidebarProps {
  view: View;
  onChange: (view: View) => void;
  cartCount: number;
}

export function Sidebar({ view, onChange }: SidebarProps) {
  const { user, logout } = useAuth();

  return (
    <nav className="sidebar" aria-label="Primary">
      <div className="brand">
        <div className="brand-mark">T</div>
        <div>
          <div className="brand-name">Twiggy Genie</div>
          <div className="brand-sub">Food concierge</div>
        </div>
      </div>

      <div className="nav">
        <div className="nav-label">Menu</div>
        {ITEMS.map(({ key, label, Icon }) => (
          <button
            key={key}
            className={`nav-item${view === key ? " active" : ""}`}
            onClick={() => onChange(key)}
            aria-current={view === key ? "page" : undefined}
          >
            <Icon size={18} />
            {label}
          </button>
        ))}
      </div>

      <div className="nav-label" style={{ paddingBottom: 0 }}>
        History
      </div>
      <ConversationHistory />

      <div className="sidebar-footer">
        <div className="user-chip">
          <div className="avatar">{initials(user?.email ?? "Guest")}</div>
          <div style={{ minWidth: 0 }}>
            <div
              style={{
                fontSize: 13,
                fontWeight: 600,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {user?.email ?? "Guest"}
            </div>
            <div className="faint">Signed in</div>
          </div>
        </div>
        <button className="btn subtle small block" onClick={logout}>
          Sign out
        </button>
      </div>
    </nav>
  );
}
