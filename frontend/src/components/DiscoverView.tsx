import { useCallback, useEffect, useState } from "react";

import { catalogApi, messageFromError, type RestaurantQuery } from "../lib/api";
import {
  cuisineGradient,
  formatCurrency,
  priceBand,
  vegTypeLabel,
} from "../lib/format";
import type { RestaurantMenu, RestaurantSearchItem } from "../lib/types";
import { useAuth } from "../state/AuthContext";
import { useCart } from "../state/CartContext";
import {
  AlertIcon,
  ArrowLeftIcon,
  CheckIcon,
  ClockIcon,
  PlusIcon,
  SearchIcon,
  StarIcon,
} from "./icons";

const CITIES = ["", "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];

interface DiscoverViewProps {
  restaurantId: string | null;
  onSelectRestaurant: (restaurantId: string) => void;
  onBack: () => void;
}

interface QuickFilter {
  key: string;
  label: string;
  apply: (query: RestaurantQuery) => void;
  active: (query: RestaurantQuery) => boolean;
}

const QUICK_FILTERS: QuickFilter[] = [
  {
    key: "veg",
    label: "Vegetarian",
    apply: (q) => {
      q.veg_only = true;
    },
    active: (q) => q.veg_only === true,
  },
  {
    key: "fast",
    label: "Fast delivery",
    apply: (q) => {
      q.max_eta_minutes = 30;
    },
    active: (q) => q.max_eta_minutes === 30,
  },
  {
    key: "top",
    label: "Top rated",
    apply: (q) => {
      q.min_rating = 4.2;
    },
    active: (q) => q.min_rating === 4.2,
  },
  {
    key: "budget",
    label: "Budget",
    apply: (q) => {
      q.max_price_band = 2;
    },
    active: (q) => q.max_price_band === 2,
  },
];

export function DiscoverView({
  restaurantId,
  onSelectRestaurant,
  onBack,
}: DiscoverViewProps) {
  return restaurantId ? (
    <MenuPane restaurantId={restaurantId} onBack={onBack} />
  ) : (
    <SearchPane onSelectRestaurant={onSelectRestaurant} />
  );
}

function SearchPane({
  onSelectRestaurant,
}: {
  onSelectRestaurant: (restaurantId: string) => void;
}) {
  const { token } = useAuth();
  const [query, setQuery] = useState<RestaurantQuery>({ limit: 24 });
  const [text, setText] = useState("");
  const [city, setCity] = useState("");
  const [results, setResults] = useState<RestaurantSearchItem[]>([]);
  const [resolvedCity, setResolvedCity] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const response = await catalogApi.searchRestaurants(token, {
        ...query,
        q: text.trim() || undefined,
        city: city || undefined,
      });
      setResults(response.results);
      setResolvedCity(response.city);
    } catch (err) {
      setError(messageFromError(err));
      setResults([]);
    } finally {
      setLoading(false);
    }
  }, [token, query, text, city]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 250);
    return () => clearTimeout(timeout);
  }, [load]);

  const toggleFilter = (filter: QuickFilter) => {
    setQuery((prev) => {
      const next: RestaurantQuery = { ...prev, limit: 24 };
      if (filter.active(prev)) {
        // Clear by rebuilding from a clean base.
        const base: RestaurantQuery = { limit: 24 };
        for (const other of QUICK_FILTERS) {
          if (other.key !== filter.key && other.active(prev)) other.apply(base);
        }
        return base;
      }
      filter.apply(next);
      return next;
    });
  };

  return (
    <div className="content">
      <div className="view-header">
        <div>
          <h1>Discover</h1>
          <p>
            {resolvedCity
              ? `Restaurants delivering to ${resolvedCity}`
              : "Find your next meal"}
          </p>
        </div>
        <select
          className="select"
          style={{ maxWidth: 180 }}
          value={city}
          onChange={(event) => setCity(event.target.value)}
          aria-label="City"
        >
          {CITIES.map((option) => (
            <option key={option || "near"} value={option}>
              {option || "Near my address"}
            </option>
          ))}
        </select>
      </div>

      <div className="search-input">
        <SearchIcon size={18} />
        <input
          className="input"
          placeholder="Search restaurants or cuisines…"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </div>

      <div className="filter-bar">
        {QUICK_FILTERS.map((filter) => (
          <button
            key={filter.key}
            className={`chip${filter.active(query) ? " active" : ""}`}
            onClick={() => toggleFilter(filter)}
          >
            {filter.label}
          </button>
        ))}
      </div>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}

      {loading ? (
        <div className="grid-cards">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="skeleton" style={{ height: 236 }} />
          ))}
        </div>
      ) : results.length === 0 ? (
        <div className="empty-state">
          <div className="glyph">
            <SearchIcon size={22} />
          </div>
          <strong>No restaurants found</strong>
          <p style={{ margin: 0, fontSize: 13.5 }}>
            Try clearing a filter or searching a different cuisine.
          </p>
        </div>
      ) : (
        <div className="grid-cards">
          {results.map((restaurant) => (
            <RestaurantCard
              key={restaurant.id}
              restaurant={restaurant}
              onOpen={() => onSelectRestaurant(restaurant.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function RestaurantCard({
  restaurant,
  onOpen,
}: {
  restaurant: RestaurantSearchItem;
  onOpen: () => void;
}) {
  return (
    <article
      className="restaurant-card"
      onClick={onOpen}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") onOpen();
      }}
    >
      <div className="rc-media" style={{ background: cuisineGradient(restaurant.cuisine) }}>
        {restaurant.name.slice(0, 1)}
        <span className={`badge rc-open ${restaurant.is_open_now ? "sage" : ""}`}>
          <span className="dot" />
          {restaurant.is_open_now ? "Open" : "Closed"}
        </span>
        <span className="badge rc-eta">
          <ClockIcon size={12} /> {restaurant.eta_minutes} min
        </span>
      </div>
      <div className="rc-body">
        <div className="rc-title">
          <h3>{restaurant.name}</h3>
          <span className="rc-rating">
            <StarIcon size={13} /> {Number(restaurant.rating).toFixed(1)}
          </span>
        </div>
        <div className="rc-meta">
          <span>{restaurant.cuisine}</span>·<span>{restaurant.city}</span>·
          <span>{priceBand(restaurant.price_band)}</span>
        </div>
        <div className="rc-meta">
          <span>{restaurant.eligible_dish_count} dishes match your profile</span>
        </div>
        <div className="rc-tags">
          <span className="badge outline">~{restaurant.distance_km.toFixed(1)} km</span>
          <span className="badge outline">{restaurant.open_hours}</span>
        </div>
      </div>
    </article>
  );
}

interface MenuFilters {
  vegOnly: boolean;
  jainOnly: boolean;
  under300: boolean;
  spicy: boolean;
  eligible: boolean;
}

function MenuPane({
  restaurantId,
  onBack,
}: {
  restaurantId: string;
  onBack: () => void;
}) {
  const { token } = useAuth();
  const { addItem, busy, cart } = useCart();
  const [filters, setFilters] = useState<MenuFilters>({
    vegOnly: false,
    jainOnly: false,
    under300: false,
    spicy: false,
    eligible: false,
  });
  const [menu, setMenu] = useState<RestaurantMenu | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addedDish, setAddedDish] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      setMenu(
        await catalogApi.menu(token, restaurantId, {
          veg_type: filters.vegOnly ? "veg" : undefined,
          jain_friendly: filters.jainOnly ? true : undefined,
          max_price: filters.under300 ? 300 : undefined,
          max_spice_level: filters.spicy ? 5 : undefined,
          only_eligible: filters.eligible ? true : undefined,
          limit: 100,
        }),
      );
    } catch (err) {
      setError(messageFromError(err));
      setMenu(null);
    } finally {
      setLoading(false);
    }
  }, [token, restaurantId, filters]);

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = (key: keyof MenuFilters) =>
    setFilters((prev) => ({ ...prev, [key]: !prev[key] }));

  const onAdd = async (dishId: string) => {
    await addItem(restaurantId, dishId, 1);
    setAddedDish(dishId);
    setTimeout(() => setAddedDish((current) => (current === dishId ? null : current)), 1200);
  };

  const restaurant = menu?.restaurant;

  return (
    <div className="content">
      <div className="view-header">
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <button className="icon-btn" onClick={onBack} aria-label="Back to discover">
            <ArrowLeftIcon size={17} />
          </button>
          <div>
            <h1>{restaurant?.name ?? "Menu"}</h1>
            <p>
              {restaurant
                ? `${restaurant.cuisine} · ${restaurant.city} · ${Number(
                    restaurant.rating,
                  ).toFixed(1)}★`
                : "Loading menu…"}
            </p>
          </div>
        </div>
      </div>

      <div className="filter-bar">
        <button
          className={`chip${filters.vegOnly ? " active" : ""}`}
          onClick={() => toggle("vegOnly")}
        >
          Vegetarian
        </button>
        <button
          className={`chip${filters.jainOnly ? " active" : ""}`}
          onClick={() => toggle("jainOnly")}
        >
          Jain
        </button>
        <button
          className={`chip${filters.under300 ? " active" : ""}`}
          onClick={() => toggle("under300")}
        >
          Under ₹300
        </button>
        <button
          className={`chip${filters.spicy ? " active" : ""}`}
          onClick={() => toggle("spicy")}
        >
          Spicy
        </button>
        <button
          className={`chip${filters.eligible ? " active" : ""}`}
          onClick={() => toggle("eligible")}
        >
          Matches my profile
        </button>
      </div>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}

      {cart && cart.restaurant_id !== restaurantId && (
        <div className="banner warn" style={{ marginBottom: 16 }}>
          <AlertIcon size={16} />
          <span>
            Adding this dish will start a new cart for {restaurant?.name ?? "this restaurant"}.
          </span>
        </div>
      )}

      {loading ? (
        <div className="dish-list">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="skeleton" style={{ height: 62 }} />
          ))}
        </div>
      ) : menu && menu.items.length > 0 ? (
        <div className="dish-list">
          {menu.items.map((dish) => (
            <div
              className={`dish-row${dish.profile_eligible ? "" : " ineligible"}`}
              key={dish.id}
            >
              <span className={`veg-mark ${dish.veg_type}`} aria-hidden="true" />
              <div className="dish-main">
                <div className="dish-name">
                  {dish.name}
                  {dish.jain_friendly && <span className="badge sage">Jain</span>}
                </div>
                <div className="dish-meta">
                  <span>{vegTypeLabel(dish.veg_type)}</span>·
                  <span>{formatCurrency(dish.price)}</span>·
                  <span>{dish.spice_level} spice</span>·
                  <span>
                    <StarIcon size={11} /> {Number(dish.rating).toFixed(1)}
                  </span>·
                  <span>{dish.prep_minutes} min</span>
                </div>
                <div className="dish-meta">
                  {dish.allergen_assessment === "DECLARED_CONFLICT" ? (
                    <span className="badge terra">Allergen conflict</span>
                  ) : dish.allergen_assessment === "NO_DECLARED_CONFLICT" ? (
                    <span className="badge sage">Allergen-safe</span>
                  ) : (
                    <span className="badge outline">Allergens unspecified</span>
                  )}
                  {!dish.profile_eligible && (
                    <span className="badge outline">Not in your profile</span>
                  )}
                </div>
              </div>
              <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6 }}>
                <span className="dish-price">{formatCurrency(dish.price)}</span>
                <button
                  className="btn primary small"
                  onClick={() => void onAdd(dish.id)}
                  disabled={busy}
                >
                  {addedDish === dish.id ? (
                    <>
                      <CheckIcon size={14} /> Added
                    </>
                  ) : (
                    <>
                      <PlusIcon size={14} /> Add
                    </>
                  )}
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="empty-state">
          <div className="glyph">
            <SearchIcon size={22} />
          </div>
          <strong>No dishes match these filters</strong>
          <p style={{ margin: 0, fontSize: 13.5 }}>
            Try turning off a filter to see more options.
          </p>
        </div>
      )}
    </div>
  );
}
