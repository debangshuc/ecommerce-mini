import { apiFetch } from "./api";
import type { Address, User } from "@/types/user";

/** The API User payload (specs/03) — carries no interests: category picks
 *  are write-only, so the interest picker's selected state stays client-side. */
export type ServerUser = Omit<User, "interests">;

/** PATCH /api/profile — name/college only (FR-22: the server ignores phone). */
export async function updateProfile(data: {
  fullName?: string;
  college?: string;
}): Promise<ServerUser> {
  return apiFetch<ServerUser>("/profile", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

/** PUT /api/profile/categories — re-pick feed categories, ≥1 slug (FR-23). */
export async function updateCategoryPicks(
  categorySlugs: string[]
): Promise<ServerUser> {
  return apiFetch<ServerUser>("/profile/categories", {
    method: "PUT",
    body: JSON.stringify({ categorySlugs }),
  });
}

/** POST /api/addresses — the first address becomes the default server-side. */
export async function addAddress(
  input: Omit<Address, "id" | "isDefault">
): Promise<Address> {
  return apiFetch<Address>("/addresses", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/** DELETE /api/addresses/{id} — the server reassigns the default if needed. */
export async function deleteAddress(id: string): Promise<void> {
  await apiFetch<{ ok?: boolean }>(`/addresses/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

/** PATCH /api/addresses/{id}/default — returns the updated address. */
export async function setDefaultAddress(id: string): Promise<Address> {
  return apiFetch<Address>(`/addresses/${encodeURIComponent(id)}/default`, {
    method: "PATCH",
  });
}
