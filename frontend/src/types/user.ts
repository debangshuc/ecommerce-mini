export interface Address {
  id: string;
  label: string; // e.g. "Hostel", "Home"
  fullName: string;
  phone: string;
  line1: string;
  city: string;
  state: string;
  pincode: string;
  isDefault?: boolean;
}

export interface User {
  id: string;
  fullName: string;
  email: string;
  phone: string;
  phoneVerified?: boolean;
  college?: string;
  interests: string[]; // ids from data/interests.ts
  addresses: Address[];
  /** Set by the backend for allowlisted, confirmed student emails (FR-7). */
  isStudentVerified?: boolean;
}