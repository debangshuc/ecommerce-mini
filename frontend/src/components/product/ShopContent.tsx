"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  ChevronLeft,
  ChevronRight,
  Search,
  SearchX,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { categories, getCategoryName } from "@/data/categories";
import { useAuth } from "@/context/AuthContext";
import {
  fetchProducts,
  type ProductQuery,
} from "@/services/productService";
import { fetchFeedProducts } from "@/services/feedService";
import { PLACEHOLDER_IMAGE } from "@/lib/constants";
import { getUnitPrice } from "@/lib/utils";
import type { Category, Product, SortOption } from "@/types/product";
import { Button } from "@/components/ui/Button";
import { LoadingSpinner } from "@/components/ui/LoadingSpinner";
import { CategoryCard } from "@/components/home/CategoryCard";
import { ProductCard } from "@/components/product/ProductCard";
import {
  DEFAULT_FILTERS,
  FilterPanel,
  type FilterState,
} from "@/components/product/FilterPanel";
import { MobileFilterDrawer } from "@/components/product/MobileFilterDrawer";

const SORT_OPTIONS: { value: SortOption; label: string }[] = [
  { value: "popularity", label: "Popularity" },
  { value: "price-asc", label: "Price: Low to High" },
  { value: "price-desc", label: "Price: High to Low" },
  { value: "name-asc", label: "Name: A to Z" },
];

const RECOMMENDED_OPTION: { value: SortOption; label: string } = {
  value: "recommended",
  label: "Recommended for you",
};

/** The backend caps limit at 100 (specs/03) — one page covers the catalog. */
const PAGE_SIZE = 100;
const FEED_LIMIT = 100;
const SEARCH_DEBOUNCE_MS = 300;

const ALL_TILE: Category = {
  id: "all",
  name: "All Products",
  slug: "all",
  description: "Everything in the store",
  image: categories[0]?.image ?? PLACEHOLDER_IMAGE,
  accent: "lavender",
};

function resolveCategory(slug: string | null): string {
  return slug && categories.some((c) => c.slug === slug) ? slug : "all";
}

