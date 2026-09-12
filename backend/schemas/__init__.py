from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Dict, Any
from datetime import datetime

# ================= AUTH & USER =================
class UserBase(BaseModel):
    username: str
    email: EmailStr
    full_name: Optional[str] = None
    role: str = "customer"  # "admin", "staff", "customer"

class UserCreate(UserBase):
    password: str

class UserLogin(BaseModel):
    username: str
    password: str

class UserResponse(UserBase):
    id: str
    is_active: bool = True
    created_at: Optional[datetime] = None

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse

# ================= CATEGORY =================
class CategoryBase(BaseModel):
    name: str
    slug: str
    description: Optional[str] = None
    icon: Optional[str] = None
    parent_id: Optional[str] = None

class CategoryCreate(CategoryBase):
    pass

class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    parent_id: Optional[str] = None

class CategoryResponse(CategoryBase):
    id: str
    product_count: Optional[int] = 0

# ================= PRODUCT =================
class ProductBase(BaseModel):
    name: str
    slug: str
    category_id: str
    brand: str
    price: float
    original_price: Optional[float] = None
    stock: int = 0
    images: List[str] = []
    thumbnail: Optional[str] = None
    short_desc: Optional[str] = None
    description: Optional[str] = None
    specifications: Dict[str, Any] = {}
    compatibility_tags: Dict[str, Any] = {}  # socket: "LGA1700", memory: "DDR5", tdp_watts: 125, pcie_slot: "PCIe 4.0 x16"
    warranty_months: int = 36
    is_featured: bool = False

class ProductCreate(ProductBase):
    pass

class ProductUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    category_id: Optional[str] = None
    brand: Optional[str] = None
    price: Optional[float] = None
    original_price: Optional[float] = None
    stock: Optional[int] = None
    images: Optional[List[str]] = None
    thumbnail: Optional[str] = None
    short_desc: Optional[str] = None
    description: Optional[str] = None
    specifications: Optional[Dict[str, Any]] = None
    compatibility_tags: Optional[Dict[str, Any]] = None
    warranty_months: Optional[int] = None
    is_featured: Optional[bool] = None

class ProductResponse(ProductBase):
    id: str
    rating: float = 5.0
    review_count: int = 0
    created_at: Optional[datetime] = None

# ================= COMPATIBILITY =================
class BuildItem(BaseModel):
    category: str  # "cpu", "motherboard", "ram", "gpu", "psu", "storage", "case", "cooling"
    product_id: str

class CompatibilityCheckRequest(BaseModel):
    items: List[BuildItem]

class CompatibilityIssue(BaseModel):
    level: str  # "error", "warning", "info"
    component_a: str
    component_b: str
    message: str

class CompatibilityCheckResponse(BaseModel):
    is_compatible: bool
    total_wattage: int
    recommended_psu_wattage: int
    issues: List[CompatibilityIssue] = []
    total_price: float = 0.0

# ================= PRICING & WARRANTY =================
class PricingPolicyBase(BaseModel):
    name: str
    category_id: Optional[str] = None
    discount_percentage: float = 0.0
    min_quantity: int = 1
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    is_active: bool = True

class PricingPolicyCreate(PricingPolicyBase):
    pass

class PricingPolicyResponse(PricingPolicyBase):
    id: str

class WarrantyPolicyBase(BaseModel):
    category_id: str
    period_months: int = 24
    terms: str
    exchange_period_days: int = 30

class WarrantyPolicyCreate(WarrantyPolicyBase):
    pass

class WarrantyPolicyResponse(WarrantyPolicyBase):
    id: str

# ================= ORDER =================
class OrderItem(BaseModel):
    product_id: str
    product_name: str
    price: float
    quantity: int
    image: Optional[str] = None

class OrderCreate(BaseModel):
    items: List[OrderItem]
    shipping_address: Dict[str, str]
    payment_method: str = "cod"  # "cod", "bank_transfer", "card"
    customer_notes: Optional[str] = None

class OrderResponse(BaseModel):
    id: str
    user_id: Optional[str] = None
    items: List[OrderItem]
    total_amount: float
    shipping_address: Dict[str, str]
    payment_method: str
    status: str = "pending"  # "pending", "confirmed", "shipping", "completed", "cancelled"
    created_at: datetime

# ================= KNOWLEDGE BASE =================
class KnowledgeGroupCreate(BaseModel):
    name: str
    description: Optional[str] = None

class KnowledgeGroupResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    document_count: int = 0
    created_at: datetime

class KnowledgePromptCreate(BaseModel):
    name: str
    content: str
    category: str = "Hardware Analysis"

class KnowledgePromptResponse(BaseModel):
    id: str
    name: str
    content: str
    category: str
    created_at: datetime

class KnowledgeItemResponse(BaseModel):
    id: str
    group_id: str
    document_id: str
    prompt_id: str
    document_title: str
    prompt_name: str
    question: str
    answer: str
    created_at: datetime

class KnowledgeMatrixResponse(BaseModel):
    records: List[str]
    prompts: List[str]
    matrix: Dict[str, Dict[str, str]]  # doc_title -> prompt_name -> answer

# ================= DOCUMENT =================
class DocumentResponse(BaseModel):
    id: str
    title: str
    file_type: str
    file_path: Optional[str] = None
    extracted_text_preview: str
    group_id: Optional[str] = None
    created_at: datetime

# ================= AI ASSISTANT =================
class AIChatMessage(BaseModel):
    role: str  # "user", "assistant", "system"
    content: str

class AIChatRequest(BaseModel):
    messages: Optional[List[AIChatMessage]] = None
    message: Optional[str] = None
    mode: Optional[str] = "qa"  # "qa", "customer_reply", "sales_script", "marketing_content"
    context_type: Optional[str] = "hardware_advisor"  # "hardware_advisor", "build_pc", "troubleshoot"
    selected_product_ids: Optional[List[str]] = []

class CustomerReplyRequest(BaseModel):
    customer_query: str
    tone: Optional[str] = "professional"  # "professional", "friendly", "concise"
    selected_product_ids: Optional[List[str]] = []

class SalesScriptRequest(BaseModel):
    scenario: str
    target_customer: Optional[str] = "Gamer / Professional"
    selected_product_ids: Optional[List[str]] = []

class MarketingContentRequest(BaseModel):
    product_or_topic: str
    channel: Optional[str] = "Facebook / Fanpage / Website"
    tone: Optional[str] = "persuasive"
    selected_product_ids: Optional[List[str]] = []

class AIChatResponse(BaseModel):
    reply: str
    mode: Optional[str] = "qa"
    recommended_products: List[ProductResponse] = []
    compatibility_assessment: Optional[str] = None
    model_used: Optional[str] = None

# ================= HEALTH =================
class HealthResponse(BaseModel):
    status: str
    database: str
    ai_provider: str
    timestamp: datetime
