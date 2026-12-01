"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/context/AuthContext";
import { fetchMyListings } from "@/services/productService";

/**
 * Ids of the signed-in user's own listings. The cart and checkout use this to
 * flag lines the buyer cannot order (FR-25 self-purchase block) — the API
 * payloads carry no seller id, so ownership is resolved via /my/listings.
 */
export function useOwnListingIds(): Set<string> {
  const { user, isHydrated } = useAuth();
  const [ids, setIds] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!isHydrated || !user) {
      setIds(new Set());
      return;
    }
    let cancelled = false;
    fetchMyListings()
      .then((items) => {
        if (!cancelled) setIds(new Set(items.map((product) => product.id)));
      })
      .catch(() => {
        if (!cancelled) setIds(new Set()); // guard is best-effort; server still enforces
      });
    return () => {
      cancelled = true;
    };
  }, [user, isHydrated]);

  return ids;
}
