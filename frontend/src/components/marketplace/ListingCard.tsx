"use client";

import Link from "next/link";
import { CheckCircle2, Pencil, RotateCcw, Trash2 } from "lucide-react";
import type { Product } from "@/types/product";
import { getCategoryName } from "@/data/categories";
import { usePricing } from "@/hooks/usePricing";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { ProductImage } from "@/components/product/ProductImage";
import { ProductPrice } from "@/components/product/ProductPrice";

interface ListingCardProps {
  product: Product;
  isOwner: boolean;
  /** A mutation on this card is in flight — disable its owner actions. */
  busy?: boolean;
  onEdit: (product: Product) => void;
  onToggleSold: (product: Product) => void;
  onDelete: (product: Product) => void;
}

/** A listing in the Buy & Sell grid. Own listings get edit / mark-sold /
 *  delete actions (FR-15); everyone else gets the product page, which carries
 *  the real add-to-cart flow (the mock chat is out of scope, specs/00 decision 10). */
export function ListingCard({
  product,
  isOwner,
  busy = false,
  onEdit,
  onToggleSold,
  onDelete,
}: ListingCardProps) {
  const { getInfo } = usePricing();
  const sold = product.isSold === true;
  const outOfStock = product.stock <= 0;
  const info = getInfo(product);

  const handleDelete = () => {
    if (window.confirm(`Delete "${product.name}"? This can't be undone.`)) {
      onDelete(product);
    }
  };

  return (
    <article className="card-soft flex h-full flex-col overflow-hidden">
      <div className="relative">
        <Link
          href={`/product/${product.id}`}
          aria-label={`View ${product.name}`}
          className="block"
        >
          <ProductImage
            src={product.image}
            alt={product.name}
            className="aspect-[4/3] w-full"
            sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
          />
        </Link>
        {(sold || outOfStock) && (
          <div className="absolute inset-0 grid place-items-center bg-white/70">
            <span className="rounded-full bg-ink px-4 py-1.5 text-sm font-bold text-white">
              {sold ? "Sold" : "Out of stock"}
            </span>
          </div>
        )}
        {isOwner && (
          <span className="absolute right-3 top-3 rounded-full bg-ink px-2.5 py-1 text-xs font-semibold text-white">
            Your listing
          </span>
        )}
        {info.hasDiscount && !sold && !outOfStock && (
          <span className="absolute left-3 top-3 rounded-full bg-mint-500 px-2.5 py-1 text-xs font-bold text-white">
            Student {info.percent}% OFF
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-2 p-5">
        <p className="text-[11px] font-bold uppercase tracking-wider text-ink-muted">
          {getCategoryName(product.category)}
        </p>
        <Link href={`/product/${product.id}`}>
          <h3 className="line-clamp-2 font-sans text-base font-semibold leading-snug transition-colors hover:text-lavender-700">
            {product.name}
          </h3>
        </Link>
        <p className="line-clamp-2 text-sm text-ink-soft">{product.description}</p>

        <ProductPrice product={product} size="md" />

        <p className="text-xs text-ink-muted">
          {sold
            ? "Marked as sold"
            : outOfStock
              ? "No units left"
              : `${product.stock} ${product.stock === 1 ? "unit" : "units"} available`}
          {isOwner && product.viewCount !== undefined &&
            ` · ${product.viewCount} ${product.viewCount === 1 ? "view" : "views"}`}
        </p>

        <div className={cn("mt-auto flex flex-wrap gap-2 pt-3", !isOwner && "justify-end")}>
          {isOwner ? (
            <>
              <Button
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() => onToggleSold(product)}
                leftIcon={
                  sold ? <RotateCcw size={14} /> : <CheckCircle2 size={14} />
                }
              >
                {sold ? "Mark available" : "Mark as sold"}
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => onEdit(product)}
                leftIcon={<Pencil size={14} />}
              >
                Edit
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={handleDelete}
                leftIcon={<Trash2 size={14} />}
              >
                Delete
              </Button>
            </>
          ) : (
            <Button size="sm" variant="outline" href={`/product/${product.id}`}>
              View item
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}
