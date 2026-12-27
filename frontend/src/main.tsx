import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import { AuthProvider } from "./state/AuthContext";
import { CartProvider } from "./state/CartContext";
import { ConversationProvider } from "./state/ConversationContext";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthProvider>
      <CartProvider>
        <ConversationProvider>
          <App />
        </ConversationProvider>
      </CartProvider>
    </AuthProvider>
  </StrictMode>,
);
