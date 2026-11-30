import { apiFetch } from "./api";
import { products } from "@/data/products";
import type { AvailabilityFilter, Product, SortOption } from "@/types/product";

// --- API-backed reads (F3) ----------------------------------------------------
//
// The shop grid, home feed and product detail fetch client-side through
// apiFetch so the Bearer token rides along: verified students get
// `discountedPrice` (FR-8) and detail visits record product views (FR-11).

export type ProductSort = Exclude<SortOption, "recommended">;

export interface ProductQuery {
  q?: string;
  category?: string;
  sort?: ProductSort;
  availability?: AvailabilityFilter;
  limit?: number;
  offset?: number;
}

/**
 * GET /api/products → { items, total } (specs/07 item 9). The backend caps
 * `limit` at 100; one page covers the demo catalog.
 */
export async function fetchProducts(
  query: ProductQuery = {},
): Promise<{ items: Product[]; total: number }> {
  const params = new URLSearchParams();
  if (query.q) params.set("q", query.q);
  if (query.category) params.set("category", query.category);
  if (query.sort) params.set("sort", query.sort);
  if (query.availability && query.availability !== "all") {
    params.set("availability", query.availability);
  }
  if (query.limit !== undefined) params.set("limit", String(query.limit));
  if (query.offset !== undefined) params.set("offset", String(query.offset));
  const qs = params.toString();
  const body = await apiFetch<{ items: Product[]; total: number }>(
    `/products${qs ? `?${qs}` : ""}`
  );
  return { items: body.items.map(normalizeProduct), total: body.total };
}

/** GET /api/products/{id} — records a view when authenticated (FR-11). */
export async function fetchProduct(id: string): Promise<Product> {
  return normalizeProduct(
    await apiFetch<Product>(`/products/${encodeURIComponent(id)}`)
  );
}

/** GET /api/products/{id}/similar — same-category items (FR-12, ≤8). */
export async function fetchSimilarProducts(id: string): Promise<Product[]> {
  const items = await apiFetch<Product[]>(
    `/products/${encodeURIComponent(id)}/similar`
  );
  return items.map(normalizeProduct);
}

/** The API sends rating 0 for unrated products; the UI treats absent as none.
 *  A single-image `images` equal to `image` is dropped so the detail gallery
 *  doesn't render the same thumbnail twice. */
export function normalizeProduct(product: Product): Product {
  const images =
    product.images &&
    product.images.length === 1 &&
    product.images[0] === product.image
      ? undefined
      : product.images;
  return {
    ...product,
    images,
    rating: product.rating ? product.rating : undefined,
    reviewCount: product.reviewCount ? product.reviewCount : undefined,
  };
}

// --- Mock catalog reads -------------------------------------------------------
//
// The static signed-out sections (hero collage, bundle banner, featured tabs,
// student-perk banner) and the not-yet-wired surfaces (cart, wishlist, sell —
// F4/F5) still read the mock catalog: specs/04 keeps signed-out visuals
// unchanged. Mock-era ids stay resolvable on the product page via the detail
// view's fallback.

export function getAllProducts(): Product[] {
  return products;
}

export function getProductById(id: string): Product | undefined {
  return products.find((product) => product.id === id);
}

/** Returns products in the same order as the ids passed in. */
export function getProductsByIds(ids: string[]): Product[] {
  const result: Product[] = [];
  for (const id of ids) {
    const product = getProductById(id);
    if (product) result.push(product);
  }
  return result;
}

/** Same-category products first, then other popular products. */
export function getRelatedProducts(product: Product, limit = 4): Product[] {
  const others = products.filter((p) => p.id !== product.id);
  const sameCategory = others.filter((p) => p.category === product.category);
  const rest = others
    .filter((p) => p.category !== product.category)
    .sort((a, b) => (b.popularity ?? 0) - (a.popularity ?? 0));
  return [...sameCategory, ...rest].slice(0, limit);
}
