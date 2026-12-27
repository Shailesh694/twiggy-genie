// TypeScript mirrors of the Twiggy Genie backend response schemas.
// Keep these in sync with backend/app/schemas/*.

export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type VegType = "veg" | "egg" | "nonveg";

export interface UserPublic {
  id: string;
  email: string;
  diet: string;
  preferred_budget: string | number | null;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
  user: UserPublic;
}

export interface Profile {
  user_id: string;
  diet: string;
  preferred_budget: string | number | null;
  updated_at: string;
}

export interface Address {
  id: string;
  label: string;
  address_line1: string;
  address_line2: string | null;
  locality: string | null;
  city: string;
  state: string | null;
  postal_code: string | null;
  country: string;
  lat: string | number;
  lng: string | number;
  is_default: boolean;
  is_active: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface RestaurantSearchItem {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: string | number;
  price_band: number;
  open_hours: string;
  is_open_now: boolean;
  eligible_dish_count: number;
  distance_km: number;
  estimated_prep_minutes: number;
  travel_minutes: number;
  eta_minutes: number;
}

export interface RestaurantSearchResponse {
  city: string;
  distance_origin: "default_address" | "city_centroid";
  total: number;
  limit: number;
  offset: number;
  results: RestaurantSearchItem[];
}

export interface MenuRestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: string | number;
  is_open_now: boolean;
  open_hours: string;
}

export interface MenuDish {
  id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  price: string | number;
  prep_minutes: number;
  rating: string | number;
  allergen_info_status: "DECLARED" | "UNSPECIFIED";
  declared_allergens: string[];
  allergen_assessment: "UNKNOWN" | "DECLARED_CONFLICT" | "NO_DECLARED_CONFLICT";
  diet_compatible: boolean;
  profile_eligible: boolean;
}

export interface RestaurantMenu {
  restaurant: MenuRestaurantSummary;
  total_items: number;
  limit: number;
  offset: number;
  items: MenuDish[];
}

export interface CartItem {
  dish_id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  quantity: number;
  unit_price: string | number;
  line_total: string | number;
  allergen_info_status: "DECLARED" | "UNSPECIFIED";
  declared_allergens: string[];
  allergen_assessment: "UNKNOWN" | "DECLARED_CONFLICT" | "NO_DECLARED_CONFLICT";
  diet_compatible: boolean;
  profile_eligible: boolean;
}

export interface Cart {
  id: string;
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  status: "ACTIVE";
  version: number;
  item_count: number;
  total_quantity: number;
  subtotal: string | number;
  created_at: string;
  updated_at: string;
  items: CartItem[];
}

export interface OrderPreviewItem {
  dish_id: string;
  dish_name: string;
  veg_type: string;
  jain_friendly: boolean;
  quantity: number;
  unit_price: string | number;
  line_total: string | number;
  prep_minutes: number;
  allergen_info_status: string;
  declared_allergens: string[];
}

export interface OrderPreviewAddress {
  id: string;
  label: string;
  address_line1: string;
  address_line2: string | null;
  locality: string | null;
  city: string;
  state: string | null;
  postal_code: string | null;
  country: string;
  is_synthetic: boolean;
}

export interface OrderPreview {
  confirmation_id: string;
  confirmation_token: string;
  created_at: string;
  expires_at: string;
  cart_id: string;
  cart_version: number;
  restaurant_id: string;
  restaurant_name: string;
  delivery_address: OrderPreviewAddress;
  items: OrderPreviewItem[];
  item_count: number;
  total_quantity: number;
  subtotal: string | number;
  total_amount: string | number;
  requires_high_value_acknowledgement: boolean;
  confirmation_message: string;
}

export interface OrderItemSnapshot {
  dish_id: string;
  dish_name: string;
  veg_type: string;
  jain_friendly: boolean;
  quantity: number;
  unit_price: string | number;
  line_total: string | number;
  prep_minutes: number;
  allergen_info_status: string;
  declared_allergens: string[];
}

export interface Order {
  id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  items: OrderItemSnapshot[];
  delivery_address: OrderPreviewAddress;
  subtotal: string | number;
  total_amount: string | number;
  placed_at: string;
  accepted_at: string | null;
  preparing_at: string | null;
  out_for_delivery_at: string | null;
  delivered_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  next_transition_at: string | null;
  events: {
    from_status: string | null;
    to_status: string;
    source: string;
    note: string | null;
    occurred_at: string;
  }[];
}

export interface PlaceOrderResponse {
  state: "AWAITING_HIGH_VALUE_ACK" | "PLACED";
  confirmation_id: string;
  message: string;
  order: Order | null;
}

export interface Conversation {
  id: string;
  title: string | null;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
  last_message_at: string | null;
}

export interface ConversationMessage {
  id: string;
  sequence: number;
  role: string;
  content: string | null;
  tool_call_id: string | null;
  tool_name: string | null;
  provider: string | null;
  model: string | null;
  created_at: string;
}

export interface ConversationDetail {
  conversation: Conversation;
  messages: ConversationMessage[];
}

export interface ChatToolEvent {
  tool: string;
  status: string;
}

export interface ChatTurnResponse {
  conversation_id: string;
  message: string;
  created: boolean;
  tool_events: ChatToolEvent[];
}

/** One decoded Server-Sent Event from POST /api/chat/stream. */
export interface StreamEvent {
  event: string;
  data: Record<string, unknown>;
}
