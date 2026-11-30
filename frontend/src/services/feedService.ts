/**
 * Feed service — typed calls to the backend feed endpoints (specs/03).
 */

import { apiFetch } from "./api";
import { normalizeProduct } from "./productService";
import type { Product } from "@/types/product";

/**
 * Personalized feed (FR-10): picked categories blended with recently-viewed
 * ones; popularity fallback when signed out. Excludes sold/zero-stock items
 * (FR-16). The backend caps limit at 100.
 */
export async function fetchFeedProducts(limit = 24): Promise<Product[]> {
  const items = await apiFetch<Product[]>(`/feed/products?limit=${limit}`);
  return items.map(normalizeProduct);
}
