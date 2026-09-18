from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime

# ================= AUTH & USER =================
class UserBase(BaseModel):
    username: str
    email: EmailStr
    full_name: Optional[str] = None
    # Role must be one of Role.* values (see core/rbac.py).
    # Default SALES is the lowest-privilege role; admin must assign higher.
    role: str = "SALES"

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

class PasswordChange(BaseModel):
    """UC-A03: change own password. Requires the current password to authorize."""
    current_password: str = Field(..., min_length=1, description="Plaintext current password")
    new_password: str = Field(..., min_length=8, description="New password, >= 8 chars")

class UserCreateByAdmin(BaseModel):
    """UC-A04: admin creates a user with a specific role."""
    username: str = Field(..., min_length=3, max_length=64)
    email: EmailStr
    full_name: Optional[str] = None
    password: str = Field(..., min_length=8)
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: bool = True

class UserUpdateRole(BaseModel):
    """UC-A05: admin changes another user's role."""
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: Optional[bool] = None

# ================= DOCUMENT LIFECYCLE (T1.2) =================
# All four T1.2 collections (documents, document_versions,
# approval_records, audit_logs) are read via these response models
# and written via small request models (ApprovalDecision, ExpireRequest).

class DocumentBase(BaseModel):
    title: str
    file_type: str  # "pdf" | "docx" | "txt" | "md"
    group_id: Optional[str] = None


class DocumentCreate(DocumentBase):
    """UC-D01: caller posts a fresh document. Content is supplied via
    multipart upload, NOT in this JSON body — the form is built in the
    frontend's DocumentManager."""


class DocumentResponse(DocumentBase):
    id: str
    created_at: datetime
    latest_version_no: int = 0
    latest_status: str = "Draft"


class DocumentVersionResponse(BaseModel):
    """Lightweight version summary used in lists. Use
    ``DocumentVersionWithContent`` when the caller needs the full text."""
    id: str
    document_id: str
    version_no: int
    token_count: int
    status: str
    created_by: str
    created_at: datetime
    submitted_at: Optional[datetime] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    rejection_note: Optional[str] = None


class DocumentVersionWithContent(DocumentVersionResponse):
    content_text: str
    file_path: Optional[str] = None
    file_size: int = 0


class ApprovalDecision(BaseModel):
    """UC-D04: SALES_MANAGER approves or rejects a pending version.

    ``decision`` is constrained to ``approve`` / ``reject``. ``note`` is
    required when rejecting, optional when approving.
    """
    decision: str = Field(..., description="Either 'approve' or 'reject'")
    note: Optional[str] = Field(default=None, max_length=2000)


class ExpireRequest(BaseModel):
    """UC-D06: SALES_MANAGER expires an Approved version."""
    note: Optional[str] = Field(default=None, max_length=2000)


class VersionDiffResponse(BaseModel):
    document_id: str
    v1_no: int
    v2_no: int
    v1_status: str
    v2_status: str
    added_lines: int
    removed_lines: int
    # Old side: lines from v1, prefix '-' for removed
    # New side: lines from v2, prefix '+' for added
    diff: str


class ApprovalRecordResponse(BaseModel):
    id: str
    document_id: str
    version_id: str
    version_no: int
    action: str
    actor_username: str
    actor_role: str
    note: Optional[str] = None
    created_at: datetime


class AuditLogResponse(BaseModel):
    id: str
    actor_username: str
    actor_role: str
    action: str
    target_type: str
    target_id: str
    details: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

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
# T2.1b — switched domain from PC components to finished consumer
# electronics. Replaced (socket, ram_type, tdp_watt, form_factor,
# compatibility_tags, scalar price/stock, warranty_months) with:
#   model_family  — groups variants of the same device model
#   variants[]    — one row per (storage, color, region) combo
#   accessory_fits[] — list of model_family this accessory is compatible with
#   warranty{}    — months + official/imported type + conditions_doc_id
#   specs[]       — structured spec entries (key/value/unit/normalized)
# Old fields are GONE per task T2.1b "BỎ" — see TASKLIST.md §T2.1b (a).
from typing import List as _List

class VariantSpec(BaseModel):
    variant_sku: str = Field(..., description="Unique variant SKU: STORAGE-COLOR-REGION")
    storage: Optional[str] = None
    color: Optional[str] = None
    region: Optional[str] = None  # "VN" | "US" | "JP" | ...
    price: float = Field(..., ge=0)
    stock_qty: int = Field(..., ge=0)


class WarrantySpec(BaseModel):
    months: int = Field(..., ge=0, le=120)
    type: Literal["ChinhHang", "NhapKhau"]
    conditions_doc_id: Optional[str] = None


