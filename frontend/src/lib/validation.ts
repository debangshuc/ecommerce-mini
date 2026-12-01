import { z } from "zod";
import { categories } from "@/data/categories";

const phone = z
  .string()
  .trim()
  .regex(/^[6-9]\d{9}$/, "Enter a valid 10-digit mobile number");

const pincode = z
  .string()
  .trim()
  .regex(/^\d{6}$/, "Enter a valid 6-digit PIN code");

const fullName = z
  .string()
  .trim()
  .min(2, "Please enter your full name")
  .max(60, "Name is too long");

const email = z
  .string()
  .trim()
  .min(1, "Email is required")
  .email("Enter a valid email address");

export const loginSchema = z.object({
  email,
  password: z
    .string()
    .min(1, "Password is required")
    .min(6, "Password must be at least 6 characters"),
  remember: z.boolean(),
});

export const signupSchema = z
  .object({
    fullName,
    email,
    phone,
    password: z
      .string()
      .min(8, "Use at least 8 characters")
      .regex(/[A-Z]/, "Add at least one uppercase letter")
      .regex(/[0-9]/, "Add at least one number"),
    confirmPassword: z.string().min(1, "Please confirm your password"),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: "Passwords do not match",
    path: ["confirmPassword"],
  });

export const checkoutSchema = z.object({
  fullName,
  email,
  phone,
  address: z.string().trim().min(10, "Enter your complete delivery address"),
  city: z.string().trim().min(2, "Enter your city"),
  state: z.string().min(1, "Select your state"),
  pincode,
  // Exactly the backend's payment methods (FR-17; specs/07 item 5).
  payment: z.enum(["upi", "cod"]),
});

export const addressSchema = z.object({
  label: z.string().trim().min(2, "Give this address a name, e.g. Hostel"),
  fullName,
  phone,
  line1: z.string().trim().min(10, "Enter your complete address"),
  city: z.string().trim().min(2, "Enter your city"),
  state: z.string().min(1, "Select your state"),
  pincode,
});

export const profileSchema = z.object({
  fullName,
  phone,
  college: z.string().trim().max(80, "College name is too long"),
});

/** FR-14 limits. Create requires stock ≥ 1; edits may drop it to 0
 *  (mark-sold / sold-out). Whole-rupee prices, ≤ ₹100000. */
export function sellSchema(mode: "create" | "edit") {
  return z.object({
    name: z
      .string()
      .trim()
      .min(3, "Give your listing a clear name")
      .max(120, "Name must be at most 120 characters"),
    description: z
      .string()
      .trim()
      .min(10, "Describe the item in at least 10 characters")
      .max(2000, "Description must be at most 2000 characters"),
    price: z
      .string()
      .trim()
      .regex(/^\d{1,6}$/, "Enter a whole-number price in ₹")
      .refine((value) => Number(value) > 0, "Price must be more than ₹0")
      .refine(
        (value) => Number(value) <= 100000,
        "Price must be at most ₹100000"
      ),
    stock: z
      .string()
      .trim()
      .regex(/^\d{1,3}$/, "Enter the stock count")
      .refine(
        (value) => Number(value) >= (mode === "create" ? 1 : 0),
        mode === "create"
          ? "List at least 1 unit"
          : "Stock cannot be negative"
      )
      .refine(
        (value) => Number(value) <= 999,
        "Stock must be at most 999"
      ),
    categorySlug: z
      .string()
      .refine(
        (slug) => categories.some((category) => category.slug === slug),
        "Choose a category"
      ),
  });
}

/** FR-20: 1–5 rating + optional comment (≤1000 chars, backend limit). */
export const reviewSchema = z.object({
  rating: z
    .number({ error: "Pick a star rating" }) // zod v4 idiom
    .int()
    .min(1, "Pick a star rating")
    .max(5, "Pick a star rating"),
  comment: z
    .string()
    .trim()
    .max(1000, "Comment must be at most 1000 characters")
    .optional(),
});

export type LoginValues = z.infer<typeof loginSchema>;
export type SignupValues = z.infer<typeof signupSchema>;
export type CheckoutValues = z.infer<typeof checkoutSchema>;
export type AddressValues = z.infer<typeof addressSchema>;
export type ProfileValues = z.infer<typeof profileSchema>;
export type SellValues = z.infer<ReturnType<typeof sellSchema>>;
export type ReviewValues = z.infer<typeof reviewSchema>;