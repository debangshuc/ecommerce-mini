/**
 * Order service — typed calls to the backend order endpoints (specs/03).
 * The backend runs `place_order` (FR-18) and is the source of truth for all
 * amounts (FR-9); the client never computes order totals.
 */

import { apiFetch } from "./api";
import type { Order } from "@/types/order";

export type PaymentMethod = "Cash on Delivery" | "UPI on Delivery";

export interface PlaceOrderPayload {
  items: { productId: string; quantity: number }[];
  /** Inline delivery address (specs/03: addressId-or-address; F6 adds the id). */
  address: {
    fullName: string;
    phone: string;
    line1: string;
    city: string;
    state: string;
    pincode: string;
  };
  paymentMethod: PaymentMethod;
}

/** POST /api/orders → Order. 409 OUT_OF_STOCK/PRICE_CHANGED and 400
 *  self-purchase surface as ApiError with the backend detail (specs/03). */
export function placeOrder(payload: PlaceOrderPayload): Promise<Order> {
  return apiFetch<Order>("/orders", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** GET /api/orders → the signed-in buyer's orders, newest first (FR-19). */
export function fetchOrders(): Promise<Order[]> {
  return apiFetch<Order[]>("/orders");
}
