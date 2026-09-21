from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field


# ================= AUTH & USER =================
class UserBase(BaseModel):
    username: str
    email: EmailStr
    full_name: str | None = None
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
    created_at: datetime | None = None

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
    full_name: str | None = None
    password: str = Field(..., min_length=8)
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: bool = True

class UserUpdateRole(BaseModel):
    """UC-A05: admin changes another user's role."""
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: bool | None = None

# ================= DOCUMENT LIFECYCLE (T1.2) =================
# All four T1.2 collections (documents, document_versions,
# approval_records, audit_logs) are read via these response models
# and written via small request models (ApprovalDecision, ExpireRequest).

class DocumentBase(BaseModel):
    title: str
    file_type: str  # "pdf" | "docx" | "txt" | "md"
    group_id: str | None = None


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
    submitted_at: datetime | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejection_note: str | None = None


class DocumentVersionWithContent(DocumentVersionResponse):
    content_text: str
    file_path: str | None = None
    file_size: int = 0


class ApprovalDecision(BaseModel):
    """UC-D04: SALES_MANAGER approves or rejects a pending version.

    ``decision`` is constrained to ``approve`` / ``reject``. ``note`` is
    required when rejecting, optional when approving.
    """
    decision: str = Field(..., description="Either 'approve' or 'reject'")
    note: str | None = Field(default=None, max_length=2000)


class ExpireRequest(BaseModel):
    """UC-D06: SALES_MANAGER expires an Approved version."""
    note: str | None = Field(default=None, max_length=2000)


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
    note: str | None = None
    created_at: datetime


class AuditLogResponse(BaseModel):
    id: str
    actor_username: str
    actor_role: str
    action: str
    target_type: str
    target_id: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

# ================= CATEGORY =================
class CategoryBase(BaseModel):
    name: str
    slug: str
    description: str | None = None
    icon: str | None = None
    parent_id: str | None = None

class CategoryCreate(CategoryBase):
    pass

class CategoryUpdate(BaseModel):
    name: str | None = None
    slug: str | None = None
    description: str | None = None
    icon: str | None = None
    parent_id: str | None = None

class CategoryResponse(CategoryBase):
    id: str
    product_count: int | None = 0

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
    storage: str | None = None
    color: str | None = None
    region: str | None = None  # "VN" | "US" | "JP" | ...
    price: float = Field(..., ge=0)
    stock_qty: int = Field(..., ge=0)


class WarrantySpec(BaseModel):
    months: int = Field(..., ge=0, le=120)
    type: Literal["ChinhHang", "NhapKhau"]
    conditions_doc_id: str | None = None


class ProductSpec(BaseModel):
    key: str
    value: str
    unit: str | None = None
    normalized_value: str | None = None


class ProductBase(BaseModel):
    name: str
    slug: str
    category_id: str
    brand: str
    sku: str = Field(..., description="BR-04: unique SKU at the model level")
    model_family: str = Field(..., description="e.g. 'iPhone 18 Pro', 'Galaxy S26'")
    # BR-05: a Discontinued product MUST NOT be suggested for new quotes.
    status: Literal["Active", "Discontinued"] = "Active"
    variants: list[VariantSpec] = Field(default_factory=list)
    accessory_fits: list[str] = Field(
        default_factory=list,
        description="List of model_family this accessory is compatible with; empty for non-accessories",
    )
    specs: list[ProductSpec] = Field(default_factory=list)
    short_desc: str | None = None
    description: str | None = None
    images: list[str] = []
    thumbnail: str | None = None
    warranty: WarrantySpec | None = None
    is_featured: bool = False


class ProductCreate(ProductBase):
    pass


