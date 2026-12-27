# Twiggy Genie — Web

A premium food-discovery and AI-ordering marketplace for the Twiggy Genie
backend. Built with Vite + React + TypeScript and no UI framework, so the
bundle stays small and dependency-light.

## What it does

- **Discover** — search and filter real restaurants from
  `GET /api/restaurants` (vegetarian, fast delivery, top rated, budget) and
  browse real menus with dietary and allergen assessments.
- **Genie chat** — a streaming concierge backed by `POST /api/chat/stream`.
  Assistant text, visible MCP tool activity and expandable tool results are
  rendered from the actual streamed events.
- **Live cart** — quantities, subtotal, order preview and an explicit,
  two-step confirmation for high-value orders, driven by the authenticated
  cart and order endpoints.
- **Orders** — track orders by id via `GET /api/orders/{id}/track`.
- **Profile** — diet, budget, allergens and delivery addresses.

All displayed restaurant, menu, cart and order data comes from the backend.
Nothing is mocked, and AI-driven commerce goes through the backend's
authenticated MCP client — the browser never talks to MCP directly.

## Configuration

Copy `.env.example` to `.env` if you need to point at a non-proxied backend:

```
VITE_API_BASE_URL=
```

Leave it empty to use the Vite dev proxy (see `vite.config.ts`), which
forwards `/api` to `http://127.0.0.1:8000`.

## Development

```bash
npm install
npm run dev      # http://localhost:5173
```

Start the backend separately (default `http://127.0.0.1:8000`) so the proxy
has something to reach.

## Build

```bash
npm run typecheck
npm run build    # output in dist/
npm run preview
```

Deploy `dist/` behind the same origin as the API, or set `VITE_API_BASE_URL`
to the API origin and enable CORS on the backend.
