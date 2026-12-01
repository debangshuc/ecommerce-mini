"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Star, UserRound } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { reviewSchema, type ReviewValues } from "@/lib/validation";
import { ApiError } from "@/services/api";
import {
  fetchProductReviews,
  submitProductReview,
} from "@/services/productService";
import type { ProductReview } from "@/types/product";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { LoadingSpinner } from "@/components/ui/LoadingSpinner";

/** One row of five stars — `rating` of them filled (empty: lavender-200, the
 *  palette's muted outline — line #e8e2d8 is invisible on a white card). */
function Stars({
  rating,
  size = 14,
  className,
}: {
  rating: number;
  size?: number;
  className?: string;
}) {
  return (
    <span
      className={cn("inline-flex items-center gap-0.5", className)}
      role="img"
      aria-label={`${rating} out of 5 stars`}
    >
      {[1, 2, 3, 4, 5].map((value) => (
        <Star
          key={value}
          size={size}
          className={
            value <= rating ? "fill-peach-500 text-peach-500" : "text-lavender-200"
          }
        />
      ))}
    </span>
  );
}

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** Product reviews (F7): public GET, buyer-only POST (FR-20 — the server
 *  enforces eligibility; the form surfaces its 403/409 as friendly copy). */
export function ReviewsSection({ productId }: { productId: string }) {
  const { user, isHydrated } = useAuth();
  const [reviews, setReviews] = useState<ProductReview[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    watch,
    setValue,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<ReviewValues>({
    resolver: zodResolver(reviewSchema),
    defaultValues: { rating: 0, comment: "" },
  });
  const rating = watch("rating");

  const load = useCallback(() => {
    setLoading(true);
    fetchProductReviews(productId)
      .then((items) => {
        setReviews(items);
        setLoadFailed(false);
      })
      .catch((error) => {
        // A 404 (e.g. mock-era product ids) simply means "no reviews here".
        if (error instanceof ApiError && error.status === 404) {
          setReviews([]);
          setLoadFailed(false);
          return;
        }
        setLoadFailed(true);
      })
      .finally(() => setLoading(false));
  }, [productId]);

  useEffect(() => {
    load();
  }, [load]);

  const onSubmit = async (values: ReviewValues) => {
    setSubmitError(null);
    try {
      const review = await submitProductReview(productId, {
        rating: values.rating,
        comment: values.comment || undefined,
      });
      setReviews((prev) => [review, ...prev]);
      setSubmitted(true);
      reset();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setSubmitError("Your session expired — log in again.");
        return;
      }
      if (error instanceof ApiError && error.status === 404) {
        // Mock-era demo products (and hard-deleted ones) can't be reviewed.
        setSubmitError("This product can't be reviewed.");
        return;
      }
      setSubmitError(
        error instanceof ApiError
          ? error.message
          : "Could not submit your review — try again."
      );
    }
  };

  const average =
    reviews.length > 0
      ? reviews.reduce((sum, review) => sum + review.rating, 0) / reviews.length
      : 0;

  return (
    <section className="mt-16 lg:mt-24" aria-label="Product reviews">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 className="text-2xl font-bold sm:text-3xl">Reviews</h2>
        {reviews.length > 0 && (
          <div className="flex items-center gap-2 text-sm text-ink-soft">
            <Stars rating={Math.round(average)} />
            <span className="font-bold text-ink">{average.toFixed(1)}</span>
            <span>
              · {reviews.length} {reviews.length === 1 ? "review" : "reviews"}
            </span>
          </div>
        )}
      </div>

      {loading ? (
        <div className="grid place-items-center py-12">
          <LoadingSpinner label="Loading reviews" />
        </div>
      ) : loadFailed ? (
        <p className="mt-6 rounded-2xl bg-lavender-50 p-5 text-sm text-ink-soft">
          Couldn&apos;t load reviews.{" "}
          <button
            type="button"
            onClick={load}
            className="font-semibold text-lavender-700 underline"
          >
            Try again
          </button>
        </p>
      ) : reviews.length === 0 ? (
        <p className="mt-6 rounded-2xl bg-lavender-50 p-5 text-sm text-ink-soft">
          No reviews yet — bought this product? Share how it went.
        </p>
      ) : (
        <ul className="mt-6 grid gap-4 md:grid-cols-2">
          {reviews.map((review) => (
            <li
              key={review.id}
              className="rounded-2xl border border-line bg-white p-5"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-lavender-100 text-lavender-700">
                    <UserRound size={16} />
                  </span>
                  <p className="text-sm font-bold">{review.userName}</p>
                </div>
                <time
                  dateTime={review.createdAt}
                  className="shrink-0 text-xs text-ink-muted"
                >
                  {formatDate(review.createdAt)}
                </time>
              </div>
              <Stars rating={review.rating} className="mt-3" />
              {review.comment && (
                <p className="mt-2 text-sm leading-relaxed text-ink-soft">
                  {review.comment}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}

      {submitted ? (
        <p
          role="status"
          className="mt-8 rounded-2xl bg-mint-100 px-5 py-3 text-sm font-medium text-mint-600"
        >
          Thanks — your review is live.
        </p>
      ) : isHydrated && user ? (
        <form
          onSubmit={handleSubmit(onSubmit)}
          noValidate
          className="mt-8 rounded-3xl border border-line bg-white p-6 shadow-soft"
        >
          <h3 className="font-sans text-lg font-bold">Write a review</h3>
          <div
            role="group"
            aria-label="Your rating"
            className="mt-3 flex items-center gap-1"
          >
            {[1, 2, 3, 4, 5].map((value) => (
              <button
                key={value}
                type="button"
                aria-label={`Rate ${value} star${value > 1 ? "s" : ""}`}
                aria-pressed={rating === value}
                onClick={() => setValue("rating", value, { shouldValidate: true })}
                className="-m-1.5 p-1.5 transition-transform hover:scale-110"
              >
                <Star
                  size={26}
                  className={cn(
                    value <= rating
                      ? "fill-peach-500 text-peach-500"
                      : "text-ink-muted"
                  )}
                />
              </button>
            ))}
          </div>
          {errors.rating && (
            <p className="mt-1.5 text-xs text-danger">{errors.rating.message}</p>
          )}
          <textarea
            rows={4}
            maxLength={1000}
            placeholder="How was the product? (optional)"
            aria-invalid={errors.comment ? true : undefined}
            className="mt-4 w-full rounded-2xl border border-line bg-white p-4 text-sm placeholder:text-ink-muted focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100"
            {...register("comment")}
          />
          {errors.comment && (
            <p className="mt-1.5 text-xs text-danger">{errors.comment.message}</p>
          )}
          {submitError && (
            <p
              role="alert"
              className="mt-4 rounded-xl bg-peach-100 px-3 py-2 text-sm font-medium text-peach-600"
            >
              {submitError}
            </p>
          )}
          <Button type="submit" className="mt-4" loading={isSubmitting}>
            Post review
          </Button>
        </form>
      ) : isHydrated ? (
        <p className="mt-8 rounded-2xl bg-lavender-50 p-5 text-sm text-ink-soft">
          <Link
            href="/login"
            className="font-semibold text-lavender-700 underline"
          >
            Log in
          </Link>{" "}
          to review this product — only verified buyers can post.
        </p>
      ) : null}
    </section>
  );
}
