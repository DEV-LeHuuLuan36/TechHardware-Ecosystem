from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class UserBase(BaseModel):
    username: str
    email: EmailStr
    full_name: str | None = None
    role: str = "SALES"

class UserCreate(UserBase):
    password: str

class UserLogin(BaseModel):
    username: str
    password: str
    remember: bool = False

class UserResponse(UserBase):
    id: str
    is_active: bool = True
    created_at: datetime | None = None
    manager_username: str | None = None

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse

class PasswordChange(BaseModel):
    """Change own password; current password required for authorization."""
    current_password: str = Field(..., min_length=1, description="Plaintext current password")
    new_password: str = Field(..., min_length=8, description="New password, >= 8 chars")

class UserCreateByAdmin(BaseModel):
    """Admin creates a user with a specific role."""
    username: str = Field(..., min_length=3, max_length=64)
    email: EmailStr
    full_name: str | None = None
    password: str = Field(..., min_length=8)
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: bool = True
    manager_username: str | None = Field(
        default=None,
        description="Username of the direct manager (SALES_MANAGER).",
    )

class UserUpdateRole(BaseModel):
    """Admin updates another user's role."""
    role: str = Field(..., description="One of SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN")
    is_active: bool | None = None
    manager_username: str | None = Field(
        default=None,
        description="Username of the direct manager (SALES_MANAGER).",
    )

                                                               
                                                          

class DocumentBase(BaseModel):
    title: str
    file_type: str
    group_id: str | None = None


class DocumentCreate(DocumentBase):


    pass


class DocumentResponse(DocumentBase):
    id: str
    created_at: datetime
    latest_version_no: int = 0
    latest_status: str = "Draft"
    kind: str | None = None
    scope: str | None = None
    docx_session_id: str | None = None
    docx_session_no: int | None = None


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
    """Approve or reject a pending document version."""

    decision: str = Field(..., description="Either 'approve' or 'reject'")
    note: str | None = Field(default=None, max_length=2000)


class ExpireRequest(BaseModel):
    """Expire an Approved document version."""
    note: str | None = Field(default=None, max_length=2000)


class VersionDiffResponse(BaseModel):
    document_id: str
    v1_no: int
    v2_no: int
    v1_status: str
    v2_status: str
    added_lines: int
    removed_lines: int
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

                                                                       
from typing import List as _List


class VariantSpec(BaseModel):
    variant_sku: str = Field(..., description="Unique variant SKU: STORAGE-COLOR-REGION")
    storage: str | None = None
    color: str | None = None
    region: str | None = None
    price: float = Field(..., ge=0)
    #: ``None`` means the catalogue carries no confirmed inventory number.
    stock_qty: int | None = Field(default=None, ge=0)
    image_url: str | None = None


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
    current_session_id: str | None = None

class BuildItem(BaseModel):
    category: str
    product_id: str

class CompatibilityCheckRequest(BaseModel):
    items: list[BuildItem]

class CompatibilityIssue(BaseModel):
    level: str
    component_a: str
    component_b: str
    message: str

class CompatibilityCheckResponse(BaseModel):
    is_compatible: bool
    total_wattage: int
    recommended_psu_wattage: int
    issues: list[CompatibilityIssue] = []
    total_price: float = 0.0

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
    # Sessions imported from DOCX without a promo-date column leave the
    # effective date empty, so the response must tolerate a null value.
    effective_from: datetime | None = None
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
    reason: str


class KnowledgeGroupCreate(BaseModel):
    name: str
    description: str | None = None

class KnowledgeGroupResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    document_count: int = 0
    created_at: datetime | None = None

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


class KnowledgeSnapshotDocVersion(BaseModel):
    """One row of included_doc_versions in a knowledge snapshot."""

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


class AIChatMessage(BaseModel):
    role: str
    content: str

class AIChatRequest(BaseModel):
    messages: list[AIChatMessage] | None = None
    message: str | None = None
    mode: str | None = "qa"
    context_type: str | None = "hardware_advisor"
    selected_product_ids: list[str] | None = []

class CustomerReplyRequest(BaseModel):
    customer_query: str
    tone: str | None = "professional"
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


                                                          
from typing import Literal as _Literal

AssistantOutcome = _Literal["OK", "NO_DATA", "FALLBACK", "CORRECTED", "NEEDS_CLARIFICATION"]
AssistantMode = _Literal["FULL_CONTEXT", "DOS_RAG", "FALLBACK"]


