import { ProductDetailView } from "@/components/product/ProductDetailView";

interface ProductPageProps {
  params: Promise<{ id: string }>;
}

/** The detail data is fetched client-side (specs/04): the Bearer token
 *  records the view (FR-11) and adds discountedPrice (FR-8). */
export default async function ProductPage({ params }: ProductPageProps) {
  const { id } = await params;
  return <ProductDetailView id={id} />;
}
