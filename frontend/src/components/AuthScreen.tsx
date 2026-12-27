import { useState, type FormEvent } from "react";

import { messageFromError } from "../lib/api";
import { useAuth } from "../state/AuthContext";

const DIETS = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
];

export function AuthScreen() {
  const { login, signup } = useAuth();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [diet, setDiet] = useState("veg");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (mode === "login") {
        await login(email.trim(), password);
      } else {
        await signup(email.trim(), password, diet);
      }
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-screen">
      <div className="auth-art">
        <div className="brand">
          <div className="brand-mark">T</div>
          <div>
            <div className="brand-name" style={{ color: "#fff" }}>
              Twiggy Genie
            </div>
            <div className="brand-sub" style={{ color: "rgba(255,255,255,0.8)" }}>
              Food concierge
            </div>
          </div>
        </div>
        <div>
          <div className="kicker">Order by conversation</div>
          <h1>Good food, found for you.</h1>
        </div>
        <p className="quote">
          Discover restaurants, build your cart and check out with an AI
          concierge that respects your diet and allergies.
        </p>
      </div>

      <div className="auth-form-wrap">
        <form className="auth-form" onSubmit={onSubmit}>
          <h2>{mode === "login" ? "Welcome back" : "Create your account"}</h2>
          <p className="sub">
            {mode === "login"
              ? "Sign in to continue ordering with Genie."
              : "Set up your taste profile to get better recommendations."}
          </p>

          {error && <div className="banner error" style={{ marginBottom: 14 }}>{error}</div>}

          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              className="input"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="you@example.com"
            />
          </div>

          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              className="input"
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              required
              minLength={8}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="At least 8 characters"
            />
          </div>

          {mode === "signup" && (
            <div className="field">
              <label htmlFor="diet">Dietary preference</label>
              <select
                id="diet"
                className="select"
                value={diet}
                onChange={(event) => setDiet(event.target.value)}
              >
                {DIETS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          <button className="btn primary block" type="submit" disabled={busy}>
            {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
          </button>

          <p className="auth-switch">
            {mode === "login" ? "New to Twiggy Genie?" : "Already have an account?"}{" "}
            <button
              type="button"
              className="link"
              onClick={() => {
                setMode(mode === "login" ? "signup" : "login");
                setError(null);
              }}
            >
              {mode === "login" ? "Create an account" : "Sign in"}
            </button>
          </p>
        </form>
      </div>
    </div>
  );
}