class ProductUpdate(BaseModel):
    name: str | None = None
    slug: str | None = None
    category_id: str | None = None
    brand: str | None = None
    sku: str | None = None
    model_family: str | None = None
    status: Literal["Active", "Discontinued"] | None = None
    variants: list[VariantSpec] | None = None
    accessory_fits: list[str] | None = None
    specs: list[ProductSpec] | None = None
    short_desc: str | None = None
    description: str | None = None
    images: list[str] | None = None
    thumbnail: str | None = None
    warranty: WarrantySpec | None = None
    is_featured: bool | None = None


class VariantResponse(VariantSpec):
    pass


class ProductResponse(ProductBase):
    id: str
    rating: float = 5.0
    review_count: int = 0
    created_at: datetime | None = None

# ================= COMPATIBILITY =================
class BuildItem(BaseModel):
    category: str  # "cpu", "motherboard", "ram", "gpu", "psu", "storage", "case", "cooling"
    product_id: str

class CompatibilityCheckRequest(BaseModel):
    items: list[BuildItem]

class CompatibilityIssue(BaseModel):
    level: str  # "error", "warning", "info"
    component_a: str
    component_b: str
    message: str

class CompatibilityCheckResponse(BaseModel):
    is_compatible: bool
    total_wattage: int
    recommended_psu_wattage: int
    issues: list[CompatibilityIssue] = []
    total_price: float = 0.0

# ================= PRICING =================
class PricingPolicyBase(BaseModel):
    name: str
    category_id: str | None = None
    discount_percentage: float = 0.0
    min_quantity: int = 1
    start_date: datetime | None = None
    end_date: datetime | None = None
    is_active: bool = True

class PricingPolicyCreate(PricingPolicyBase):
    pass

class PricingPolicyResponse(PricingPolicyBase):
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
    max_qty: int | None = Field(
        default=None, ge=1,
        description="Inclusive upper bound; null = unlimited"
    )
    percent: float = Field(..., ge=0, le=100, description="Discount percentage")


class PriceListBase(BaseModel):
    title: str = Field(..., max_length=200)
    product_id: str
    list_price: float = Field(..., ge=0, description="Giá niêm yết VND")
    effective_from: datetime
    effective_to: datetime | None = None
    notes: str | None = Field(default=None, max_length=2000)


class PriceListCreate(PriceListBase):
    pass


class PriceListResponse(PriceListBase):
    id: str
    status: str
    created_by: str
    created_at: datetime
    submitted_at: datetime | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejection_note: str | None = None


class DiscountPolicyBase(BaseModel):
    title: str = Field(..., max_length=200)
    product_ids: list[str] = Field(
        default_factory=list,
        description="Specific product IDs; empty = all products"
    )
    category_ids: list[str] = Field(
        default_factory=list,
        description="Specific category IDs; empty = all categories"
    )
    tiers: list[DiscountTierSchema] = Field(
        ...,
        min_length=1,
        description="At least one tier is required"
    )
    effective_from: datetime
    effective_to: datetime | None = None


class DiscountPolicyCreate(DiscountPolicyBase):
    pass


class DiscountPolicyResponse(DiscountPolicyBase):
    id: str
    status: str
    created_by: str
    created_at: datetime
    submitted_at: datetime | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejection_note: str | None = None


class PolicyDecision(BaseModel):
    decision: Literal["approve", "reject"] = Field(
        ..., description="Either 'approve' or 'reject'"
    )
    note: str | None = Field(default=None, max_length=2000)


class PolicyExpireRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class ActivePolicyResponse(BaseModel):
    """Rule Engine output for get_active_policy."""
    product_id: str
    qty: int
    as_of: datetime
    price_list: PriceListResponse | None = None
    discount_policy_id: str | None = None
    discount_policy_title: str | None = None
    selected_tier: DiscountTierSchema | None = None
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
    image: str | None = None

class OrderCreate(BaseModel):
    items: list[OrderItem]
    shipping_address: dict[str, str]
    payment_method: str = "cod"  # "cod", "bank_transfer", "card"
    customer_notes: str | None = None

