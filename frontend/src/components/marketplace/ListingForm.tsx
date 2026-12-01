"use client";

import { useRef, useState, type ChangeEvent } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { ImagePlus, X } from "lucide-react";
import { categories } from "@/data/categories";
import { PLACEHOLDER_IMAGE } from "@/lib/constants";
import { sellSchema, type SellValues } from "@/lib/validation";
import { ApiError } from "@/services/api";
import { createListing, updateListing, uploadImage } from "@/services/productService";
import type { Product } from "@/types/product";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { ProductImage } from "@/components/product/ProductImage";

const MAX_FILE_BYTES = 5 * 1024 * 1024;
const ACCEPTED_IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];

interface ListingFormProps {
  /** Present → edit mode (prefilled, PATCH); absent → create (POST). */
  listing?: Product | null;
  onDone: () => void;
  onSaved: () => void;
}

/** Create/edit listing form (FR-14). Condition is folded into the
 *  description — the backend has no condition field (specs/07 item 7). */
export function ListingForm({ listing, onDone, onSaved }: ListingFormProps) {
  const mode = listing ? "edit" : "create";
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [imageUrl, setImageUrl] = useState(listing?.image ?? "");
  const [uploading, setUploading] = useState(false);
  const [imageError, setImageError] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<SellValues>({
    resolver: zodResolver(sellSchema(mode)),
    defaultValues: {
      name: listing?.name ?? "",
      description: listing?.description ?? "",
      price: listing ? String(listing.price) : "",
      stock: listing ? String(listing.stock) : "",
      categorySlug: listing?.category ?? categories[0]?.slug ?? "",
    },
  });

  const handleFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    if (!ACCEPTED_IMAGE_TYPES.includes(file.type)) {
      setImageError("Choose a JPG, PNG or WebP image.");
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setImageError("That image is too large. Choose one under 5 MB.");
      return;
    }

    setImageError("");
    setUploading(true);
    try {
      setImageUrl(await uploadImage(file));
    } catch (error) {
      setImageError(
        error instanceof ApiError ? error.message : "Upload failed — try again."
      );
    } finally {
      setUploading(false);
    }
  };

  const onSubmit = async (values: SellValues) => {
    setSubmitError(null);
    try {
      if (listing) {
        // The backend has no category field on PATCH (specs/07 item 7) —
        // the select is disabled in edit mode and the slug is not sent.
        await updateListing(listing.id, {
          name: values.name,
          description: values.description,
          price: Number(values.price),
          stock: Number(values.stock),
          image: imageUrl || PLACEHOLDER_IMAGE,
        });
      } else {
        await createListing({
          name: values.name,
          description: values.description,
          categorySlug: values.categorySlug,
          price: Number(values.price),
          stock: Number(values.stock),
          image: imageUrl || PLACEHOLDER_IMAGE,
        });
      }
      onSaved();
    } catch (error) {
      setSubmitError(
        error instanceof ApiError
          ? error.message
          : "Could not save the listing — try again."
      );
    }
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-5">
      <Input
        label="Product name"
        placeholder="e.g. Engineering Mathematics by B.S. Grewal"
        error={errors.name?.message}
        {...register("name")}
      />

      <div>
        <label
          htmlFor="listing-description"
          className="mb-1.5 block text-sm font-semibold"
        >
          Description
        </label>
        <textarea
          id="listing-description"
          rows={4}
          placeholder="Edition, condition, how much it was used — anything the buyer should know"
          aria-invalid={errors.description ? true : undefined}
          className="w-full rounded-2xl border border-line bg-white p-4 text-sm placeholder:text-ink-muted focus:border-lavender-400 focus:outline-none focus:ring-4 focus:ring-lavender-100"
          {...register("description")}
        />
        {errors.description && (
          <p className="mt-1.5 text-xs text-danger">{errors.description.message}</p>
        )}
      </div>

      <div className="grid gap-5 sm:grid-cols-3">
        <Input
          label="Price (₹)"
          inputMode="numeric"
          placeholder="350"
          maxLength={6}
          leftIcon={<span className="text-sm font-bold">₹</span>}
          error={errors.price?.message}
          {...register("price")}
        />
        <Input
          label={mode === "create" ? "Stock (units)" : "Stock (0 = sold out)"}
          inputMode="numeric"
          placeholder={mode === "create" ? "1" : "0"}
          maxLength={3}
          error={errors.stock?.message}
          {...register("stock")}
        />
        <Select
          label="Category"
          disabled={mode === "edit"}
          error={errors.categorySlug?.message}
          {...register("categorySlug")}
        >
          {categories.map((category) => (
            <option key={category.slug} value={category.slug}>
              {category.name}
            </option>
          ))}
        </Select>
      </div>

      <div>
        <p className="mb-1.5 text-sm font-semibold">Photo</p>
        {imageUrl ? (
          <div className="relative w-40">
            <ProductImage
              src={imageUrl}
              alt="Listing preview"
              sizes="160px"
              className="aspect-square w-40 rounded-2xl border border-line"
            />
            <button
              type="button"
              onClick={() => setImageUrl("")}
              aria-label="Remove photo"
              className="absolute -right-2 -top-2 grid h-8 w-8 place-items-center rounded-full bg-ink text-white shadow-soft"
            >
              <X size={16} />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="flex h-32 w-full flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-line bg-white text-sm text-ink-soft transition-colors hover:border-lavender-400 hover:text-lavender-700 disabled:opacity-60"
          >
            <ImagePlus size={26} />
            {uploading ? "Uploading…" : "Click to upload a photo (JPG, PNG, WebP · ≤5 MB)"}
          </button>
        )}
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPTED_IMAGE_TYPES.join(",")}
          onChange={handleFile}
          className="hidden"
        />
        {imageError && <p className="mt-1.5 text-xs text-danger">{imageError}</p>}
        <div className="mt-3">
          <Input
            label="…or paste an image URL (optional)"
            placeholder="https://images.example.com/my-book.jpg"
            value={imageUrl}
            onChange={(event) => setImageUrl(event.target.value)}
          />
        </div>
        <p className="mt-1.5 text-xs text-ink-muted">
          Optional. Without a photo we show a placeholder.
        </p>
      </div>

      {submitError && (
        <p
          role="alert"
          className="rounded-xl bg-peach-100 px-3 py-2 text-sm font-medium text-peach-600"
        >
          {submitError}
        </p>
      )}

      <div className="flex gap-3 pt-2">
        <Button type="submit" size="lg" loading={isSubmitting}>
          {mode === "create" ? "Publish listing" : "Save changes"}
        </Button>
        <Button variant="ghost" size="lg" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
