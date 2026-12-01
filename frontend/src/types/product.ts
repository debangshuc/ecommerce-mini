export interface Product {
  id: string;
  name: string;
  description: string;
  price: number; // regular price
  discountedPrice?: number; // student price (college-email users only)
  category: string; // matches Category.slug
  image: string;
  images?: string[]; // extra gallery images (optional)
  stock: number;
  rating?: number;
  reviewCount?: number;
  popularity?: number; // mock value used for "Popularity" sorting
  brand?: string;
  tags?: string[];
  /** Set by the backend when the seller marks the listing sold (FR-15/16). */
  isSold?: boolean;
  /** Per-listing view count — only on /my/listings payloads (Stretch, FR-15). */
  viewCount?: number;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  description: string;
  image: string;
  accent: "lavender" | "sky" | "peach" | "mint";
}

export type SortOption =
  | "recommended"
  | "popularity"
  | "price-asc"
  | "price-desc"
  | "name-asc";

export type AvailabilityFilter = "all" | "in-stock";

/** A product review (specs/03 GET/POST /products/{id}/reviews; FR-20/21). */
export interface ProductReview {
  id: string;
  userName: string;
  rating: number; // 1–5
  comment: string | null;
  createdAt: string; // ISO timestamp
}