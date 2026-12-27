export function toNumber(value: string | number | null | undefined): number {
  if (value === null || value === undefined) return 0;
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

export function formatCurrency(value: string | number | null | undefined): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(toNumber(value));
}

export function formatRating(value: string | number): string {
  return toNumber(value).toFixed(1);
}

/** Render price_band (1–4) as a restrained ₹–₹₹₹₹ indicator. */
export function priceBand(value: number): string {
  const band = Math.min(Math.max(value, 1), 4);
  return "₹".repeat(band);
}

export function vegTypeLabel(vegType: string): string {
  switch (vegType) {
    case "veg":
      return "Veg";
    case "egg":
      return "Egg";
    case "nonveg":
      return "Non-veg";
    default:
      return vegType;
  }
}

export function dietLabel(diet: string): string {
  switch (diet) {
    case "veg":
      return "Vegetarian";
    case "jain":
      return "Jain";
    case "eggetarian":
      return "Eggetarian";
    case "nonveg":
      return "Non-vegetarian";
    default:
      return diet;
  }
}

export function relativeTime(iso: string | null): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  const diff = Date.now() - then;
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** Deterministic warm gradient for image-less restaurant cards. */
export function cuisineGradient(cuisine: string): string {
  const palettes = [
    "linear-gradient(135deg, #F6C9A8 0%, #E4573D 100%)",
    "linear-gradient(135deg, #F4D9A0 0%, #C98A3C 100%)",
    "linear-gradient(135deg, #CDE0C9 0%, #7E9B80 100%)",
    "linear-gradient(135deg, #F3C3B2 0%, #B25B44 100%)",
    "linear-gradient(135deg, #E8D5C4 0%, #A87C5F 100%)",
  ];
  let hash = 0;
  for (let i = 0; i < cuisine.length; i += 1) {
    hash = (hash * 31 + cuisine.charCodeAt(i)) % 997;
  }
  return palettes[hash % palettes.length];
}