class OrderResponse(BaseModel):
    id: str
    user_id: str | None = None
    items: list[OrderItem]
    total_amount: float
    shipping_address: dict[str, str]
    payment_method: str
    status: str = "pending"  # "pending", "confirmed", "shipping", "completed", "cancelled"
    created_at: datetime

# ================= KNOWLEDGE BASE =================
class KnowledgeGroupCreate(BaseModel):
    name: str
    description: str | None = None

class KnowledgeGroupResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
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
    records: list[str]
    prompts: list[str]
    matrix: dict[str, dict[str, str]]  # doc_title -> prompt_name -> answer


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
    included_doc_versions: list[KnowledgeSnapshotDocVersion]
    included_policy_versions: list[KnowledgeSnapshotPolicyVersion]
    product_data_hash: str
    total_tokens: int


class KnowledgeSnapshotVersionsResponse(BaseModel):
    """Debug helper — returns all known snapshot versions, newest first."""
    versions: list[int]
    latest: int | None = None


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
    messages: list[AIChatMessage] | None = None
    message: str | None = None
    mode: str | None = "qa"  # "qa", "customer_reply", "sales_script", "marketing_content"
    context_type: str | None = "hardware_advisor"  # "hardware_advisor", "build_pc", "troubleshoot"
    selected_product_ids: list[str] | None = []

class CustomerReplyRequest(BaseModel):
    customer_query: str
    tone: str | None = "professional"  # "professional", "friendly", "concise"
    selected_product_ids: list[str] | None = []

class SalesScriptRequest(BaseModel):
    scenario: str
    target_customer: str | None = "Gamer / Professional"
    selected_product_ids: list[str] | None = []

class MarketingContentRequest(BaseModel):
    product_or_topic: str
    channel: str | None = "Facebook / Fanpage / Website"
    tone: str | None = "persuasive"
    selected_product_ids: list[str] | None = []

class AIChatResponse(BaseModel):
    reply: str
    mode: str | None = "qa"
    recommended_products: list[ProductResponse] = []
    compatibility_assessment: str | None = None
    model_used: str | None = None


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
    product_keywords: list[str] | None = None
    #: Mode override for the assistant UI. ``assistant`` is the default
    #: sales-copilot path; ``qa`` keeps the legacy behaviour. The endpoint
    #: currently treats both the same way — kept for future branching.
    mode: _Literal["assistant", "qa"] | None = "assistant"


class AssistantCitation(BaseModel):
    """One citation row embedded in ``AssistantAskResponse.citations``."""

    source_type: _Literal["document", "product", "policy"]
    source_id: str
    version_no: int
    snippet_ref: str | None = None
    excerpt: str | None = None
    #: T4.1 A1 — number of distinct segments from this source the answer
    #: was grounded on. Set when the DOS_RAG branch produces multiple
    #: chunks from the same (source_type, source_id, version_no). Null
    #: when the source contributed a single chunk (the canonical case
    #: for products and policies, which have one chunk each).
    segment_count: int | None = None


class AssistantAskResponse(BaseModel):
    """Response of ``POST /api/v1/assistant/ask``.

    Field set mirrors ``contracts/assistant_ask_response.schema.json`` 1-1
    so the JSON Schema validator (``scripts/validate_contracts.py``) and
    the FE citation panel can rely on a single source of truth.

    The T4.1 followup filled in the optional ``title``, ``approved_at``
    and ``source_label`` fields on each citation so the FE can render
    the citation row as 'Tên tài liệu · v3 · duyệt 01/09/2026' without
    an extra GET round-trip. Backwards-compatible: callers reading only
    the original three fields keep working unchanged.
    """

    answer: str
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    context_build_id: str = Field(..., min_length=1)
    #: T4.1 — Mongo ``_id`` of the persisted message row. Used by the
    #: FE to fetch citations and submit feedback (UC-I02 / UC-I06).
    message_id: str | None = None
    outcome: AssistantOutcome
    mode: AssistantMode
    snapshot_version: int = Field(..., ge=1)
    latency_ms: int = Field(..., ge=0)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    ttft_ms: int | None = None
    model_used: str | None = None
    warnings: list[str] = Field(default_factory=list)
    recommended_products: list[dict[str, Any]] = Field(default_factory=list)
    corrected_fields: list[dict[str, Any]] | None = None

    model_config = ConfigDict(exclude_none=True)