class AssistantAskRequest(BaseModel):
    """Body of POST /api/v1/assistant/ask."""

    query: str = Field(..., min_length=1, max_length=4000)
    qty: int = Field(default=1, ge=1, le=10_000)
    product_keywords: list[str] | None = None
    mode: _Literal["assistant", "qa"] | None = "assistant"
    tone: _Literal["friendly", "formal", "concise"] | None = "friendly"
    selected_variant_sku: str | None = Field(default=None, max_length=64)
    selected_storage: str | None = Field(default=None, max_length=32)
    selected_color: str | None = Field(default=None, max_length=64)
    selected_product_id: str | None = Field(default=None, max_length=64)
    clarification_id: str | None = Field(default=None, max_length=64)
    option_id: str | None = Field(default=None, max_length=128)
    is_skip: bool = Field(default=False)
    custom_input: str | None = Field(default=None, max_length=500)
    conversation_id: str | None = Field(
        default=None,
        max_length=64,
        description="Stateful conversation id. Frontend should "
        "generate this once per chat session and reuse it across "
        "turns. The backend will create the row on the first call "
        "and return it in every response.",
    )
    request_id: str | None = Field(
        default=None,
        max_length=64,
        description="Client-generated turn id. Same value across "
        "retries is a no-op (the existing assistant message is "
        "returned). Omit to let the backend assign one.",
    )


class AssistantCitation(BaseModel):
    """One citation row embedded in ``AssistantAskResponse.citations``."""

    source_type: _Literal["document", "product", "policy"]
    source_id: str
    version_no: int
    snippet_ref: str | None = None
    excerpt: str | None = None
                                                                        
    segment_count: int | None = None


class AssistantAskResponse(BaseModel):
    """Response of POST /api/v1/assistant/ask."""

    answer: str
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    context_build_id: str = Field(..., min_length=1)
                                                                     
                                                                   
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
    conversation_id: str | None = None
    needs_clarification: dict[str, Any] | None = None
    stream_mode: str | None = None
    stream_branch: str | None = None
    first_delta_ms: int | None = None
    ollama_done_ms: int | None = None
    stream_conflict: str | None = None
    verified_alternative: str | None = None

    model_config = ConfigDict(exclude_none=True)




                                                                 

class AssistantCitationDetail(AssistantCitation):


    title: str | None = None
    approved_at: str | None = None
    source_label: str | None = None
    excerpt: str | None = None


class AssistantCitationsResponse(BaseModel):
    """Response of ``GET /api/v1/assistant/messages/{message_id}/citations``."""

    message_id: str = Field(..., min_length=1)
    citations: list[AssistantCitationDetail] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """Body of POST /api/v1/assistant/messages/{id}/feedback.

    A second submission supersedes the first but keeps the prior vote
    in the stored history. Setting ``rating`` to ``None`` (or omitting
    the field entirely) clears the current feedback. ``expected_version``
    lets the caller detect a concurrent write and fail with 409.
    """

    rating: _Literal["up", "down"] | None = None
    comment: str | None = Field(default=None, max_length=2000)
    suggested_answer: str | None = Field(default=None, max_length=8000)
    expected_version: int | None = Field(default=None, ge=0)


class FeedbackResponse(BaseModel):
    """Response of ``POST /api/v1/assistant/messages/{id}/feedback``."""

    ok: bool = True
    message_id: str = Field(..., min_length=1)


class HealthResponse(BaseModel):
    status: str
    database: str
    ai_provider: str
    timestamp: datetime


                                                                              
                                                         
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
    "persuasive",
    "informative",
    "playful",
]
                                                                     
_LiteralChannel = Literal["facebook", "website", "zalo"]


