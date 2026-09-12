export interface Product {
  id: string;
  name: string;
  slug: string;
  category_id: string;
  brand: string;
  price: number;
  original_price?: number;
  stock: number;
  images: string[];
  thumbnail?: string;
  short_desc?: string;
  description?: string;
  specifications: Record<string, any>;
  compatibility_tags: {
    socket?: string;
    memory?: string;
    tdp_watts?: number;
    interface?: string;
    form_factor?: string;
    wattage?: number;
    [key: string]: any;
  };
  warranty_months: number;
  is_featured: boolean;
  rating: number;
  review_count: number;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  icon?: string;
  description?: string;
  product_count?: number;
}

export interface CartItem {
  product: Product;
  quantity: number;
}