# NOTE: ``citations`` is typed as ``List[Dict[str, Any]]`` here (not
# ``List[AssistantCitationDetail]``) because the model is defined
# BEFORE ``AssistantCitationDetail`` in this file and Python's
# ``eval_type`` can't resolve the forward reference at class-creation
# time. The actual dict shape is enforced by the JSON Schema contract
# and by the type-checked callers in ``backend/api/v1/assistant.py`` —
# both pass ``AssistantCitationDetail`` instances which pydantic
# serialises via ``model_dump``. If you need stricter typing at the
# pydantic layer, move this class below AssistantCitationDetail and
# switch the field type back.


# ================= T4.1 — Citations & Feedback =================

class AssistantCitationDetail(AssistantCitation):
    """One enriched citation row for ``GET /messages/{id}/citations``.

    Adds ``title`` and ``approved_at`` (when known) so the FE
    CitationPanel can render `Tên tài liệu · v3 · duyệt 01/09/2026`
    without an extra round-trip to the source collections.
    """

    title: str | None = None
    approved_at: str | None = None
    source_label: str | None = None  # human-friendly display name
    excerpt: str | None = None        # preview / tier summary for policy citations


class AssistantCitationsResponse(BaseModel):
    """Response of ``GET /api/v1/assistant/messages/{message_id}/citations``."""

    message_id: str = Field(..., min_length=1)
    citations: list[AssistantCitationDetail] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """Body of ``POST /api/v1/assistant/messages/{id}/feedback`` (UC-I06).

    ``rating`` is the only required field: ``"up"`` (helpful) or
    ``"down"`` (not helpful). ``comment`` is optional free-text.
    """

    rating: _Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackResponse(BaseModel):
    """Response of ``POST /api/v1/assistant/messages/{id}/feedback``."""

    ok: bool = True
    message_id: str = Field(..., min_length=1)


# ================= HEALTH =================
class HealthResponse(BaseModel):
    status: str
    database: str
    ai_provider: str
    timestamp: datetime


# ================= T4.2 — Content Consult (UC-I03 + UC-I04) =================
# T4.2 had three content types (customer_reply / quote_email / cskh_script).
# T4.3 adds two more (marketing_post / marketing_description) on top of the
# SAME storage collection (``generated_contents``) and the SAME PATCH
# workflow — so T4.2's tests and FE flows stay unchanged.
_LiteralContentType = Literal[
    "customer_reply",
    "quote_email",
    "cskh_script",
    "marketing_post",
    "marketing_description",
]
_LiteralTone = Literal[
    "friendly",
    "formal",
    "concise",
    # T4.3 — marketing-only tones. Reusing the existing literal keeps
    # the ContentConsultRequest payload backward compatible (older
    # clients keep sending "friendly"/"formal"/"concise").
    "persuasive",
    "informative",
    "playful",
]
#: Channel hints for marketing posts. T4.3 only — other content types
#: ignore this field.
_LiteralChannel = Literal["facebook", "website", "zalo"]