class ContentConsultRequest(BaseModel):
    """Body of POST /api/v1/content/consult.

    Three legacy shapes are supported for backward compatibility with
    older Sales Portal clients:

    1. ``customer_reply`` / ``quote_email`` / ``cskh_script`` —
       ``source_query`` is the question. ``selected_product_ids`` and
       ``target_product_id`` stay optional.
    2. ``marketing_post`` — used to require ``selected_product_ids``.
       New clients SHOULD send the simpler
       ``{"product_id": "...", "topic": "..."}`` shape; the old
       ``selected_product_ids`` array is still read so legacy clients
       keep working.
    3. ``marketing_description`` — same as marketing_post.

    ``channel`` is accepted but never required for marketing_post.
    The AI prompt no longer references the channel name; it stays in
    the request only so old clients do not 422.
    """

    content_type: _LiteralContentType = Field(
        ...,
        description="`customer_reply` = thư trả lời khách hàng; "
        "`quote_email` = báo giá số lượng lớn gửi khách doanh nghiệp; "
        "`cskh_script` = kịch bản CSKH / Zalo; "
        "`marketing_post` = bài đăng sản phẩm; "
        "`marketing_description` = mô tả sản phẩm.",
    )
    source_query: str | None = Field(
        default=None,
        max_length=2000,
        description="Legacy field — câu hỏi hoặc mô tả yêu cầu. "
        "For marketing types the new ``topic`` field is preferred; "
        "``source_query`` is still accepted for backward compatibility "
        "and falls back to ``topic`` / product name when missing.",
    )
    product_id: str | None = Field(
        default=None,
        max_length=128,
        description="Sản phẩm đích — một sản phẩm duy nhất. Chấp nhận cả "
        "Mongo _id lẫn sku; backend sẽ chuẩn hoá về _id. KHÔNG bắt buộc: "
        "khi thiếu, backend tự nhận diện sản phẩm từ yêu cầu văn bản.",
    )
    topic: str | None = Field(
        default=None,
        max_length=2000,
        description="Chủ đề gợi ý cho marketing_post / marketing_description. "
        "Không bắt buộc; có thể chứa tên sản phẩm khác mà AI vẫn viết "
        "cho sản phẩm đích. Để trống → viết bài chung cho sản phẩm đích.",
    )
    previous_content: str | None = Field(
        default=None,
        max_length=8000,
        description="Nội dung bài đã sinh ở lượt trước. Khi người dùng yêu cầu "
        "chỉnh sửa (rút gọn, đổi giọng, bỏ giá), client gửi kèm bài cũ để AI "
        "sửa đúng bài đó thay vì viết lại từ đầu.",
    )
    selected_product_ids: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Danh sách product_id legacy cho marketing_post. "
        "New clients gửi ``product_id``; legacy clients gửi mảng này.",
    )
                                                                     
                                                                    
                                          
    target_product_id: str | None = Field(
        default=None,
        description="Sản phẩm đích để validator so sánh spec. "
        "Bắt buộc cho marketing_description; cho marketing_post nên "
        "trùng với selected_product_ids[0].",
    )
    tone: _LiteralTone | None = Field(
        default="friendly",
        description="Giọng văn của nội dung sinh ra.",
    )
    channel: _LiteralChannel | None = Field(
        default=None,
        description="Legacy field — kênh đăng cho marketing_post. "
        "Backend KHÔNG còn đưa channel vào prompt; trường vẫn được "
        "chấp nhận để client cũ không bị 422.",
    )
    context_build_id: str | None = Field(
        default=None,
        description="ID của ContextBuild từ lần gọi /assistant/ask trước. "
        "Nếu bỏ trống, hệ thống tự xây ngữ cảnh mới.",
    )
    conversation_id: str | None = Field(
        default=None,
        max_length=128,
        description="Hội thoại cha, để bài sinh ra gắn vào đúng luồng "
        "chat và được khôi phục khi tải lại trang. Bài cũ không có "
        "trường này thì không được gán vào hội thoại nào.",
    )
    tone_at_turn: str | None = Field(
        default=None,
        max_length=32,
        description="Giọng văn đang dùng tại lượt sinh bài, để khôi "
        "phục đúng chế độ sau khi tải lại.",
    )
    quote_unit_price_before_discount: float | None = Field(default=None, ge=0)
    quote_discount_percent: float | None = Field(default=None, ge=0, le=100)
    quote_unit_price_after_discount: float | None = Field(default=None, ge=0)
    quote_total_price: float | None = Field(default=None, ge=0)
    quote_qty: int | None = Field(default=None, ge=1)
    quote_selected_tier: dict[str, Any] | None = Field(default=None)
    quote_discount_policy_title: str | None = Field(default=None, max_length=200)
    quote_warranty_months: int | None = Field(default=None, ge=0, le=120)

    infer_content_type: bool = Field(
        default=False,
        description="Cho phép server tự suy ra content_type "
        "(customer_reply / quote_email / cskh_script) từ nội dung "
        "`source_query`. Chỉ áp dụng cho nhóm trả lời khách hàng; "
        "hai loại marketing luôn do client chỉ định.",
    )

    @model_validator(mode="after")
    def _legacy_source_query_required(self):
        """Non-marketing types still require ``source_query``.

        Marketing types (``marketing_post``, ``marketing_description``)
        compose the prompt from ``product_id`` + ``topic`` server-side,
        so the user-supplied ``source_query`` is optional for them.
        Other content types depend on ``source_query`` as the question
        that drives the AI, so a missing value must raise at the
        schema layer (the same place legacy clients already validate).
        """
        if self.content_type in ("marketing_post", "marketing_description"):
            return self
        if not self.source_query or len(self.source_query.strip()) < 5:
            raise ValueError(
                "source_query must be at least 5 characters for "
                f"{self.content_type!r}",
            )
        return self


class ContentConsultResponse(BaseModel):
    """Response of POST /api/v1/content/consult."""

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
                                                                    
                                         
    spec_warnings: list[str] = Field(
        default_factory=list,
        description="Cảnh báo thông số bịa (BR-09). Rỗng với "
        "content_type khác marketing_post/marketing_description.",
    )
    snapshot_version: int = 0
    outcome: str = Field(
        default="OK",
        description="`OK` | `NO_DATA` | `FALLBACK` | `CORRECTED`",
    )
    feedback_rating: _Literal["up", "down", None] | None = None
    quote_figures: dict[str, Any] | None = Field(
        default=None,
        description="Rule Engine figures echoed back for quote_email "
        "drafts so the FE can show and re-use them.",
    )
    conversation_id: str | None = None
    tone: str | None = None
    model_config = ConfigDict(populate_by_name=True)


class ContentPatchRequest(BaseModel):
    """Body of PATCH /api/v1/content/consult/{id}."""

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
    spec_warnings: list[str] = Field(default_factory=list)
    quote_figures: dict[str, Any] | None = Field(default=None)
    feedback_rating: _Literal["up", "down", None] | None = None


class ContentListResponse(BaseModel):
    items: list[ContentListItem]
    total: int
