export type OrderStatus =
  | "Processing"
  | "Shipped"
  | "Out for Delivery"
  | "Delivered"
  | "Cancelled";

export interface OrderItem {
  /** Nullable after a seller hard-deletes the product (specs/07 ruling). */
  productId?: string;
  name: string;
  image: string;
  price: number; // original (pre-discount) unit price (FR-9)
  quantity: number;
}

export interface Order {
  id: string;
  date: string; // ISO date string
  status: OrderStatus;
  items: OrderItem[];
  subtotal: number;
  /** Student discount total (FR-9): total = subtotal − discountAmount + deliveryCharge. */
  discountAmount?: number;
  deliveryCharge: number;
  total: number;
  paymentMethod: string;
  shippingAddress: string;
}