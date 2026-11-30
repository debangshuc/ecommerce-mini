"use client";

import { Suspense, useEffect, useState } from "react";
import { BundleBanner } from "@/components/home/BundleBanner";
import { FeaturedCollections } from "@/components/home/FeaturedCollections";
import { FeaturedTabs } from "@/components/home/FeaturedTabs";
import { HeroSection } from "@/components/home/HeroSection";
import { NewsletterSection } from "@/components/home/NewsletterSection";
import { RecommendedSection } from "@/components/home/RecommendedSection";
import { StudentPerkBanner } from "@/components/home/StudentPerkBanner";
import { WhyShop } from "@/components/home/WhyShop";
import { LoadingSpinner } from "@/components/ui/LoadingSpinner";
import { ShopContent } from "@/components/product/ShopContent";
import { useAuth } from "@/context/AuthContext";
import { getAllProducts } from "@/services/productService";
import { fetchFeedProducts } from "@/services/feedService";
import type { Product } from "@/types/product";

export default function HomePage() {
  const { user } = useAuth();
  // The static sections keep the mock catalog (specs/04 anti-regression);
  // the personalized feed and the shop fetch from the API client-side.
  const products = getAllProducts();

  const [feed, setFeed] = useState<Product[] | null>(null);

  useEffect(() => {
    if (!user) {
      setFeed(null);
      return;
    }
    let cancelled = false;
    fetchFeedProducts()
      .then((items) => {
        if (!cancelled) setFeed(items);
      })
      .catch(() => {
        if (!cancelled) setFeed(null); // mock fallback on failure
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  return (
    <>
      <HeroSection />
      <StudentPerkBanner />
      <RecommendedSection products={feed ?? undefined} />
      <FeaturedTabs products={products} />
      <BundleBanner />

      {/* The unified shop: categories, search, filters, sort and listing */}
      <section id="shop" className="scroll-mt-20">
        <Suspense
          fallback={
            <div className="grid min-h-[24rem] place-items-center">
              <LoadingSpinner size="lg" label="Loading shop" />
            </div>
          }
        >
          <ShopContent />
        </Suspense>
      </section>

      <FeaturedCollections />
      <WhyShop />
      <NewsletterSection />
    </>
  );
}
