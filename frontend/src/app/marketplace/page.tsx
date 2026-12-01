"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Plus, Search, SearchX, UserRound } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { categories } from "@/data/categories";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api";
import {
  deleteListing,
  fetchMyListings,
  fetchProducts,
  updateListing,
  type ProductQuery,
} from "@/services/productService";
import type { Product, SortOption } from "@/types/product";
import { Button } from "@/components/ui/Button";
import { LoadingSpinner } from "@/components/ui/LoadingSpinner";
import { Modal } from "@/components/ui/Modal";
import { ListingCard } from "@/components/marketplace/ListingCard";
import { ListingForm } from "@/components/marketplace/ListingForm";

type SortKey = Extract<
  SortOption,
  "popularity" | "price-asc" | "price-desc" | "name-asc"
>;

const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: "popularity", label: "Popularity" },
  { value: "price-asc", label: "Price: Low to High" },
  { value: "price-desc", label: "Price: High to Low" },
  { value: "name-asc", label: "Name: A to Z" },
];

/** The backend caps limit at 100 — one page covers the demo catalog. */
const PAGE_SIZE = 100;
const SEARCH_DEBOUNCE_MS = 300;

export default function MarketplacePage() {
  const { user, isHydrated } = useAuth();

  const [items, setItems] = useState<Product[]>([]);
  const [mine, setMine] = useState<Product[]>([]);
  const [mineLoading, setMineLoading] = useState(false);
  const [mineFailed, setMineFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [category, setCategory] = useState<string>("all");
  const [maxPrice, setMaxPrice] = useState("");
  const [sort, setSort] = useState<SortKey>("popularity");
  const [onlyMine, setOnlyMine] = useState(false);

  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Product | null>(null);
  const [notice, setNotice] = useState<{
    text: string;
    tone: "success" | "error";
  } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  // Server search follows the search box with a small debounce.
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [query]);

  // Grid: GET /products (server q/category/sort; sold/zero-stock excluded).
  useEffect(() => {
    let cancelled = false;
    async function run() {
      setLoading(true);
      try {
        const q: ProductQuery = { limit: PAGE_SIZE, sort };
        if (debouncedQuery.trim()) q.q = debouncedQuery.trim();
        if (category !== "all") q.category = category;
        let { items: page } = await fetchProducts(q);
        // Server q covers name+description only (FR-13). When it finds
        // nothing, rescue tokens that only match brand/category labels
        // with one q-less fetch — the client post-filter narrows it.
        if (!page.length && q.q) {
          const wider = await fetchProducts({ ...q, q: undefined });
          page = wider.items;
        }
        if (cancelled) return;
        setItems(page);
        setLoadFailed(false);
      } catch {
        if (!cancelled) {
          setItems([]);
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
  }, [debouncedQuery, category, sort, reloadKey]);

  // Own listings in any state (FR-15) — identifies the owner's cards and
  // powers the "My listings" view.
  useEffect(() => {
    if (!isHydrated || !user) {
      setMine([]);
      setMineLoading(false);
      setMineFailed(false);
      setOnlyMine(false);
      return;
    }
    let cancelled = false;
    setMineLoading(true);
    fetchMyListings()
      .then((rows) => {
        if (!cancelled) {
          setMine(rows);
          setMineFailed(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setMine([]);
          setMineFailed(true);
        }
      })
      .finally(() => {
        if (!cancelled) setMineLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [user, isHydrated, reloadKey]);

  const source = onlyMine ? mine : items;

  const visible = useMemo(() => {
    // Same tokenizer as the backend (products._search_tokens): % and , are
    // stripped from each token so a server match can't be hidden client-side.
    const tokens = debouncedQuery
      .toLowerCase()
      .split(/\s+/)
      .map((token) => token.replace(/%|,/g, "").trim())
      .filter(Boolean);
    const max = maxPrice === "" ? null : Number(maxPrice);

    const filtered = source.filter((product) => {
      if (category !== "all" && product.category !== category) return false;
      if (max !== null && !Number.isNaN(max) && product.price > max) return false;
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

    // My Listings keeps the server's newest-first order — the seller just
    // created or edited items, and a popularity sort would bury fresh ones.
    if (onlyMine) return filtered;

    const byPopularity = (a: Product, b: Product) =>
      (b.popularity ?? 0) - (a.popularity ?? 0);
    return [...filtered].sort((a, b) => {
      switch (sort) {
        case "price-asc":
          return a.price - b.price;
        case "price-desc":
          return b.price - a.price;
        case "name-asc":
          return a.name.localeCompare(b.name);
        default:
          return byPopularity(a, b);
      }
    });
  }, [source, debouncedQuery, category, maxPrice, sort, onlyMine]);

  const mineIds = useMemo(() => new Set(mine.map((p) => p.id)), [mine]);

  const refresh = useCallback(() => setReloadKey((key) => key + 1), []);

  const handleToggleSold = async (product: Product) => {
    setBusyId(product.id);
    try {
      await updateListing(product.id, { isSold: !(product.isSold === true) });
      setNotice({
        text: product.isSold
          ? `"${product.name}" is available again.`
          : `"${product.name}" marked as sold.`,
        tone: "success",
      });
      refresh();
    } catch (error) {
      setNotice({
        text:
          error instanceof ApiError
            ? error.message
            : "Could not update the listing — try again.",
        tone: "error",
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (product: Product) => {
    setBusyId(product.id);
    try {
      await deleteListing(product.id);
      setNotice({ text: `"${product.name}" was deleted.`, tone: "success" });
      refresh();
    } catch (error) {
      setNotice({
        text:
          error instanceof ApiError
            ? error.message
            : "Could not delete the listing — try again.",
        tone: "error",
      });
    } finally {
      setBusyId(null);
    }
  };

  const clearFilters = () => {
    setQuery("");
    setCategory("all");
    setMaxPrice("");
    setSort("popularity");
    setOnlyMine(false);
  };

  const closeForm = () => {
    setShowForm(false);
    setEditing(null);
  };

  if (!isHydrated) {
    return (
      <div className="grid place-items-center py-32">
        <LoadingSpinner size="lg" label="Loading listings" />
      </div>
    );
  }

  const toggleClass = (active: boolean) =>
    cn(
      "inline-flex items-center gap-2 rounded-full border px-4 py-2 text-sm font-semibold transition-colors focus-visible:border-lavender-400 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-lavender-100",
      active
        ? "border-lavender-500 bg-lavender-100 text-lavender-700"
        : "border-line bg-white text-ink-soft hover:border-lavender-400"
    );

  return (
    <div className="container-page py-8 lg:py-12">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <p className="mb-2 text-xs font-bold uppercase tracking-widest text-lavender-600">
            Buy &amp; Sell
          </p>
          <h1 className="text-3xl font-bold sm:text-4xl">
            Second-hand academic essentials
          </h1>
          <p className="mt-2 text-ink-soft">
            Buy stationery and study essentials from fellow students, or list
            your own for the next batch.
          </p>
        </div>
        {user ? (
          <Button
            size="lg"
            onClick={() => {
              setEditing(null);
              setShowForm(true);
            }}
            leftIcon={<Plus size={18} />}
          >
            List an item
          </Button>
        ) : (
          <Button href="/login" size="lg" variant="outline">
            Log in to sell
          </Button>
        )}
      </header>

      {notice && (
        <div
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn(
            "mt-6 flex items-center justify-between gap-3 rounded-2xl px-5 py-3 text-sm font-medium",
            notice.tone === "error"
              ? "bg-peach-100 text-peach-600"
              : "bg-mint-100 text-mint-600"
          )}
        >
          <span>{notice.text}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="font-bold underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Category chips = category filters */}
      <div
        role="group"
        aria-label="Filter by category"
        className="no-scrollbar -mx-4 mt-8 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:px-0"
      >
        {[{ slug: "all", label: "All" }, ...categories.map((c) => ({ slug: c.slug, label: c.name }))].map(
          (item) => (
            <button
              key={item.slug}
              type="button"
              aria-pressed={category === item.slug}
              onClick={() => setCategory(item.slug)}
              className={cn("shrink-0", toggleClass(category === item.slug))}
            >
              {item.label}
            </button>
          )
        )}
      </div>

      {/* Toolbar */}
      <div className="mt-5 grid gap-3 md:grid-cols-[1fr_auto_auto]">
        <div className="relative">
          <Search
            size={18}
            className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-ink-muted"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search listings"
            aria-label="Search listings"
            className="h-12 w-full rounded-full border border-line bg-white pl-11 pr-4 text-sm focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100"
          />
        </div>
        <input
          type="number"
          inputMode="numeric"
          min={0}
          value={maxPrice}
          onChange={(event) => setMaxPrice(event.target.value)}
          placeholder="Max ₹"
          aria-label="Maximum price"
          className="h-12 w-full rounded-full border border-line bg-white px-4 text-sm focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100 md:w-28"
        />
        <select
          value={sort}
          onChange={(event) => setSort(event.target.value as SortKey)}
          aria-label="Sort listings"
          className="h-12 rounded-full border border-line bg-white px-4 text-sm font-medium focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100"
        >
          {SORT_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      {/* Quick toggles */}
      {user && (
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            aria-pressed={onlyMine}
            onClick={() => setOnlyMine((v) => !v)}
            className={toggleClass(onlyMine)}
          >
            <UserRound size={16} /> My listings
          </button>
        </div>
      )}

      {/* Results */}
      <p className="mb-5 mt-6 text-sm text-ink-soft" aria-live="polite">
        Showing <strong className="text-ink">{visible.length}</strong>{" "}
        {visible.length === 1 ? "listing" : "listings"}
        {onlyMine ? " (including sold and out-of-stock items)" : ""}
      </p>

      {(loading && !onlyMine) || (onlyMine && mineLoading && mine.length === 0) ? (
        <div className="grid place-items-center py-20">
          <LoadingSpinner size="lg" label="Loading listings" />
        </div>
      ) : visible.length === 0 ? (
        <div className="mx-auto flex max-w-md flex-col items-center py-14 text-center">
          <span className="grid h-20 w-20 place-items-center rounded-full bg-lavender-100 text-lavender-600">
            <SearchX size={36} strokeWidth={1.6} />
          </span>
          <h2 className="mt-6 text-2xl font-bold">
            {loadFailed
              ? "Couldn't load listings"
              : mineFailed && onlyMine
                ? "Couldn't load your listings"
                : onlyMine
                  ? mine.length > 0
                    ? "No listings match your filters"
                    : "You haven't listed anything yet"
                  : "No listings found"}
          </h2>
          <p className="mt-2 text-ink-soft">
            {loadFailed || (mineFailed && onlyMine)
              ? "The store is waking up or unreachable. Try again in a moment."
              : onlyMine && mine.length === 0
                ? "Sell your old textbooks and tools to students who need them."
                : "Try different keywords or clear the filters."}
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            {loadFailed || (mineFailed && onlyMine) ? (
              <Button onClick={refresh}>Try Again</Button>
            ) : (
              <Button variant="outline" onClick={clearFilters}>
                Clear Filters
              </Button>
            )}
            {user && (
              <Button
                onClick={() => {
                  setEditing(null);
                  setShowForm(true);
                }}
                leftIcon={<Plus size={16} />}
              >
                List an item
              </Button>
            )}
          </div>
        </div>
      ) : (
        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {visible.map((product) => (
            <ListingCard
              key={product.id}
              product={product}
              isOwner={mineIds.has(product.id)}
              busy={busyId === product.id}
              onEdit={(target) => {
                setEditing(target);
                setShowForm(true);
              }}
              onToggleSold={handleToggleSold}
              onDelete={handleDelete}
            />
          ))}
        </div>
      )}

      <Modal
        open={showForm}
        onClose={closeForm}
        title={editing ? "Edit listing" : "List an item for sale"}
        size="lg"
      >
        {showForm && (
          <ListingForm
            listing={editing}
            onDone={closeForm}
            onSaved={() => {
              const wasEdit = editing !== null;
              closeForm();
              setNotice({
                text: wasEdit
                  ? "Listing updated."
                  : "Your listing is now live in Buy & Sell.",
                tone: "success",
              });
              refresh();
            }}
          />
        )}
      </Modal>
    </div>
  );
}