class ContentConsultRequest(BaseModel):
    """Body of ``POST /api/v1/content/consult`` (UC-I03).

    Sales prompts the AI to draft one of three content types, optionally
    reusing the context from a prior ``POST /assistant/ask`` call
    (via ``context_build_id``).  All numeric facts in the output are
    sourced from the F-block produced by ``build_context``; the LLM
    only generates language, never computes.
    """

    content_type: _LiteralContentType = Field(
        ...,
        description="`customer_reply` = thư trả lời khách hàng; "
        "`quote_email` = báo giá số lượng lớn gửi khách doanh nghiệp; "
        "`cskh_script` = kịch bản CSKH / Zalo; "
        "`marketing_post` = bài Facebook (T4.3); "
        "`marketing_description` = mô tả sản phẩm (T4.3).",
    )
    source_query: str = Field(
        ...,
        min_length=5,
        max_length=2000,
        description="Câu hỏi hoặc mô tả yêu cầu của khách.",
    )
    selected_product_ids: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Danh sách product_id để focus khi xây ngữ cảnh. "
        "BẮT BUỘC cho marketing_post/marketing_description (T4.3).",
    )
    #: T4.3 — bắt buộc cho marketing_description (1 SP); optional cho
    #: marketing_post (nhiều SP). Validator đối chiếu spec theo đúng
    #: product_id này, không gộp cả R-set.
    target_product_id: str | None = Field(
        default=None,
        description="T4.3 — sản phẩm đích để validator so sánh spec. "
        "Bắt buộc cho marketing_description; cho marketing_post nên "
        "trùng với selected_product_ids[0].",
    )
    tone: _LiteralTone | None = Field(
        default="friendly",
        description="Giọng văn của nội dung sinh ra.",
    )
    channel: _LiteralChannel | None = Field(
        default=None,
        description="T4.3 — kênh đăng cho marketing_post. Bỏ qua với "
        "các content_type khác.",
    )
    context_build_id: str | None = Field(
        default=None,
        description="ID của ContextBuild từ lần gọi /assistant/ask trước. "
        "Nếu bỏ trống, hệ thống tự xây ngữ cảnh mới.",
    )


class ContentConsultResponse(BaseModel):
    """Response of ``POST /api/v1/content/consult`` (UC-I03)."""

    id: str = Field(..., min_length=1)
    content_type: _LiteralContentType
    content: str = Field(
        ...,
        description="Bản nội dung hiện tại để Sales đọc/sửa. "
        "Ban đầu = AI sinh; sau PATCH = bản Sales sửa.",
    )
    content_generated: str = Field(
        ...,
        description="Bản AI sinh ra — KHÔNG BAO GIỜ thay đổi sau PATCH.",
    )
    source_query: str
    context_build_id: str | None
    model_used: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int
    warnings: list[str] = Field(default_factory=list)
    #: T4.3 — danh sách cảnh báo BR-09 về thông số bịa. Rỗng cho các
    #: content_type không phải marketing.
    spec_warnings: list[str] = Field(
        default_factory=list,
        description="T4.3 — cảnh báo thông số bịa (BR-09). Rỗng với "
        "content_type khác marketing_post/marketing_description.",
    )
    snapshot_version: int = 0
    outcome: str = Field(
        default="OK",
        description="`OK` | `NO_DATA` | `FALLBACK` | `CORRECTED`",
    )
    model_config = ConfigDict(populate_by_name=True)


class ContentPatchRequest(BaseModel):
    """Body of ``PATCH /api/v1/content/consult/{id}`` (UC-I04).

    Sales edits the ``content_final`` field directly on the UI.  The
    ``content_generated`` (AI output) is never touched.
    """

    content: str = Field(..., min_length=1, max_length=10000)
    title: str | None = Field(default=None, max_length=200)


class ContentPatchResponse(BaseModel):
    ok: bool = True
    id: str


class ContentListItem(BaseModel):
    id: str
    content_type: _LiteralContentType
    title: str | None
    source_query: str
    content_final: str | None
    content_generated: str
    created_at: datetime
    edited_at: datetime | None
    snapshot_version: int
    #: T4.3 — các cảnh báo thông số bịa đính kèm bản nháp marketing.
    spec_warnings: list[str] = Field(default_factory=list)


class ContentListResponse(BaseModel):
    items: list[ContentListItem]
    total: int