class ProductSpec(BaseModel):
    key: str
    value: str
    unit: Optional[str] = None
    normalized_value: Optional[str] = None


class ProductBase(BaseModel):
    name: str
    slug: str
    category_id: str
    brand: str
    sku: str = Field(..., description="BR-04: unique SKU at the model level")
    model_family: str = Field(..., description="e.g. 'iPhone 18 Pro', 'Galaxy S26'")
    # BR-05: a Discontinued product MUST NOT be suggested for new quotes.
    status: Literal["Active", "Discontinued"] = "Active"
    variants: _List[VariantSpec] = Field(default_factory=list)
    accessory_fits: _List[str] = Field(
        default_factory=list,
        description="List of model_family this accessory is compatible with; empty for non-accessories",
    )
    specs: _List[ProductSpec] = Field(default_factory=list)
    short_desc: Optional[str] = None
    description: Optional[str] = None
    images: _List[str] = []
    thumbnail: Optional[str] = None
    warranty: Optional[WarrantySpec] = None
    is_featured: bool = False


class ProductCreate(ProductBase):
    pass


class ProductUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    category_id: Optional[str] = None
    brand: Optional[str] = None
    sku: Optional[str] = None
    model_family: Optional[str] = None
    status: Optional[Literal["Active", "Discontinued"]] = None
    variants: Optional[_List[VariantSpec]] = None
    accessory_fits: Optional[_List[str]] = None
    specs: Optional[_List[ProductSpec]] = None
    short_desc: Optional[str] = None
    description: Optional[str] = None
    images: Optional[_List[str]] = None
    thumbnail: Optional[str] = None
    warranty: Optional[WarrantySpec] = None
    is_featured: Optional[bool] = None


class VariantResponse(VariantSpec):
    pass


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

# ================= PRICING & DISCOUNT POLICY (T1.3) =================
# T1.3 introduces three new collections: price_lists, discount_policies,
# discount_tiers.  The legacy PricingPolicy* schemas above are kept for
# backward compatibility with existing adapters and are NOT used by new
# T1.3 endpoints.
#
# Policy lifecycle:  Draft → PendingApproval → Approved | Rejected
#                    Approved → Superseded (newer policy approved) | Expired
# BR-03: full scope overlap + time overlap → auto-supersede
# BR-03: partial scope overlap + time overlap → HTTP 409 block
# BR-06: only Approved + within [effective_from, effective_to] is live


class DiscountTierSchema(BaseModel):
    min_qty: int = Field(..., ge=1, description="Inclusive lower bound")
    max_qty: Optional[int] = Field(
        default=None, ge=1,
        description="Inclusive upper bound; null = unlimited"
    )
    percent: float = Field(..., ge=0, le=100, description="Discount percentage")


class PriceListBase(BaseModel):
    title: str = Field(..., max_length=200)
    product_id: str
    list_price: float = Field(..., ge=0, description="Giá niêm yết VND")
    effective_from: datetime
    effective_to: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=2000)


class PriceListCreate(PriceListBase):
    pass


class PriceListResponse(PriceListBase):
    id: str
    status: str
    created_by: str
    created_at: datetime
    submitted_at: Optional[datetime] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    rejection_note: Optional[str] = None


class DiscountPolicyBase(BaseModel):
    title: str = Field(..., max_length=200)
    product_ids: List[str] = Field(
        default_factory=list,
        description="Specific product IDs; empty = all products"
    )
    category_ids: List[str] = Field(
        default_factory=list,
        description="Specific category IDs; empty = all categories"
    )
    tiers: List[DiscountTierSchema] = Field(
        ...,
        min_length=1,
        description="At least one tier is required"
    )
    effective_from: datetime
    effective_to: Optional[datetime] = None


class DiscountPolicyCreate(DiscountPolicyBase):
    pass


class DiscountPolicyResponse(DiscountPolicyBase):
    id: str
    status: str
    created_by: str
    created_at: datetime
    submitted_at: Optional[datetime] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    rejection_note: Optional[str] = None


class PolicyDecision(BaseModel):
    decision: Literal["approve", "reject"] = Field(
        ..., description="Either 'approve' or 'reject'"
    )
    note: Optional[str] = Field(default=None, max_length=2000)


class PolicyExpireRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=2000)


class ActivePolicyResponse(BaseModel):
    """Rule Engine output for get_active_policy."""
    product_id: str
    qty: int
    as_of: datetime
    price_list: Optional[PriceListResponse] = None
    discount_policy_id: Optional[str] = None
    discount_policy_title: Optional[str] = None
    selected_tier: Optional[DiscountTierSchema] = None
    unit_price_before_discount: float
    discount_percent: float = 0.0
    unit_price_after_discount: float
    total_price: float


