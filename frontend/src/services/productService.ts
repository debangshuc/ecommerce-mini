import {
  ApiError,
  API_BASE_URL,
  apiFetch,
  clearSession,
  readSession,
  refreshSessionTokens,
} from "./api";
import { products } from "@/data/products";
import type {
  AvailabilityFilter,
  Product,
  ProductReview,
  SortOption,
} from "@/types/product";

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

// --- Sell: manage own listings (FR-14–FR-16) ---------------------------------

export interface ListingInput {
  name: string;
  description: string;
  categorySlug: string;
  price: number;
  stock: number;
  image: string;
}

/** PATCH /api/products/{id} body — seller-only subset update. The backend's
 *  ProductUpdateRequest has no category field, so it's excluded here. */
export type ListingPatch = Partial<Omit<ListingInput, "categorySlug">> & {
  isSold?: boolean;
};

/** GET /api/my/listings — the signed-in seller's listings in any state (FR-15). */
export async function fetchMyListings(): Promise<Product[]> {
  const items = await apiFetch<Product[]>("/my/listings");
  return items.map(normalizeProduct);
}

/** POST /api/products — a validated listing goes live immediately (FR-14/16). */
export async function createListing(input: ListingInput): Promise<Product> {
  return normalizeProduct(
    await apiFetch<Product>("/products", {
      method: "POST",
      body: JSON.stringify(input),
    })
  );
}

/** PATCH /api/products/{id} — seller-only subset update (price/stock/isSold/…). */
export async function updateListing(
  id: string,
  patch: ListingPatch
): Promise<Product> {
  return normalizeProduct(
    await apiFetch<Product>(`/products/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    })
  );
}

/** DELETE /api/products/{id} — seller-only hard delete (order history safe). */
export async function deleteListing(id: string): Promise<void> {
  await apiFetch<{ ok?: boolean }>(`/products/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

// --- Reviews (specs/03; FR-20/FR-21) -----------------------------------------

/** GET /api/products/{id}/reviews — public, newest-first. */
export async function fetchProductReviews(id: string): Promise<ProductReview[]> {
  const body = await apiFetch<{ items: ProductReview[] }>(
    `/products/${encodeURIComponent(id)}/reviews`
  );
  return body.items;
}

/** POST /api/products/{id}/reviews — buyer-only (server enforces FR-20). */
export async function submitProductReview(
  id: string,
  input: { rating: number; comment?: string }
): Promise<ProductReview> {
  return apiFetch<ProductReview>(`/products/${encodeURIComponent(id)}/reviews`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * POST /api/uploads/image (multipart, ≤5 MB) → the public Storage URL.
 * Raw fetch: apiFetch always sends JSON content-type, which would break the
 * multipart boundary. On 401 the session is refreshed once (shared refresher)
 * and the request retried with the fresh token; failure clears the session.
 */
export async function uploadImage(file: File): Promise<string> {
  const parseError = async (response: Response): Promise<ApiError> => {
    let detail = response.statusText;
    try {
      const parsed: unknown = await response.json();
      if (
        typeof parsed === "object" &&
        parsed !== null &&
        typeof (parsed as { detail?: unknown }).detail === "string"
      ) {
        detail = (parsed as { detail: string }).detail;
      }
    } catch {
      // Non-JSON error body — keep the status text.
    }
    return new ApiError(detail, response.status);
  };

  const send = (token: string | null) => {
    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const body = new FormData();
    body.append("file", file);
    return fetch(`${API_BASE_URL}/uploads/image`, {
      method: "POST",
      headers,
      body,
    });
  };

  const session = readSession();
  let response = await send(session?.accessToken ?? null);
  if (response.status === 401 && session) {
    const refreshed = await refreshSessionTokens();
    if (!refreshed) {
      clearSession();
      throw new ApiError("Your session expired — log in again.", 401);
    }
    response = await send(refreshed.accessToken);
  }
  if (!response.ok) throw await parseError(response);

  const data = (await response.json()) as { url?: unknown };
  if (typeof data.url !== "string") {
    throw new ApiError("Upload succeeded but returned no URL", response.status);
  }
  return data.url;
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
