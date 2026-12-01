"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronRight, SearchX } from "lucide-react";
import { getCategoryName } from "@/data/categories";
import {
  fetchProduct,
  fetchSimilarProducts,
  getProductById,
  getRelatedProducts,
} from "@/services/productService";
import { EmptyState } from "@/components/ui/EmptyState";
import { SectionHeading } from "@/components/ui/SectionHeading";
import { ProductCard } from "@/components/product/ProductCard";
import { ProductDetails } from "@/components/product/ProductDetails";
import { ReviewsSection } from "@/components/product/ReviewsSection";
import { LoadingSpinner } from "@/components/ui/LoadingSpinner";
import type { Product } from "@/types/product";

/**
 * Client-side product detail (specs/04): the authenticated fetch records the
 * view (FR-11) and carries discountedPrice (FR-8). Mock-era links from the
 * static home sections fall back to the mock catalog until F4/F5 re-point
 * them, so signed-out browsing keeps working.
 */
export function ProductDetailView({ id }: { id: string }) {
  const [product, setProduct] = useState<Product | null>(null);
  const [related, setRelated] = useState<Product[]>([]);
  const [loading, setLoading] = useState(true);
  /** True when the API fetch failed and we fell back to the mock catalog —
   *  those pages render for legacy links only and can't be reviewed. */
  const [isMock, setIsMock] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      setLoading(true);
      setProduct(null);
      setRelated([]);
      setIsMock(false);
      try {
        const [fetched, similar] = await Promise.all([
          fetchProduct(id),
          fetchSimilarProducts(id).catch(() => [] as Product[]),
        ]);
        if (cancelled) return;
        setProduct(fetched);
        setRelated(similar.slice(0, 4));
      } catch {
        if (cancelled) return;
        const fallback = getProductById(id);
        if (fallback) {
          setIsMock(true);
          setProduct(fallback);
          setRelated(getRelatedProducts(fallback, 4));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    run();
    return () => {
      cancelled = true;
    };
  }, [id]);

  if (loading) {
    return (
      <div className="container-page py-16">
        <LoadingSpinner size="lg" label="Loading product" />
      </div>
    );
  }

  if (!product) {
    return (
      <div className="container-page py-16">
        <EmptyState
          icon={SearchX}
          title="Product not found"
          description="This product doesn't exist or may have been removed."
          actionLabel="Back to Shop"
          actionHref="/#shop"
        />
      </div>
    );
  }

  return (
    <div className="container-page py-8 lg:py-12">
      <nav aria-label="Breadcrumb" className="mb-6">
        <ol className="flex flex-wrap items-center gap-1.5 text-sm text-ink-muted">
          <li>
            <Link href="/#shop" className="hover:text-lavender-700">
              Shop
            </Link>
          </li>
          <ChevronRight size={14} aria-hidden="true" />
          <li>
            <Link
              href={`/?category=${product.category}#shop`}
              className="hover:text-lavender-700"
            >
              {getCategoryName(product.category)}
            </Link>
          </li>
          <ChevronRight size={14} aria-hidden="true" />
          <li aria-current="page" className="line-clamp-1 font-semibold text-ink">
            {product.name}
          </li>
        </ol>
      </nav>

      <ProductDetails product={product} />

      {/* Mock-fallback pages (legacy links) aren't real products — no reviews. */}
      {!isMock && (
        <ReviewsSection key={product.id} productId={product.id} />
      )}

      {related.length > 0 && (
        <section className="mt-16 lg:mt-24">
          <SectionHeading
            title="Related Products"
            subtitle="Other items students buy with this."
          />
          <div className="mt-8 grid grid-cols-2 gap-4 sm:gap-6 lg:grid-cols-4">
            {related.map((item) => (
              <ProductCard key={item.id} product={item} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