class PolicyOverlapWarning(BaseModel):
    """Returned alongside a successful approval when another approved
    policy has a time overlap. The response includes this so the FE can
    surface a confirmation dialog."""
    superseded_policy_id: str
    superseded_policy_title: str
    reason: str  # "full_scope_overlap" | "partial_scope_overlap"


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


# T2.2 — KnowledgeSnapshot contract for the CAA layer (T3.1).
class KnowledgeSnapshotDocVersion(BaseModel):
    """One row of ``included_doc_versions``.

    Carries enough info that the CAA layer (T3.1) can reference the
    exact source for every citation without re-querying MongoDB.
    """
    doc_id: str
    version_id: str
    version_no: int
    title: str
    token_count: int


class KnowledgeSnapshotPolicyVersion(BaseModel):
    policy_id: str
    version_no: int


class KnowledgeSnapshotResponse(BaseModel):
    """One immutable snapshot of the approved knowledge base.

    ``snapshot_version`` is the foreign key every AI ``Message``
    produced by T3.x will carry, so we can answer "what did the model
    see?" months after the fact.
    """
    id: str
    snapshot_version: int
    built_at: datetime
    included_doc_versions: List[KnowledgeSnapshotDocVersion]
    included_policy_versions: List[KnowledgeSnapshotPolicyVersion]
    product_data_hash: str
    total_tokens: int


class KnowledgeSnapshotVersionsResponse(BaseModel):
    """Debug helper — returns all known snapshot versions, newest first."""
    versions: List[int]
    latest: Optional[int] = None


# NOTE: The legacy ``DocumentResponse`` class used to live here with the
# fields ``file_path`` and ``extracted_text_preview``. It was the schema
# for the pre-T1.2 flat ``documents`` collection. T1.2 introduces a new
# ``DocumentResponse`` (with ``latest_version_no`` + ``latest_status``)
# earlier in this file. The old shape is no longer used by any router —
# all references have been migrated to the new Document +
# DocumentVersion response models. Keep the comment as a breadcrumb so
# future readers don't re-add a stale version of this class.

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


# ================= ASSISTANT ASK (T3.2) =================
# Public contract for ``POST /api/v1/assistant/ask``. Response shape
# mirrors ``contracts/assistant_ask_response.schema.json`` so the FE
# CitationPanel and History pages consume the JSON verbatim.
from typing import Literal as _Literal


#: Outcome of an assistant ask. Frozen by the contract schema.
AssistantOutcome = _Literal["OK", "NO_DATA", "FALLBACK", "CORRECTED"]
#: Build mode used for this ask. Mirrors ContextBuild.mode.
AssistantMode = _Literal["FULL_CONTEXT", "DOS_RAG", "FALLBACK"]


class AssistantAskRequest(BaseModel):
    """Body of ``POST /api/v1/assistant/ask``.

    Mirrors the T3.1 ``ContextPreviewRequest`` shape so the same CAA
    entry point is reused end-to-end. ``qty`` only affects Rule-Engine
    fact generation (tier selection).
    """

    query: str = Field(..., min_length=1, max_length=4000)
    qty: int = Field(default=1, ge=1, le=10_000)
    product_keywords: Optional[List[str]] = None
    #: Mode override for the assistant UI. ``assistant`` is the default
    #: sales-copilot path; ``qa`` keeps the legacy behaviour. The endpoint
    #: currently treats both the same way — kept for future branching.
    mode: Optional[_Literal["assistant", "qa"]] = "assistant"


class AssistantCitation(BaseModel):
    """One citation row embedded in ``AssistantAskResponse.citations``."""

    source_type: _Literal["document", "product", "policy"]
    source_id: str
    version_no: int
    snippet_ref: Optional[str] = None
    excerpt: Optional[str] = None


class AssistantAskResponse(BaseModel):
    """Response of ``POST /api/v1/assistant/ask``.

    Field set mirrors ``contracts/assistant_ask_response.schema.json`` 1-1
    so the JSON Schema validator (``scripts/validate_contracts.py``) and
    the FE citation panel can rely on a single source of truth.
    """

    answer: str
    citations: List[AssistantCitation] = Field(default_factory=list)
    context_build_id: str = Field(..., min_length=1)
    outcome: AssistantOutcome
    mode: AssistantMode
    snapshot_version: int = Field(..., ge=1)
    latency_ms: int = Field(..., ge=0)
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    ttft_ms: Optional[int] = None
    model_used: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
    recommended_products: List[Dict[str, Any]] = Field(default_factory=list)


# ================= HEALTH =================
class HealthResponse(BaseModel):
    status: str
    database: str
    ai_provider: str
    timestamp: datetime
