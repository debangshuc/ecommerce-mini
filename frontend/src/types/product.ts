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