export function ShopContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isStudent } = useAuth();

  const urlQuery = searchParams.get("q") ?? "";
  const urlCategory = resolveCategory(searchParams.get("category"));

  const [query, setQuery] = useState(urlQuery);
  const [category, setCategory] = useState(urlCategory);
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS);
  const [sort, setSort] = useState<SortOption>("popularity");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const sortTouched = useRef(false);

  const categoryRowRef = useRef<HTMLDivElement>(null);
  const [categoryScroll, setCategoryScroll] = useState({
    left: false,
    right: false,
  });

  // The hidden-scrollbar tile row always overflows; mouse users can't wheel
  // it sideways, so chevron buttons + an edge fade make the scroll reachable.
  const updateCategoryScroll = useCallback(() => {
    const row = categoryRowRef.current;
    if (!row) return;
    setCategoryScroll({
      left: row.scrollLeft > 4,
      right: row.scrollLeft + row.clientWidth < row.scrollWidth - 4,
    });
  }, []);

  useEffect(() => {
    updateCategoryScroll();
    const row = categoryRowRef.current;
    if (!row) return;
    row.addEventListener("scroll", updateCategoryScroll, { passive: true });
    window.addEventListener("resize", updateCategoryScroll);
    return () => {
      row.removeEventListener("scroll", updateCategoryScroll);
      window.removeEventListener("resize", updateCategoryScroll);
    };
  }, [updateCategoryScroll]);

  const scrollCategories = (direction: 1 | -1) => {
    const row = categoryRowRef.current;
    if (!row) return;
    row.scrollBy({
      left: direction * row.clientWidth * 0.8,
      behavior: "smooth",
    });
  };

  const [catalog, setCatalog] = useState<Product[]>([]);
  const [items, setItems] = useState<Product[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  // Server search follows the search box with a small debounce.
  const [debouncedQuery, setDebouncedQuery] = useState(urlQuery);
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [query]);

  // Follow changes made from outside (navbar search, footer links, hero buttons).
  useEffect(() => {
    setQuery(urlQuery);
    setCategory(urlCategory);
  }, [urlQuery, urlCategory]);

  // Signed-in shoppers default to the personalized feed (FR-10).
  useEffect(() => {
    if (user && !sortTouched.current) {
      setSort("recommended");
    }
    if (!user) {
      setSort((prev) => (prev === "recommended" ? "popularity" : prev));
    }
  }, [user]);

  // Unfiltered counts for the category tiles (one cheap request).
  useEffect(() => {
    let cancelled = false;
    fetchProducts({ limit: PAGE_SIZE })
      .then(({ items: all }) => {
        if (!cancelled) setCatalog(all);
      })
      .catch(() => {
        // Tiles fall back to zero counts; the results fetch reports failures.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Results: the four sorts go to GET /products (server-side q, category,
  // availability per specs/07 item 9); "recommended" uses the personalized
  // feed endpoint. Refetched when the session resolves so verified students
  // get discountedPrice.
  useEffect(() => {
    let cancelled = false;
    async function run() {
      setLoading(true);
      try {
        if (sort === "recommended") {
          const feed = await fetchFeedProducts(FEED_LIMIT);
          if (cancelled) return;
          setItems(feed);
          setTotal(feed.length);
        } else {
          const q: ProductQuery = { limit: PAGE_SIZE, sort };
          if (debouncedQuery.trim()) q.q = debouncedQuery.trim();
          if (category !== "all") q.category = category;
          if (filters.inStockOnly) q.availability = "in-stock";
          let { items: page, total: serverTotal } = await fetchProducts(q);
          // Server q covers name+description only (FR-13). When it finds
          // nothing, rescue tokens that only match brand/category-labels
          // with one q-less fetch — the client post-filter narrows it.
          if (!page.length && q.q) {
            const wider = await fetchProducts({ ...q, q: undefined });
            page = wider.items;
            serverTotal = wider.total;
          }
          if (cancelled) return;
          setItems(page);
          setTotal(serverTotal);
        }
        setLoadFailed(false);
      } catch {
        if (!cancelled) {
          setItems([]);
          setTotal(0);
          setLoadFailed(true);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    run();
    return () => {
      cancelled = true;
    };
  }, [debouncedQuery, category, filters.inStockOnly, sort, user, reloadKey]);

  // Post-filters for what the API can't express: min/max price and brand /
  // category-label tokens (specs/07 item 9). On the feed path this also
  // applies the search + category narrowing client-side.
  const visibleProducts = useMemo(() => {
    const tokens = debouncedQuery.toLowerCase().split(/\s+/).filter(Boolean);
    const min = filters.minPrice === "" ? null : Number(filters.minPrice);
    const max = filters.maxPrice === "" ? null : Number(filters.maxPrice);

    return items.filter((product) => {
      const price = getUnitPrice(product, isStudent);
      if (category !== "all" && product.category !== category) return false;
      if (min !== null && !Number.isNaN(min) && price < min) return false;
      if (max !== null && !Number.isNaN(max) && price > max) return false;
      if (filters.inStockOnly && product.stock <= 0) return false;
      if (tokens.length > 0) {
        const haystack = [
          product.name,
          product.description,
          product.brand ?? "",
          product.category.replace(/-/g, " "),
        ]
          .join(" ")
          .toLowerCase();
        if (!tokens.every((token) => haystack.includes(token))) return false;
      }
      return true;
    });
  }, [items, debouncedQuery, category, filters, isStudent]);

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const product of catalog) {
      counts[product.category] = (counts[product.category] ?? 0) + 1;
    }
    return counts;
  }, [catalog]);

  const activeFilterCount =
    (filters.minPrice !== "" || filters.maxPrice !== "" ? 1 : 0) +
    (filters.inStockOnly ? 1 : 0);

  const handleCategorySelect = (slug: string) => {
    setCategory(slug);
    const params = new URLSearchParams(searchParams.toString());
    if (slug === "all") params.delete("category");
    else params.set("category", slug);
    const qs = params.toString();
    router.replace(qs ? `/?${qs}` : "/", { scroll: false });
  };

  const handleSortChange = (value: SortOption) => {
    sortTouched.current = true;
    setSort(value);
  };

  const handleClear = () => {
    setQuery("");
    setCategory("all");
    setFilters(DEFAULT_FILTERS);
    router.replace("/", { scroll: false });
  };

  const sortOptions = user
    ? [RECOMMENDED_OPTION, ...SORT_OPTIONS]
    : SORT_OPTIONS;

  const filterPanel = (
    <FilterPanel filters={filters} onChange={setFilters} onClear={handleClear} />
  );

  return (
    <div className="container-page py-12 lg:py-16">
      <header>
        <p className="mb-2 text-xs font-bold uppercase tracking-widest text-lavender-600">
          Shop
        </p>
        <h2 className="text-3xl font-bold sm:text-4xl">Shop All Stationery</h2>
        <p className="mt-2 max-w-2xl text-ink-soft">
          Pick a category, search, and filter or sort to find exactly what your
          semester needs.
        </p>
      </header>

      {/* Category tiles = category filters */}
      <div className="relative mt-6">
        <div
          role="group"
          aria-label="Filter by category"
          ref={categoryRowRef}
          className="no-scrollbar -mx-4 flex snap-x gap-3 overflow-x-auto px-4 py-2 sm:-mx-1 sm:px-1"
        >
          <CategoryCard
            category={ALL_TILE}
            productCount={catalog.length}
            active={category === "all"}
            onSelect={handleCategorySelect}
          />
          {categories.map((item) => (
            <CategoryCard
              key={item.id}
              category={item}
              productCount={categoryCounts[item.slug] ?? 0}
              active={category === item.slug}
              onSelect={handleCategorySelect}
            />
          ))}
        </div>
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 right-0 hidden w-12 bg-gradient-to-l from-cream to-transparent sm:block"
        />
        {categoryScroll.left && (
          <button
            type="button"
            aria-label="Scroll categories left"
            onClick={() => scrollCategories(-1)}
            className="absolute left-0 top-1/2 z-10 hidden h-9 w-9 -translate-y-1/2 place-items-center rounded-full border border-line bg-white text-ink-soft shadow-soft transition-colors hover:text-lavender-700 sm:grid"
          >
            <ChevronLeft size={16} />
          </button>
        )}
        {categoryScroll.right && (
          <button
            type="button"
            aria-label="Scroll categories right"
            onClick={() => scrollCategories(1)}
            className="absolute right-0 top-1/2 z-10 hidden h-9 w-9 -translate-y-1/2 place-items-center rounded-full border border-line bg-white text-ink-soft shadow-soft transition-colors hover:text-lavender-700 sm:grid"
          >
            <ChevronRight size={16} />
          </button>
        )}
      </div>

      {/* Toolbar */}
      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search
            size={18}
            className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-ink-muted"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search products, brands or categories"
            aria-label="Search products"
            className="h-12 w-full rounded-full border border-line bg-white pl-11 pr-4 text-sm focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100"
          />
        </div>

        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            className="flex-1 lg:hidden"
            onClick={() => setDrawerOpen(true)}
            leftIcon={<SlidersHorizontal size={16} />}
          >
            Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
          </Button>
          <select
            value={sort}
            onChange={(event) => handleSortChange(event.target.value as SortOption)}
            aria-label="Sort products"
            className="h-12 flex-1 rounded-full border border-line bg-white px-4 text-sm font-medium focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100 sm:flex-none"
          >
            {sortOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="mt-8 grid gap-8 lg:grid-cols-[16rem_1fr]">
        <aside className="hidden lg:block">
          <div className="sticky top-24 rounded-3xl border border-line bg-white p-5">
            {filterPanel}
          </div>
        </aside>

        <div>
          {loading ? (
            <div className="grid place-items-center py-24">
              <LoadingSpinner size="lg" label="Loading products" />
            </div>
          ) : visibleProducts.length === 0 ? (
            <div className="mx-auto flex max-w-md flex-col items-center py-16 text-center">
              <span className="grid h-20 w-20 place-items-center rounded-full bg-lavender-100 text-lavender-600">
                <SearchX size={36} strokeWidth={1.6} />
              </span>
              <h3 className="mt-6 text-2xl font-bold">
                {loadFailed ? "Couldn't load products" : "No products found"}
              </h3>
              <p className="mt-2 text-ink-soft">
                {loadFailed
                  ? "The store is waking up or unreachable. Try again in a moment."
                  : "We couldn't find anything matching your search and filters. Try different keywords or clear the filters."}
              </p>
              {loadFailed ? (
                <Button
                  className="mt-6"
                  onClick={() => setReloadKey((key) => key + 1)}
                >
                  Try Again
                </Button>
              ) : (
                <Button className="mt-6" onClick={handleClear}>
                  Clear Filters
                </Button>
              )}
            </div>
          ) : (
            <>
              <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm text-ink-soft" aria-live="polite">
                  Showing{" "}
                  <strong className="text-ink">{visibleProducts.length}</strong>{" "}
                  of {total} products
                  {category !== "all" && <> in {getCategoryName(category)}</>}
                </p>
                {sort === "recommended" && (
                  <p className="flex items-center gap-1.5 text-xs font-semibold text-lavender-700">
                    <Sparkles size={14} /> Sorted by your interests
                  </p>
                )}
              </div>
              <div className="grid grid-cols-2 gap-4 sm:gap-6 xl:grid-cols-3">
                {visibleProducts.map((product) => (
                  <ProductCard key={product.id} product={product} />
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      <MobileFilterDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        resultCount={visibleProducts.length}
      >
        {filterPanel}
      </MobileFilterDrawer>
    </div>
  );
}
