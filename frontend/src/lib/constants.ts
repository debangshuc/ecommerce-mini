export const SITE_NAME = "CampusCart";

export const FREE_DELIVERY_THRESHOLD = 499; // ₹
export const DELIVERY_CHARGE = 49; // ₹

export const STORAGE_KEYS = {
  cart: "campuscart_cart",
  wishlist: "campuscart_wishlist",
  orders: "campuscart_orders",
  user: "campuscart_user",
  accounts: "campuscart_accounts",
  listings: "campuscart_listings",
  session: "campuscart_session",
} as const;

/** One-time migration guard: clear mock-era local data when the API-backed
 *  version first loads (old mock IDs don't match backend UUIDs). */
export const DATA_VERSION_KEY = "campuscart_data_v2";

export const NAV_LINKS = [
  { label: "Shop", href: "/" },
  { label: "Buy & Sell", href: "/marketplace" },
  { label: "My Orders", href: "/orders" },
] as const;

export const PLACEHOLDER_IMAGE = "/images/placeholder.svg";