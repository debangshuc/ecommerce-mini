import {
  BookOpen,
  Building2,
  Calculator,
  Cog,
  Palette,
  PenTool,
  Stethoscope,
  Target,
  type LucideIcon,
} from "lucide-react";
import type { Product } from "@/types/product";

export interface Interest {
  id: string;
  label: string;
  description: string;
  icon: LucideIcon;
  tone: string; // Tailwind classes for the icon bubble
  categories: string[]; // product category slugs
}

export const INTERESTS: Interest[] = [
  {
    id: "engineering",
    label: "Engineering",
    description: "Calculators, drafters, lab notebooks",
    icon: Cog,
    tone: "bg-sky-100 text-sky-500",
    categories: ["calculators", "geometry-boxes", "notebooks", "study-accessories"],
  },
  {
    id: "art-painting",
    label: "Art & Painting",
    description: "Paints, pastels, sketch pads",
    icon: Palette,
    tone: "bg-peach-100 text-peach-600",
    categories: ["art-craft", "markers-highlighters"],
  },
  {
    id: "architecture",
    label: "Architecture",
    description: "Drafting tools, fineliners, sketchbooks",
    icon: Building2,
    tone: "bg-lavender-100 text-lavender-700",
    categories: ["geometry-boxes", "art-craft", "pens-pencils", "desk-organisers"],
  },
  {
    id: "medical-science",
    label: "Medical & Science",
    description: "Highlighters, notes, study aids",
    icon: Stethoscope,
    tone: "bg-mint-100 text-mint-600",
    categories: ["markers-highlighters", "sticky-notes", "notebooks", "study-accessories"],
  },
  {
    id: "stationery",
    label: "Stationery",
    description: "Pens, notebooks, files, desk gear",
    icon: PenTool,
    tone: "bg-lavender-100 text-lavender-700",
    categories: ["pens-pencils", "notebooks", "sticky-notes", "files-folders", "desk-organisers"],
  },
  {
    id: "books",
    label: "Books",
    description: "Reading stands, planners, bookmarks",
    icon: BookOpen,
    tone: "bg-peach-100 text-peach-600",
    categories: ["study-accessories", "sticky-notes", "notebooks"],
  },
  {
    id: "competitive-exams",
    label: "Competitive Exam Preparation",
    description: "Exam pads, planners, kits",
    icon: Target,
    tone: "bg-sky-100 text-sky-500",
    categories: ["exam-essentials", "study-accessories", "calculators", "notebooks", "student-kits"],
  },
  {
    id: "maths",
    label: "Maths & Calculation",
    description: "Scientific calculators, geometry boxes",
    icon: Calculator,
    tone: "bg-mint-100 text-mint-600",
    categories: ["calculators", "geometry-boxes", "exam-essentials"],
  },
];

/** How many of the selected interests include this product category. */
export function getInterestScore(category: string, interestIds: string[]): number {
  return INTERESTS.filter(
    (interest) =>
      interestIds.includes(interest.id) && interest.categories.includes(category)
  ).length;
}

/** Products matching the user's interests, best matches first. */
export function getRecommendedProducts(
  products: Product[],
  interestIds: string[],
  limit = 4
): Product[] {
  if (interestIds.length === 0) return [];
  return products
    .map((product) => ({
      product,
      score: getInterestScore(product.category, interestIds),
    }))
    .filter((entry) => entry.score > 0)
    .sort(
      (a, b) =>
        b.score - a.score ||
        (b.product.popularity ?? 0) - (a.product.popularity ?? 0)
    )
    .slice(0, limit)
    .map((entry) => entry.product);
}
