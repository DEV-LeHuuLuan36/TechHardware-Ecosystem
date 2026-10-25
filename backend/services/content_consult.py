


from __future__ import annotations

import logging
import re
import time
import unicodedata
from typing import Any

from services.llm_gateway import LLMRequest, llm_gateway
from services.answer_validator import (
    RULE_HALLUCINATED_SPEC,
    validate_answer,
)
from services.quote_content import (
    DEFAULT_INTRO_VI,
    DEFAULT_OUTRO_VI,
    QuoteFigures,
    assemble_full_text,
    compose_quote_body,
    detect_numbers_in_text,
    validate_full_text,
)
from repositories.generated_contents import generated_contents_repo

logger = logging.getLogger("uvicorn.error")

# ---------------------------------------------------------------------------
# Prompt templates — one per content_type
# ---------------------------------------------------------------------------

_TONE_LABEL = {
    "friendly": "thân thiện, gần gũi",
    "formal": "trang trọng, lịch sự",
    "concise": "ngắn gọn, đi thẳng vào vấn đề",
                                                               
    # typo still produces something sensible.
    "persuasive": "thuyết phục",
    "informative": "thông tin, rõ ràng",
    "playful": "vui nhộn, gần gũi",
}

                                                          
_CHANNEL_LABEL = {
    "facebook": "Facebook / Fanpage",
    "website": "Website bán hàng",
    "zalo": "Zalo OA",
}

def _build_system_prompt(tone: str, content_type: str = "") -> str:
    # A customer reply answers a support/policy question, not a
    # marketing brief. Framing every task as "nội dung bán hàng" made
    # the model treat a return request as out of scope and decline it
    # ("không thể giúp bạn viết nội dung bán hàng"). The reply role is
    # named explicitly so the model knows the task IS allowed.
    if content_type == "customer_reply":
        role = (
            "Bạn là trợ lý trả lời khách hàng của cửa hàng bán thiết bị "
            "công nghệ nguyên bộ. Việc của bạn là SOẠN LỜI NHẮN trả lời "
            "khách, kể cả khi khách hỏi về giá, bảo hành, chính sách đổi trả "
            "hoặc yêu cầu giao dịch. Đây là công việc được giao — KHÔNG từ "
            "chối và KHÔNG nói rằng không thể viết. Nếu ngữ cảnh thiếu dữ "
            "liệu để trả lời thì nói rõ là chưa có thông tin đó trong hệ "
            "thống và hỏi khách bổ sung — đó là câu trả lời đúng, KHÔNG "
            "phải là từ chối."
        )
    else:
        role = (
            "Bạn là trợ lý viết nội dung bán hàng nội bộ của cửa hàng bán "
            "thiết bị công nghệ nguyên bộ."
        )
    return (
        f"{role}\n"
        "NGUYÊN TẮC TUYỆT ĐỐI:\n"
        "1. Chỉ dùng thông tin có trong phần [NGỮ CẢNH ĐÃ DUYỆT] bên dưới. "
        "KHÔNG bịa thêm thông số kỹ thuật, giá, hay chính sách không có trong ngữ cảnh.\n"
        "2. Mọi số tiền, phần trăm chiết khấu, thời hạn bảo hành phải trích "
        "từ phần [SỰ KIỆN ĐÃ XÁC MINH] trong ngữ cảnh. "
        "Không tự tính toán lại.\n"
        "3. Nếu ngữ cảnh không chứa thông tin cần thiết, ghi rõ 'Không có "
        "thông tin trong hệ thống' thay vì bịa.\n"
        "4. Viết bằng tiếng Việt, giọng {tone}.\n"
        "5. Không dùng emoji trong nội dung chính thức gửi khách.\n"
    ).format(tone=_TONE_LABEL.get(tone, "thân thiện, gần gũi"))

CUSTOMER_REPLY_INSTRUCTION = """\
Viết LỜI NHẮN TRẢ LỜI KHÁCH HÀNG ngắn gọn bằng tiếng Việt.

Dựa trên yêu cầu: "{query}"

Đây là tin nhắn chat gửi thẳng cho khách, KHÔNG phải email và KHÔNG
phải thư công sở.

NGƯỜI ĐỌC TIN NHẮN LÀ KHÁCH HÀNG, KHÔNG PHẢI NGƯỜI ĐẶT YÊU CẦU.
Trong tin nhắn, "bạn" LUÔN chỉ khách hàng. TUYỆT ĐỐI không nói với người
đặt yêu cầu ("Bạn muốn tôi trả lời...", "Bạn cần tôi trả lời...",
"Tôi xin lỗi vì chưa hiểu yêu cầu của bạn") — tin nhắn đó gửi cho khách
sẽ vô nghĩa.

Hình thức BẮT BUỘC:
- Tối đa 3 câu, dạng tin nhắn. TUYỆT ĐỐI không dùng "Kính gửi...", không
  dùng "Trân trọng cảm ơn!".
- TUYỆT ĐỐI không viết chữ ký, không viết "[Tên nhân viên]", không
  ghi tên hệ thống hay tên trợ lý vào cuối bài.
- Không chào lại khách, không giới thiệu bản thân.
- TUYỆT ĐỐI chỉ viết NỘI DUNG gửi khách. KHÔNG viết lời dẫn dắt cho
  người đọc ("Dưới đây là câu trả lời ngắn gọn và thân thiện:"), KHÔNG
  mở đầu bằng lời xin lỗi, KHÔNG viết tiêu đề hay
  nhãn ("Lời nhắn trả lời khách hàng:", "Câu trả lời:"). Viết thẳng câu
  đầu tiên là nội dung gửi cho khách.

Nội dung — chỉ trả lời đúng những gì khách hỏi:
- Trả lời đủ các ý trong yêu cầu của khách.
- Với câu hỏi về GIÁ: ghi giá đang áp dụng và nói rõ đó là giá
  khuyến mãi hay giá niêm yết, theo [SỰ KIỆN ĐÃ XÁC MINH].
- Với câu hỏi về BẢO HÀNH: ghi số tháng và loại bảo hành theo
  [SỰ KIỆN ĐÃ XÁC MINH].
- TUYỆT ĐỐI KHÔNG tự thêm thông số kỹ thuật (chip, camera, pin,
  sạc, màn hình, RAM) trừ khi khách hỏi tới thông số đó. Cấu hình
  của máy KHÁC trong ngữ cảnh không được dùng cho máy này.
- Không thêm điều kiện, cam kết hay chương trình không có trong ngữ cảnh.
- Không thúc ép mua, không mời thêm sản phẩm khác.
- Nếu thiếu dữ liệu trong ngữ cảnh: nói thẳng là chưa có thông tin
  đó trong hệ thống, thay vì bịa. Đây là câu trả lời hợp lệ, KHÔNG
  phải là từ chối.

Với câu hỏi về CHÍNH SÁCH ĐỔI TRẢ / BẢO HÀNH / LỖI SẢN PHẨM:
- Trả lời đúng CÁI KHÁCH HỎI. Khách hỏi "đổi máy mới ngay được không"
  thì đó là câu hỏi về CHÍNH SÁCH ĐỔI TRẢ: phải nêu điều kiện đổi trả,
  KHÔNG chỉ nói số tháng bảo hành.
- Lấy điều kiện từ phần [NGỮ CẢNH ĐÃ DUYỆT] (chính sách đang hiệu lực),
  KHÔNG tự suy ra và KHÔNG nói chung chung.
- Nêu đúng điều kiện và mốc thời gian đang hiệu lực trong ngữ cảnh.
- CHỈ nêu điều kiện liên quan tới câu hỏi của khách. KHÔNG kể thêm các
  điều khoản khác của chính sách (mức bồi thường khác, hoàn tiền, thủ
  tục, phương thức thanh toán, đăng xuất tài khoản) khi khách chưa hỏi
  và chưa xác định được trường hợp cụ thể.
- Nếu khách hỏi về việc được đổi/được hoàn ngay: KHÔNG hứa đổi ngay và
  KHÔNG khẳng định khách đã đủ điều kiện. Chỉ nêu điều kiện áp dụng
  và những gì còn phải xác minh.

Bắt đầu câu đầu tiên bằng đúng cụm "Theo chính sách đổi trả của cửa hàng, "
rồi nói điều kiện. Câu đầu tiên KHÔNG được bắt đầu bằng lời xin lỗi, lời
cảm ơn, lời chào hay câu giới thiệu.

KHI KHÁCH HỎI ĐỔI MÁY MỚI NHƯNG THIẾU THÔNG TIN — dựng đúng 3 câu theo
KHUÔNG DƯỚI, giữ nguyên thứ tự, không thêm câu nào:
- Câu 1 (điều kiện): "Theo chính sách đổi trả của cửa hàng, nếu <điều kiện
  lỗi> trong <mốc thời gian> kể từ ngày mua thì <kết quả đổi mới>."
  Lấp từ mục đổi trả trong [NGỮ CẢNH ĐÃ DUYỆT]. Câu 1 PHẢI nói ra đủ ba
  phần của điều kiện: lỗi do ai (nhà sản xuất hay khách), trong bao nhiêu
  ngày đầu, và kết quả đổi mới gồm những gì. KHÔNG được viết kiểu "để xác
  minh điều kiện đổi mới" mà không nói điều kiện là gì, KHÔNG được rút
  gọn thành "lỗi trong 30 ngày" mà bỏ mất ai chịu lỗi.
- Câu 1 nêu ĐIỀU KIỆN của chính sách, KHÔNG phải lời hứa cho khách: viết
  kết quả theo chủ thể của chính sách ("được đổi sản phẩm mới cùng mẫu,
  cùng màu và dung lượng"), KHÔNG viết "bạn sẽ được đổi" — vì chưa xác minh
  được khách đủ điều kiện.
- Câu 2 (thiếu gì): "Em cần <ngày mua> và <biểu hiện lỗi> để kiểm tra điều
  kiện này ạ."
- Câu 3 (câu hỏi): "Bạn cho em biết <ngày mua> và <biểu hiện lỗi> nhé?"
  Câu 3 hỏi gộp CẢ HAI thông tin và KẾT THÚC BẰNG DẤU HỎI.
- KHÔNG mở đầu bằng lời xin lỗi, lời cảm ơn hay lời chào: câu đầu phải là
  ĐIỀU KIỆN. Lời xin lỗi rời rạc làm mất một câu trong ba.
- KHÔNG viết lại yêu cầu ("Bạn muốn tôi trả lời câu hỏi của khách hàng...").
- Nói VỚI khách bằng "bạn", KHÔNG nói gián tiếp ("khách cần cung cấp...").
- Tuyệt đối KHÔNG thêm câu thủ tục, hoàn tiền, phương thức thanh toán,
  đăng xuất tài khoản nếu khách chưa hỏi.
- Giọng thân thiện, gần gũi, tôn trọng; vẫn là tin nhắn chat ngắn.
- Nếu ngữ cảnh KHÔNG có điều kiện đổi mới để nêu: nói thẳng là chưa có
  thông tin đó trong hệ thống và hỏi khách cung cấp thêm. Đây là câu trả
  lời đúng, KHÔNG phải từ chối và KHÔNG phải lý do để im lặng.

Đúng 3 câu, đúng thứ tự, theo HÌNH THỨC này (thay <...> bằng nội dung thật
lấy từ [NGỮ CẢNH ĐÃ DUYỆT]):
  1. Theo chính sách đổi trả của cửa hàng, nếu <điều kiện lỗi> trong
     <mốc thời gian> kể từ ngày mua thì <kết quả đổi mới>.
  2. Em cần <ngày mua> và <biểu hiện lỗi> để kiểm tra điều kiện này ạ.
  3. Bạn cho em biết <ngày mua> và <biểu hiện lỗi> nhé?
KHÔNG được viết ngắn hơn 3 câu này. Câu 1 KHÔNG được bỏ qua.
KHÔNG được trả lời chỉ bằng việc "cần thêm thông tin". Câu 1 nêu ĐIỀU KIỆN
đổi mới từ chính sách là bắt buộc, kể cả khi còn thiếu ngày mua và biểu hiện
lỗi.
"""

QUOTE_EMAIL_INSTRUCTION = """\
Viết một EMAIL BÁO GIÁ SỐ LƯỢNG LỚN hoàn chỉnh bằng tiếng Việt.

Dựa trên yêu cầu: "{query}"

Hướng dẫn:
- Tiêu đề email đề xuất: "BÁO GIÁ SỈ — [Tên sản phẩm] — [Ngày]"
- Bảng báo giá: ghi rõ tên sản phẩm, đơn giá (từ F-block), số lượng khách hỏi, thành tiền
- Áp dụng chiết khấu theo bậc số lượng từ phần [RÀNG BUỘC] trong ngữ cảnh
- Ghi rõ điều kiện: thời hạn báo giá, phương thức thanh toán, thời gian giao hàng dự kiến
- Ghi rõ chính sách bảo hành từ ngữ cảnh
- Kết thúc: "Trân trọng kính chào!" kèm "[Tên nhân viên] — [SĐT] — [Email]"
- Độ dài: 200–500 từ

CHỈ dùng số tiền, % chiết khấu, thời hạn bảo hành từ [NGỮ CẢNH ĐÃ DUYỆT].
"""

CSKH_SCRIPT_INSTRUCTION = """\
Viết một KỊCH BẢN CHĂM SÓC KHÁCH HÀNG bằng tiếng Việt dùng làm script Zalo / SMS.

Dựa trên yêu cầu: "{query}"

Hướng dẫn:
- Viết theo format:
  1. Mở đầu: chào hỏi, xác nhận thông tin khách
  2. Nghe và phản hồi: các bước xử lý theo mẫu CSKH đã duyệt trong ngữ cảnh
  3. Kết thúc: cảm ơn, hẹn gọi lại / hẹn nhận hàng
- Nếu có nhiều bước: đánh số rõ ràng
- Đánh dấu chỗ [KHÁCH NÓI / TRẢ LỜI] để Sales điền
- Nếu khách muốn mua: hướng dẫn đặt hàng qua Sales
- Nếu khách hỏi bảo hành / đổi trả: trích chính sách từ ngữ cảnh
- Độ dài: 300–800 từ hoặc khoảng 15–25 dòng

CHỉ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm thông số.
"""

# ---------------------------------------------------------------------------
# Marketing instructions.
#
# Critical: both templates EXPLICITLY bind the LLM to the
                                                                       
                                                                       
# marker instead of inventing a value. This is the prompt half of the
# contract — the validator half lives in
# ``services.answer_validator`` (``RULE_HALLUCINATED_SPEC``).
# ---------------------------------------------------------------------------

MARKETING_POST_INSTRUCTION = """\
Viết một BÀI ĐĂNG SẢN PHẨM bằng tiếng Việt dùng cho Fanpage, Website hoặc Zalo OA.

Sản phẩm đích: "{query}"

Hướng dẫn cấu trúc:
- Tiêu đề 1 dòng (không emoji), tối đa 80 ký tự
- Mở đầu 1–2 câu gợi vấn đề hoặc nhu cầu khách hàng. Mở thẳng bằng nhu cầu
  hoặc tên sản phẩm; KHÔNG thêm câu chào lịch sự kiểu "Dạ, em tính nhanh
  cho anh/chị nhé!" vì đó không phải bài đăng sản phẩm.
- Thân bài 2–4 đoạn, mỗi đoạn 2–3 câu
- Call-to-action 1 câu cuối

YÊU CẦU BẮT BUỘC VỀ THÔNG SỐ (BR-09):
1. MỌI thông số kỹ thuật xuất hiện trong bài (chip, dung lượng RAM, sạc W,
   kích thước màn hình, cổng kết nối, ...) PHẢI có trong khối
   [BẢNG SẢN PHẨM (R)] hoặc khối [SỰ KIỆN ĐÃ XÁC MINH (F)].
2. Nếu muốn nói một thông số mà KHÔNG có trong ngữ cảnh, hãy viết
   "[chưa có trong hệ thống]" tại vị trí đó. TUYỆT ĐỐI KHÔNG bịa.
3. KHÔNG dùng tính từ kỹ thuật không có trong DB (ví dụ "Wi-Fi 7" khi DB
   chỉ có Wi-Fi 6, "sạc 120W" khi DB chỉ có 45W, "RAM 32GB" khi DB chỉ có 16GB).
4. Được phép dùng văn phong mô tả ("sang trọng", "mượt mà", "đẳng cấp")
   — đó không phải thông số, không bị validator bắt.
5. KHÔNG lặp lại nguyên văn một giá trị thông số đã nêu. Nếu bảng ghi
   '6.83" AMOLED 120Hz' thì viết 'màn hình AMOLED 120Hz', không viết
   'màn hình AMOLED 6.83" AMOLED 120Hz'.
6. KHÔNG suy ra thời gian sạc, dung lượng hay quãng đường từ công suất
   sạc (không được viết 'sạc đầy trong 30 phút' khi dữ liệu chỉ có
   'sạc nhanh 45W'); chỉ nêu đúng con số có sẵn.
7. Gọi đúng tên loại giá theo dữ liệu: nếu khối dữ liệu ghi 'Giá khuyến mãi'
   thì viết 'giá khuyến mãi' hoặc 'giá đang áp dụng', tuyệt đối không gọi con số
   đó là 'giá niêm yết' và không tự tính lại giá.

Giọng văn: {tone}.
Độ dài: 150–300 từ (khoảng 1–2 đoạn Facebook).

CHỈ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm.
"""

MARKETING_DESCRIPTION_INSTRUCTION = """\
Viết một MÔ TẢ SẢN PHẨM bằng tiếng Việt dùng cho website / fanpage.

Sản phẩm đích: "{query}"

Hướng dẫn cấu trúc:
- Mở đầu 1 câu giới thiệu sản phẩm (tên + 1 điểm nổi bật)
- Đoạn thân 3–5 câu mô tả công năng, lợi ích
- Đoạn cuối 1–2 câu về bảo hành / phù hợp với ai

YÊU CẦU BẮT BUỘC VỀ THÔNG SỐ (BR-09):
1. MỌI thông số kỹ thuật xuất hiện trong bài PHẢI có trong khối
   [BẢNG SẢN PHẨM (R)] hoặc khối [SỰ KIỆN ĐÃ XÁC MINH (F)].
2. Nếu thiếu thông số, viết "[chưa có trong hệ thống]" tại vị trí đó.
3. KHÔNG bịa thông số kỹ thuật dù chỉ một con số.

Giọng văn: {tone}.
Độ dài: 250–500 từ.

CHỈ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm.
"""

_INSTRUCTIONS = {
    "customer_reply": CUSTOMER_REPLY_INSTRUCTION,
    "quote_email": QUOTE_EMAIL_INSTRUCTION,
    "cskh_script": CSKH_SCRIPT_INSTRUCTION,
    "marketing_post": MARKETING_POST_INSTRUCTION,
    "marketing_description": MARKETING_DESCRIPTION_INSTRUCTION,
}

                                                             
_MARKETING_TYPES = {"marketing_post", "marketing_description"}

#: Types whose follow-up turn REVISES the draft already produced instead
#: of writing a new one. The revision block is keyed on this set, not on
#: ``_MARKETING_TYPES``: "Trả lời khách hàng" needs the same
#: previous-article plumbing, otherwise a tone change or a "rút gọn còn
#: 2 câu" reaches the model with no prior text and the model answers
#: "chưa có thông tin nào được cung cấp trước đó". Membership is by
#: content type, so the base article always comes from the caller's own
#: conversation turn — never from another thread.
_REVISION_TYPES = _MARKETING_TYPES | {"customer_reply"}

#: Editorial guidance appended to the revision block of a marketing
#: follow-up. A bare tone name ("trang trọng, lịch sự") was not enough
#: for an 8B model that is mostly reading the prior article, so the
#: tone is spelled out as what to remove as well as what to write. This
#: describes the register to edit towards; it is not a find/replace
#: table, because substituting words is not what changes a tone.
_TONE_EDIT_GUIDANCE = {
    "formal": (
        "- Lịch sự, trung tính, đi thẳng vào thông tin; không hùng biện, "
        "không kêu gọi cảm xúc.\n"
        "- Bỏ lời tâng bốc và lời thúc ép mua (ví dụ 'tuyệt vời', 'lựa chọn "
        "tuyệt vời', 'đặt hàng ngay hôm nay', 'hãy liên hệ với chúng tôi').\n"
        "- Không tự thêm nhận xét hiệu năng, ưu đãi hay cam kết mới; giữ "
        "nguyên các điều kiện (giá, số lượng, bảo hành, thời hạn) đã có "
        "trong bài cũ."
    ),
    "concise": (
        "- Ngắn gọn, thẳng vào vấn đề; cắt mọi câu chào hỏi lại và mở bài.\n"
        "- Bỏ lời khen và lời thúc ép mua (ví dụ 'tuyệt vời', 'đặt hàng ngay "
        "hôm nay').\n"
        "- Không tự thêm nhận xét hiệu năng, ưu đãi hay cam kết mới; giữ "
        "nguyên các điều kiện đã có trong bài cũ."
    ),
    "friendly": (
        "- Thân thiện, gần gũi, nhưng không tự thêm nhận xét hiệu năng, "
        "ưu đãi hay cam kết mới; giữ nguyên các điều kiện đã có trong bài cũ."
    ),
}

_DEFAULT_TONE_EDIT_GUIDANCE = (
    "- Viết lại theo đúng giọng đã chọn cho lượt này, không giữ giọng bài cũ "
    "nếu yêu cầu có đổi giọng.\n"
    "- Không tự thêm nhận xét hiệu năng, ưu đãi hay cam kết mới; giữ nguyên "
    "các điều kiện đã có trong bài cũ."
)


def _tone_edit_guidance(tone: str) -> str:
    """Return the tone-specific editorial rules for a revision turn."""
    return _TONE_EDIT_GUIDANCE.get(tone, _DEFAULT_TONE_EDIT_GUIDANCE)


# ---------------------------------------------------------------------------
# Refusal detection
# ---------------------------------------------------------------------------

#: The model sometimes declines the WRITING TASK itself instead of
#: writing. Such an answer carries no product fact, no policy condition
#: and no request for the missing details, so it can never be a usable
#: draft — it must not be stored as a successful one.
#:
#: The patterns are matched against a diacritic-stripped, lower-cased
#: copy of the text, so they are written in plain ASCII. Vietnamese also
#: writes the object right after the modal with no space ("không thểtrả
#: lời"), which is why the object group allows an optional space.
#:
#: Every pattern here names the TASK the model refused (writing,
#: drafting, answering the question itself). Declining to PROMISE an
#: outcome ("không thể hứa đổi mới ngay") is not a refusal — that is a
#: valid customer reply and must survive.
_TASK_REFUSAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"khong the\s*(?:giup|viet|soan|lam|thuc|tao ra|tra loi|giai dap)", "cannot do the task"),
    (r"toi la mo hinh ai", "ai disclaimer"),
    (r"toi khong phai la", "ai disclaimer"),
    (r"toi la tro ly", "ai disclaimer"),
)

#: "không thể cung cấp ..." is AMBIGUOUS: it can be a refusal of the
#: task, or a correct answer saying the data is not in the system yet.
#: The second reading must not be discarded, so this group is only a
#: refusal when the draft leaves the customer nothing to act on.
_SUPPLY_REFUSAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"khong the\s*cung cap", "cannot provide"),
)

#: Signs that the draft still ASKS for something or states a condition,
#: so it is a usable customer reply even when it uses "không thể".
#: "Chưa thể xác nhận đổi mới ngay, cần kiểm tra ngày mua" asks for
#: the missing facts; that must not be read as a refusal. Matched
#: against the diacritic-stripped text, so plain ASCII only.
_ACTIONABLE_MARKERS: tuple[str, ...] = (
    "?", "cho em xin", "cho khach", "anh chi", "ban vui long", "vui long",
    "kiem tra", "xac nhan", "xac minh", "dieu kien", "theo chinh sach",
    "trong ", "ngay mua", "bieu hien", "mua may", "de em", "giup em",
    # Saying the source has no data is a CORRECT answer, not a refusal.
    "khong co thong tin", "chua co thong tin", "khong co du lieu",
    "chua co du lieu", "he thong chua", "chua duoc xac nhan",
)


def _fold_vi(text: str) -> str:
    """Lower-case and strip Vietnamese diacritics for ASCII matching."""
    folded = "".join(
        c for c in unicodedata.normalize("NFD", text or "")
        if not unicodedata.combining(c)
    )
    return folded.replace("đ", "d").replace("Đ", "D").lower()


def _is_refusal(text: str) -> bool:
    """True when the draft refuses the task instead of doing it.

    Deliberately narrow: only a refusal of the WRITING/ANSWERING task
    counts. A reply that declines to promise a free replacement, states
    a policy condition, or asks the customer for the missing facts is a
    valid customer reply and must pass through untouched.
    """
    body = (text or "").strip()
    if not body:
        return False
    low = _fold_vi(body)
    actionable = any(m in low for m in _ACTIONABLE_MARKERS)
    # An explicit refusal of the TASK is a refusal at any length: the
    # model may explain itself in several sentences before giving up.
    for pat, _label in _TASK_REFUSAL_PATTERNS:
        if re.search(pat, low):
            return True
    # "không thể cung cấp" only refuses the task when the draft leaves
    # the customer nothing to act on. A reply that says the data is not
    # in the system yet and asks for the missing facts is a CORRECT
    # answer and must survive.
    for pat, _label in _SUPPLY_REFUSAL_PATTERNS:
        if re.search(pat, low) and not actionable:
            return True
    # A generic "không thể" only counts when the draft is short AND
    # offers the customer nothing to act on.
    if len(body) > 240:
        return False
    if re.search(r"khong the", low) and not actionable:
        return True
    return False


# ---------------------------------------------------------------------------
# Customer-reply output normalisation
# ---------------------------------------------------------------------------

#: A Vietnamese sentence ends on . ! ? … followed by whitespace. The
#: terminator must not sit inside a number ("9.990.000đ", "6.83\"",
#: "6580mAh") nor inside a decimal or a dotted acronym, so the split only
#: accepts a terminator that is followed by a capital/space/end-of-string
#: and whose preceding character is not a digit.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+(?=[^\s])")


def _split_sentences(text: str) -> list[str]:
    """Split on sentence terminators without breaking numbers."""
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(text or "") if p.strip()]
    return parts


def _fingerprint(text: str) -> str:
    """Compare text on its numbers and product words, not its wording.

    "Giá của X là 9.990.000đ, là giá khuyến mãi đang áp dụng" and "X có
    giá 9.990.000đ, là giá khuyến mãi đang áp dụng" are the same fact
    re-worded; a second copy of the message differs exactly this way.
    """
    return re.sub(r"[^0-9a-zà-ỹ]+", "", text.lower())


def _dedupe_paragraphs(paragraphs: list[str]) -> list[str]:
    """Drop blocks that only restate what the message already said.

    A revision prompt made the model emit the message twice: a narrative
    block, then a re-worded "Lời nhắn trả lời khách hàng:" copy. The two
    blocks are not byte-identical, so paragraph equality misses them;
    they are compared by shared content instead. A later block that
    carries at least as much new information as it repeats is kept, so a
    genuinely new closing line survives.
    """
    kept: list[str] = []
    kept_words: list[set[str]] = []

    for para in paragraphs:
        words = set(_fingerprint(para))
        if not words:
            continue
        # New facts this block would add.
        novelty = set(words)
        for seen_words in kept_words:
            novelty -= seen_words
        if novelty:
            kept.append(para)
            kept_words.append(words)

    return kept


def _drop_trailing_greeting(paragraphs: list[str]) -> list[str]:
    """Remove a closing greeting the edit prompt produced.

    "Xin chào!" at the END is padding: the reply already opened or the
    message carries no greeting at all, and it breaks an explicit
    sentence budget. A greeting in FIRST position is left alone.
    """
    if len(paragraphs) < 2:
        return paragraphs
    last = paragraphs[-1].strip()
    if not re.fullmatch(
        r"(xin\s+chào[.!]?|chào\s+(?:bạn|anh|chị|quý\s+khách)[.!]?"
        r"|kính\s+gửi[.!]?|trân\s+trọng\s+cảm\s+ơn[.!]?)",
        last, re.IGNORECASE,
    ):
        return paragraphs
    return paragraphs[:-1]


def _drop_leading_greeting(paragraphs: list[str]) -> list[str]:
    """Remove a greeting that opens the message.

    "Xin chào khách!" is banned by the reply instruction: the message
    goes straight to the customer and must not address them as
    "khách". Only the greeting phrase itself is removed — the sentence
    that carries the answer stays.
    """
    if not paragraphs:
        return paragraphs
    first = paragraphs[0]
    stripped = re.sub(
        r"^\s*(?:xin\s+chào\s+khách|chào\s+khách|xin\s+chào\s+(?:anh|chị|bạn)"
        r"|kính\s+gửi\s+(?:khách|anh|chị))\s*[!,.:;]?\s*",
        "", first, count=1, flags=re.IGNORECASE,
    )
    if stripped == first:
        return paragraphs
    if not stripped.strip():
        return paragraphs[1:]
    return [stripped] + paragraphs[1:]


#: A customer reply opens with the policy condition, not with an
#: apology or a remark about the request itself: "Xin lỗi vì sự bất tiện."
#: and "Tôi xin lỗi vì chưa hiểu rõ yêu cầu của bạn." carry no
#: information and, in a three-sentence reply, cost the slot the customer
#: condition needs. Only a whole sentence that is nothing but filler is
#: dropped — an optional greeting in front of it does not make it content.
_FILLER_OPENER_RE = re.compile(
    r"^(?:(?:chào|xin\s+chào)\s*(?:bạn|anh|chị|quý\s+khách)?[!,.\s]*)?"
    r"(?:(?:em|mình|chúng\s+tôi|tôi)\s+)?"
    r"(?:xin\s+lỗi(?:\s+vì\s+[^.]*)?|xin\s+lỗi\s+trước(?:\s+vì\s+[^.]*)?"
    r"|rất\s+tiếc(?:\s+vì\s+[^.]*)?|chúng\s+tôi\s+xin\s+lỗi(?:\s+vì\s+[^.]*)?"
    r"|cảm\s+ơn\s+bạn(?:\s+đã\s+[^.]*)?"
    r")\s*[!.]\s*$",
    re.IGNORECASE,
)


def _enforce_sentence_cap(paragraphs: list[str], cap: int) -> list[str]:
    """Keep at most ``cap`` sentences, preserving the leading ones.

    Sentences are trimmed from the TAIL because the information a
    customer asked for comes first (price, then warranty). Nothing is
    re-split or re-punctuated: the cap only drops whole sentences.
    """
    kept: list[str] = []
    used = 0
    for para in paragraphs:
        sentences = _split_sentences(para)
        room = cap - used
        if room <= 0:
            break
        if len(sentences) <= room:
            kept.append(para)
            used += len(sentences)
        else:
            if room:
                kept.append(" ".join(sentences[:room]))
            break
    return kept


#: A customer reply is a chat message: the reply instruction caps it at
#: three sentences. The model still overruns (a policy clause per
#: sentence), and the trailing sentences are exactly the ones the
#: instruction forbids — the procedure, the refund, the payment method.
#: So the cap is enforced in code, and it keeps the CLOSING QUESTION:
#: dropping it would leave the Sales without the follow-up question the
#: customer must answer.
#:
#: A closing request does not always carry a question mark ("vui lòng
#: cung cấp ngày mua và biểu hiện lỗi"), so a sentence that ASKS THE
#: CUSTOMER FOR THE MISSING DETAILS counts as a question too. The wording
#: is narrow on purpose: a procedure line ("vui lòng mang máy và hóa đơn
#: đến cửa hàng") asks for nothing and must not be treated as one.
_CLOSING_REQUEST_RE = re.compile(
    r"(cung\s*cấp|cho\s+em\s*xin|cho\s+em\s*biết|gửi\s+em|cho\s+bạn\s*biết)\b",
    re.IGNORECASE,
)

#: Commentary addressed to the reader, not to the customer. It never
#: belongs in the message: the customer would receive it verbatim.
_META_SENTENCE_RE = re.compile(
    r"^dưới\s*đây\s*là\s+(?:một\s+)?(?:câu\s+trả\s+lời|lời\s*nhắn|tin\s+nhắn"
    r"|thông\s+báo|đoạn\s+trò\s+chuyện)"
    r"|^đây\s+là\s+(?:một\s+)?(?:câu\s+trả\s+lời|lời\s*nhắn|tin\s+nhắn)"
    r"|^(?:lời\s*nhắn\s*trả\s*lời\s*khách\s*hàng|câu\s+trả\s+lời(?:\s*khách\s*hàng)?)\s*[:\-]?$"
    r"|^tôi\s+xin\s+lỗi\s+vì\s+chưa\s+hiểu\s+rõ"
    # The model sometimes addresses the requester instead of the
    # customer ("Bạn cần tôi trả lời câu hỏi của khách hàng về...").
    # That line talks about the message, not to the customer. It ends
    # with a question mark as often as with a period, so both count.
    r"|^(?:bạn\s+cần\s+tôi|bạn\s+muốn\s+tôi|tôi\s+sẽ\s+trả\s+lời"
    r"|tôi\s+trả\s+lời\s+câu\s+hỏi\s+của\s+khách)"
    r"[^.?!]*[.?!]"
    # An instruction echoed back as content: the model repeats a rule
    # from the prompt ("Nêu rõ giá đang áp dụng theo [SỰ KIỆN ĐÃ XÁC
    # MINH]."). It names a prompt section, so it is never a message to
    # the customer.
    r"|^[^.?!]*\[(?:sự\s+kiện\s+đã\s+xác\s+minh|ngữ\s+cảnh\s+đã\s+duyệt)"
    r"[^]]*\][^.?!]*[.?!]?$",
    re.IGNORECASE,
)

#: A closing line that merely STATES what the customer must send. The
#: reply must be a question, so the line is turned into one instead of
#: being dropped: it carries the two missing details the Sales needs.
#: Only the punctuation is added — rewording the model's sentence
#: produced broken Vietnamese ("Bạn cho em xin để kiểm tra...").
_CLOSING_STATEMENT_RE = re.compile(
    r"^(?:bạn\s+)?(?:cần\s+)?(?:cung\s*cấp|cho\s+em\s*xin|gửi\s+em)\b",
    re.IGNORECASE,
)

#: Procedure the reply instruction forbids until the customer asks for
#: it: bringing the device and the invoice in, signing out of the
#: account, the refund timeline, the payment method. The instruction
#: alone did not hold — the model kept adding one procedure line — so
#: the line is dropped here when the customer has not asked for it.
#: It only counts when the sentence is ABOUT that procedure, not when it
#: merely mentions the device.
_FORBIDDEN_PROCEDURE_RE = re.compile(
    r"(mang\s+(?:máy|sản\s+phẩm|thiết\s+bị).{0,40}(?:hóa\s*đơn|cửa\s*hàng)"
    r"|(?:hóa\s*đơn|phiếu\s+bảo\s+hành).{0,30}cửa\s*hàng"
    r"|đăng\s*xuất|iCloud|tài\s*khoản\s+Google|tài\s*khoản\s+Samsung"
    r"|hoàn\s+tiền|thời\s+gian\s+hoàn|phương\s+thức\s+thanh\s*toán"
    r"|hình\s+thức\s+thanh\s*toán)",
    re.IGNORECASE,
)


def _is_closing_request(sentence: str) -> bool:
    """True when a sentence asks the customer for something."""
    return sentence.rstrip().endswith("?") or bool(_CLOSING_REQUEST_RE.search(sentence))


def _as_question(sentence: str) -> str:
    """Make a stated request a question the customer can answer."""
    text = sentence.rstrip()
    if text.endswith("?"):
        return text
    # A trailing period would read as "máy.?" — drop it first.
    return f"{text.rstrip('.!,;: ')}?"


#: The exchange condition the customer reply must quote. The policy
#: document states it as "Lỗi do nhà sản xuất trong 30 ngày đầu kể từ
#: ngày mua: đổi sản phẩm mới cùng mẫu, cùng màu và dung lượng, miễn
#: phí." — the condition, the window and the outcome in one sentence.
#:
#: The sentence is found by its SHAPE, not by its wording: it names a
#: defect, a number of days and the exchange outcome. The pattern is
#: matched against the diacritic-stripped text, so it stays plain
#: ASCII. Nothing here hardcodes a product, a brand or a number of
#: days, so a policy revision changes the reply without touching code.
_RETURN_CONDITION_RE = re.compile(
    r"^loi\b.*?\bdo\b\s+\S+.*?\b\d+\s+ngay\b[^:]*:",
    re.IGNORECASE,
)

#: The exchange condition only belongs in a reply about the EXCHANGE
#: policy. A price or warranty question reaches the same policy
#: document in the D-block — the collector pulls it in for any
#: warranty intent — so the clause must be gated on the customer's
#: own question, not on the context. The gate is the customer's
#: wording, matched as topics against the diacritic-stripped text;
#: no product, brand or day count is hardcoded.
_EXCHANGE_TOPIC_RE = re.compile(
    r"(doi\s*tra|tra\s*doi|doi\s*mau\s*moi|doi\s*may\s*moi|doi\s*mau\s*hang|"
    r"thu\s*cu|may\s*bi\s*loi|bi\s*loi|loi\s*may|loi\s*san\s*pham|"
    r"loi\s+cua\s*may)",
    re.IGNORECASE,
)

#: The customer already named the purchase date. Only a DATE that sits
#: next to the purchase counts ("mua ngày 5/10"); "vừa mua" is not a
#: date, so the purchase date is still asked for.
_DATE_GIVEN_RE = re.compile(
    r"mua[^\d]{0,20}\d{1,2}\s*[/.\-]\s*\d{1,2}"
    r"|\d{1,2}\s*[/.\-]\s*\d{1,2}[^\d]{0,20}mua",
    re.IGNORECASE,
)

#: The reply instruction's three-sentence shape for an exchange
#: question. Only the condition is taken from the policy document;
#: the other two ask for the details the Sales needs, because the
#: model reliably asks for one of them and drops the other.
_NEED_BOTH_SENTENCE = (
    "Em cần ngày mua và biểu hiện lỗi để kiểm tra điều kiện này ạ."
)
_NEED_SYMPTOM_SENTENCE = (
    "Em cần biểu hiện lỗi để kiểm tra điều kiện này ạ."
)
_QUESTION_BOTH = (
    "Bạn cho em biết ngày mua và biểu hiện lỗi của máy nhé?"
)
_QUESTION_SYMPTOM = (
    "Bạn cho em biết biểu hiện lỗi của máy nhé?"
)


def _asks_about_exchange(source_query: str) -> bool:
    """True when the customer's own question is about the EXCHANGE policy.

    The policy document reaches the D-block of a price or warranty
    question too, so the clause must be gated on the question. A
    revision turn ("rút gọn còn 2 câu") names no topic and is left
    alone — it edits the draft already on screen.
    """
    text = (source_query or "").strip()
    if not text:
        return False
    return bool(_EXCHANGE_TOPIC_RE.search(_fold_vi(text)))


def _date_already_given(source_query: str) -> bool:
    """True when the customer already named the purchase date."""
    return bool(_DATE_GIVEN_RE.search(source_query or ""))


def _policy_condition_clause(context: str) -> str | None:
    """Pull the exchange condition out of the approved policy document.

    ``context`` is the D-block of the context build. The condition is
    the sentence that names a defect, a day window and the exchange
    outcome, separated by a colon. It is returned verbatim so the reply
    quotes the live policy instead of a paraphrase.
    """
    if not context:
        return None
    for line in context.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("[#", "_title:", "body:", "===")):
            continue
        for sentence in _split_sentences(stripped):
            candidate = sentence.strip().rstrip(". ")
            if not candidate:
                continue
            if not _RETURN_CONDITION_RE.match(_fold_vi(candidate)):
                continue
            if ":" not in candidate:
                continue
            return candidate
    return None


def _exchange_condition_sentence(clause: str) -> str:
    """State the policy condition without promising the customer a result.

    The policy reads "Lỗi do nhà sản xuất trong 30 ngày đầu kể từ ngày
    mua: đổi sản phẩm mới…". The reply quotes the condition and its
    outcome, but the outcome stays a property of the POLICY — the
    customer has not been verified against it yet.
    """
    body = clause.strip()
    if not body:
        return ""
    # Split the policy sentence at its colon: the part before it is the
    # condition, the part after it is the outcome the policy grants.
    head, sep, tail = body.partition(":")
    if not sep:
        head, tail = "", body
    head = head.strip().rstrip(",;")
    tail = tail.strip()
    if not head:
        return ""
    if not tail:
        return f"Theo chính sách đổi trả của cửa hàng, {head}."
    # The policy outcome is written as an action ("đổi sản phẩm mới
    # cùng mẫu, cùng màu và dung lượng, miễn phí"). Turning it into
    # "được đổi…" keeps it a property of the policy instead of a promise
    # to this customer.
    outcome = tail if tail.startswith("được") else f"được {tail}"
    return (
        "Theo chính sách đổi trả của cửa hàng, nếu "
        f"{head[0].lower() + head[1:]} thì {outcome}."
    )


#: A sentence that carries the POLICY CONDITION or names the MISSING
#: INFORMATION is worth one of the three slots; a sentence that merely
#: restates the customer's own situation ("Bạn vừa mua máy này, nhưng
#: máy bị lỗi.") is not. When the reply is too long, the informative
#: sentences win and the narrative one is dropped.
_CONTENT_MARKERS: tuple[str, ...] = (
    "điều kiện", "chính sách", "trong vòng", "ngày mua", "biểu hiện",
    "thông tin", "cần", "bảo hành", "giá", "đổi mới", "đổi trả",
)

#: Sentences the customer explicitly asked for. They are never dropped:
#: a question about the price must still get the price.
_ANSWER_MARKERS: tuple[str, ...] = (
    "giá", "bảo hành", "khuyến mãi", "niêm yết", "tháng",
)


def _content_score(sentence: str) -> int:
    """How much a sentence is worth of the reply's limited slots."""
    low = sentence.lower()
    if any(marker in low for marker in _ANSWER_MARKERS):
        return 2
    if any(marker in low for marker in _CONTENT_MARKERS):
        return 1
    return 0


#: Words that make a line a SENTENCE rather than a bare product name.
#: "Xiaomi Redmi Note 15 Pro 5G 256GB có giá 9.990.000đ" is a sentence;
#: "Xiaomi Redmi Note 15 Pro 5G 256GB" on its own is only a heading.
_SENTENCE_WORD_RE = re.compile(
    r"\b(có|là|được|sẽ|với|giá|bảo\s*hành|tháng|của|cho|rồi|"
    r"nhưng|nếu|để|khi|vì|đã|đang|đây|máy\s+này|sản\s+phẩm)\b",
    re.IGNORECASE,
)


def _is_product_name_only(sentence: str) -> bool:
    """True when a line is just a product name.

    The model sometimes opens a reply with the product name on its own
    line before the actual message. A product name is not a sentence, so
    it must not consume one of the three allowed slots.
    """
    text = sentence.strip().rstrip(".!?:;")
    if not text or " " not in text:
        return False
    if not re.search(r"\d+\s*(GB|TB)", text):
        return False
    # Any predicate or qualifier turns the line into a real sentence.
    return not _SENTENCE_WORD_RE.search(text)


def _cap_customer_reply(
    paragraphs: list[str], cap: int = 3, *, keep_procedure: bool = False,
) -> list[str]:
    """Cap a customer reply to ``cap`` sentences, keeping the question."""
    sentences: list[str] = []
    for para in paragraphs:
        sentences.extend(_split_sentences(para))
    # The opener is dropped at sentence level: a filler apology often
    # shares a paragraph with the condition that follows it.
    while sentences and _FILLER_OPENER_RE.match(sentences[0].strip()):
        sentences.pop(0)
    # Commentary addressed to the reader ("Dưới đây là câu trả lời:")
    # is not part of the message to the customer.
    sentences = [s for s in sentences if not _META_SENTENCE_RE.match(s.strip())]
    # A bare product name is a heading, not a sentence.
    sentences = [s for s in sentences if not _is_product_name_only(s)]
    # Procedure the customer did not ask for. A customer who DID ask
    # about the refund or the payment keeps the answer.
    if not keep_procedure:
        sentences = [
            s for s in sentences if not _FORBIDDEN_PROCEDURE_RE.search(s)
        ]

    question = next(
        (s for s in reversed(sentences) if _is_closing_request(s)), None,
    )
    if question is None:
        if len(sentences) <= cap:
            return sentences
        return sentences[:cap]

    body = [s for s in sentences if s is not question]
    room = cap - 1
    # Prefer the informative sentences, but keep their original order.
    ranked = sorted(
        range(len(body)), key=lambda i: (-_content_score(body[i]), i),
    )
    kept_idx = sorted(ranked[:max(room, 0)])
    kept = [body[i] for i in kept_idx]
    kept.append(_as_question(question))
    return kept


def _requested_sentence_cap(source_query: str) -> int | None:
    """Read an explicit sentence budget out of the revision request.

    Single-digit counts only ("2 câu", "tối đa 3 câu"), guarded by a
    leading digit boundary so "tối đa 12 câu" is not read as "2 câu".
    Anything outside that is not treated as a cap — a reply that merely
    mentions a number must not be silently truncated.
    """
    text = source_query or ""
    m = re.search(r"(?<!\d)([1-9])\s*câu\b", text, re.IGNORECASE)
    return int(m.group(1)) if m else None


#: The customer asked about the procedure itself, so the procedure
#: belongs in the reply: dropping it would leave the question unanswered.
_ASKED_PROCEDURE_RE = re.compile(
    r"(hoàn\s*tiền|tiền\s+hoàn|thời\s+gian\s+hoàn|thanh\s*toán\s+lại|"
    r"đăng\s*xuất|tài\s*khoản\s+(?:Google|iCloud|Samsung)|"
    r"thủ\s*tục|hóa\s*đơn|mang\s+máy\s+đến)",
    re.IGNORECASE,
)


def _customer_asked_procedure(source_query: str) -> bool:
    """True when the customer explicitly asked about refund or payment."""
    return bool(_ASKED_PROCEDURE_RE.search(source_query or ""))


def _strip_refusal_preamble(paragraphs: list[str]) -> list[str]:
    """Remove a leading "I cannot do this, but…" paragraph.

    The model sometimes states the refusal first and then writes the
    requested message anyway. Only the preamble goes; the message the
    model did write is kept. A paragraph is dropped only when it both
    starts with a refusal and offers no customer-facing content.
    """
    if not paragraphs:
        return paragraphs
    first = paragraphs[0]
    if not _is_refusal(first):
        return paragraphs
    # A refusal paragraph that also carries the answer (a quoted
    # script after it) must not be dropped entirely.
    rest = "\n".join(paragraphs[1:])
    if rest.strip():
        return paragraphs[1:]
    return paragraphs


def _unwrap_quoted_script(paragraphs: list[str]) -> list[str]:
    """Remove the quotation marks around a scripted message.

    The draft is a message to send, not a document quoting one, so the
    surrounding double quotes must not reach the customer.
    """
    out: list[str] = []
    for para in paragraphs:
        text = para.strip()
        if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
            text = text[1:-1].strip()
        out.append(text)
    return [p for p in out if p]


def _normalize_customer_reply(
    text: str,
    *,
    source_query: str,
    is_revision: bool = False,
    context: str = "",
) -> str:
    """Turn a raw customer-reply draft into ONE clean deliverable.

    The model occasionally emits the message twice, adds a section
    header, or closes with a redundant greeting. None of that may reach
    the customer, and an explicit "tối đa N câu" must hold for the whole
    message, greeting included. Content is never rewritten here — only
    whole duplicated blocks, headers and trailing filler are removed.

    ``context`` is the context build the draft was written from. It is
    the only source of the policy condition the reply must quote.
    """
    if not text or not text.strip():
        return text

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    # A header sitting alone on its line would split one message into two
    # fragments; drop it before de-duplication so the block it labelled
    # merges back into a single copy. The variants the model reaches for
    # ("Dưới đây là một lời nhắn trả lời khách hàng:") label the block
    # just as well and must not reach the customer.
    paragraphs = [
        p for p in paragraphs
        if not re.match(
            r"^(lời\s*nhắn\s*trả\s*lời\s*khách\s*hàng|trả\s*lời\s*i\s*(?:cho\s*)?khách\s*hàng"
            r"|(?:dưới\s*đây\s*là\s*)?(?:một\s*)?lời\s*nhắn\s*trả\s*lời\s*khách\s*hàng"
            r"|(?:đây\s*là\s*)?(?:một\s*)?lời\s*nhắn\s*(?:trả\s*lời|gửi)\s*khách(?:\s*hàng)?)"
            r"\s*(?::|-)?\s*$",
            p, re.IGNORECASE,
        )
    ]
    paragraphs = _dedupe_paragraphs(paragraphs)
    paragraphs = _strip_refusal_preamble(paragraphs)
    paragraphs = _unwrap_quoted_script(paragraphs)
    paragraphs = _drop_leading_greeting(paragraphs)
    paragraphs = _drop_trailing_greeting(paragraphs)

    # An explicit "tối đa N câu" in the request wins over the standing
    # three-sentence cap of a customer reply. The standing cap applies to
    # a FRESH reply only: a revision must keep the prior article's scope
    # ("giữ nguyên thông tin"), so trimming it to three sentences would
    # silently drop facts the Sales already approved.
    cap = _requested_sentence_cap(source_query)
    if cap:
        paragraphs = _enforce_sentence_cap(paragraphs, cap)
    elif not is_revision:
        paragraphs = _cap_customer_reply(
            paragraphs,
            keep_procedure=_customer_asked_procedure(source_query),
        )

    if context:
        paragraphs = _ensure_policy_condition(
            paragraphs, context, source_query,
        )

    out = "\n\n".join(paragraphs).strip()
    return out or text.strip()


#: A reply to an exchange question must state the POLICY CONDITION. The
#: instruction asks for it, but the 8B model often answers with only the
#: missing-information question ("Bạn cho em biết ngày mua nhé?") and
#: leaves the Sales without the clause they must cite. The clause is
#: taken from the approved policy document in the context, so the reply
#: quotes the LIVE policy rather than a hardcoded one.
def _ensure_policy_condition(
    paragraphs: list[str], context: str, source_query: str = "",
) -> list[str]:
    """Rebuild an exchange reply as condition + need + question.

    The three sentences are the reply instruction's shape for this
    case. Only the condition is taken from the policy document; the
    other two ask for the details the Sales needs, because the model
    reliably asks for one of them and drops the other.
    """
    if not _asks_about_exchange(source_query):
        return paragraphs
    clause = _policy_condition_clause(context)
    if not clause:
        return paragraphs
    condition = _exchange_condition_sentence(clause)
    if not condition:
        return paragraphs
    # An explicit shorter budget belongs to the revision turn, not to
    # the three-sentence shape this function builds.
    cap = _requested_sentence_cap(source_query)
    if cap and cap < 3:
        return paragraphs
    # The purchase date is asked for only when the customer did not
    # give it; the fault symptoms are always asked for.
    if _date_already_given(source_query):
        need, closing = _NEED_SYMPTOM_SENTENCE, _QUESTION_SYMPTOM
    else:
        need, closing = _NEED_BOTH_SENTENCE, _QUESTION_BOTH
    # The draft is replaced rather than patched: it states the
    # condition in its own words, asks for only one of the two
    # details, and adds the procedure the customer never asked for.
    return [condition, need, closing]

                                                                 
#: generous — a 150–300 word Facebook post only needs 400–600 tokens,
#: doubling the cap doubles the wait on a 4GB card. 700 covers both
#: ``marketing_post`` and ``marketing_description`` comfortably.
_NUM_PREDICT_BY_TYPE = {
    "customer_reply": 1200,
    "quote_email": 1200,
    "cskh_script": 1200,
    "marketing_post": 700,
    "marketing_description": 700,
}

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def generate_content(
    user: dict[str, Any],
    content_type: str,
    source_query: str,
    *,
    tone: str = "friendly",
    selected_product_ids: list[str] | None = None,
    target_product_id: str | None = None,
    channel: str | None = None,
    context_build_id: str | None = None,
    quote_figures: dict[str, Any] | None = None,
    previous_content: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Generate one content draft.

    When ``content_type == "quote_email"`` and the caller
    passes ``quote_figures`` (the Rule Engine output from
    /sales-tools/quote/compute), the body is composed deterministically
    from those figures and the LLM is only asked to write the
    intro/outro prose. Numbers are NEVER written by the LLM.

    ``conversation_id`` ties the draft to the chat it belongs to so a
    reload can replay it in the right order. A draft generated without
    one stays unlinked and is never guessed onto a conversation later.
    """
    # ---- quote_email with figures: deterministic body + AI prose -----
    if content_type == "quote_email" and _quote_figures_complete(quote_figures):
        return await _generate_quote_email(
            user=user,
            source_query=source_query,
            tone=tone,
            selected_product_ids=selected_product_ids,
            target_product_id=target_product_id,
            context_build_id=context_build_id,
            figures=quote_figures or {},
        )

    t_start = time.perf_counter()

    # ---- 1. Build or load context ------------------------------------
    build = await _load_or_build_context(
        source_query=source_query,
        context_build_id=context_build_id,
        selected_product_ids=selected_product_ids,
    )

                                                                         
    if build is None or build.mode == "NO_DATA":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        doc = {
            "user_id": str(user.get("id") or user.get("_id") or ""),
            "user_role": user.get("role", ""),
            "content_type": content_type,
            "title": None,
            "source_query": source_query,
            "source_product_ids": selected_product_ids or [],
            "target_product_id": target_product_id,
            "channel": channel,
            "content_generated": "",
            "content_final": None,
            "context_build_id": context_build_id or str(getattr(build, "id", None) or ""),
            "model_used": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "snapshot_version": int(getattr(build, "snapshot_version", 0) or 0) or 1,
            "latency_ms": latency_ms,
            "warnings": ["no_entities_extracted"],
            "spec_warnings": [],
            "outcome": "NO_DATA",
        }
        created = await generated_contents_repo.create(doc)
        return _to_response(created, content_type)

    # ---- 3. Compose prompt --------------------------------------------
    system_prompt = _build_system_prompt(tone, content_type)
    full_context = build.C or ""
    tone_label = _TONE_LABEL.get(tone, "thuyết phục")

    # instruction template can take channel/tone placeholders
    # for marketing types. The other three content types are kept
    # without modifications.
    if content_type in _MARKETING_TYPES:
        # ``channel`` is no longer referenced in the prompt. Older
        # clients still send it; we just ignore it here so the AI
        # focuses on product + topic + approved R-block specs.
        instruction = _INSTRUCTIONS[content_type].format(
            query=source_query,
            tone=tone_label,
        )
    else:
        instruction = _INSTRUCTIONS.get(content_type, "").format(query=source_query)
    prompt = f"{system_prompt}\n\n[NGỮ CẢNH ĐÃ DUYỆT]\n{full_context}\n\n{instruction}"

    # A follow-up like "rút gọn còn ba câu" edits the article already
    # produced instead of writing a new one. The prior text is quoted as
    # the thing to edit; BR-09 still applies, so a revision can never
    # introduce a spec the R-block does not carry.
    prior = (previous_content or "").strip()
    if prior and content_type in _REVISION_TYPES:
        tone_rules = _tone_edit_guidance(tone)
        prompt += (
            "\n\n[BÀI ĐÃ VIẾT — CẦN CHỈNH SỬA]\n"
            f"{prior}\n\n"
            f"YÊU CẦU CHỈNH SỬA: {source_query}\n"
            f"GIỌNG VĂN CỦA LƯỢT NÀY: {tone_label}\n"
            "- Sửa đúng bài trên theo yêu cầu, giữ nguyên sản phẩm, biến thể, "
            "số liệu và mọi điều kiện đã xác minh trong bài cũ.\n"
            # An 8B model reads "trang trọng" as licence to enrich the
            # reply, so a tone change added a full spec sheet that the
            # original customer question never asked about. The edit is
            # a REGISTER change, not a content change: state the same
            # facts in the same scope, nothing added or dropped.
            "- CHỈ đổi cách diễn đạt và độ dài, KHÔNG đổi phạm vi nội dung: "
            "thông tin nào có trong bài cũ thì giữ, thông tin nào không có "
            "trong bài cũ thì KHÔNG được thêm vào — kể cả khi ngữ cảnh có "
            "sẵn thông số kỹ thuật của máy. Khách hỏi gì thì trả lời đúng "
            "phần đó.\n"
            "- Nếu yêu cầu chỉnh sửa có nói độ dài hoặc số câu, bài sau chỉnh "
            "phải bám theo đúng độ dài/số câu đó. Giới hạn số câu tính cho "
            "TOÀN BỘ bài, kể cả lời chào và câu kết.\n"
            f"- Giọng văn bắt buộc của bài sau chỉnh: {tone_label}. Giọng của "
            "bài cũ chỉ giữ khi yêu cầu chỉnh sửa không đổi giọng.\n"
            f"{tone_rules}\n"
            "- Chỉ xuất nội dung đã chỉnh, KHÔNG thêm tiêu đề, không đánh "
            "dấu mục như 'Lời nhắn trả lời khách hàng:', không lặp lại bài, "
            "không chào thêm ở cuối, không giải thích thêm."
        )

    # ---- 4. Call LLM --------------------------------------------------
    num_predict = _NUM_PREDICT_BY_TYPE.get(content_type, 1200)
    # Ratchet: outcome starts at FALLBACK; only an explicit
    # successful LLM call + validator pass can promote to OK/CORRECTED.
    # This prevents a failed LLM (ok=False, content="") from being
    # reported as outcome=OK.
    outcome = "FALLBACK"
    validation_warnings: list[str] = []
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=prompt,
        model=None,
        num_predict=num_predict,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)

    # Trace breadcrumb: what came back from the LLM gateway?
    logger.warning(
        "llm_result.ok=%s answer_len=%s "
        "prompt_tokens=%s completion_tokens=%s "
        "error_class=%s model=%s latency_ms=%d",
        llm_result.ok,
        len(llm_result.answer or ""),
        llm_result.prompt_tokens,
        llm_result.completion_tokens,
        llm_result.error_class,
        llm_result.model_used,
        latency_ms,
    )

                                                                         
    spec_warnings: list[str] = []
    corrected_answer = llm_result.answer or ""

    if llm_result.ok:
        from services.context_assembly.orchestrator import ContextBuild
        # extract F-block for validator
        import re
        f_match = re.search(
            r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
            full_context,
        )
        f_block_text = ""
        if f_match:
            start = f_match.start()
            end_match = re.search(r"=== |\[RÀNG BUỘC", full_context[f_match.end():])
            end = (f_match.end() + end_match.start()) if end_match else len(full_context)
            f_block_text = full_context[start:end].strip()

        # Resolve the product(s) this draft is about BEFORE the validator runs.
        # The R-block can carry other models from the same family, so a
        # spec belonging to a sibling model reads as "valid" unless the
        # check is narrowed to the target product.
        merged_target_ids: list[str] = []
        if target_product_id:
            merged_target_ids.append(str(target_product_id))
        if selected_product_ids:
            for pid in selected_product_ids:
                sp = str(pid)
                if sp not in merged_target_ids:
                    merged_target_ids.append(sp)

        from services.answer_validator import (
            _pinned_variants_for_targets,
            build_citations_from_segments,
        )
        pinned_variants = _pinned_variants_for_targets(
            build, merged_target_ids or None,
        )

        # The citations come from the segments the draft was actually
        # written from. Passing an empty list reported "no source" for
        # a draft that quotes the exchange policy — the warning was
        # about the missing link, not about a missing source.
        citations = build_citations_from_segments(
            getattr(build, "segments", None),
        )

        val = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=citations,
            llm_outcome="OK",
            target_product_ids=merged_target_ids or None,
            target_variant_skus=pinned_variants or None,
        )
        if val.corrected_answer:
            corrected_answer = val.corrected_answer
        validation_warnings = list(val.warnings)
        # ``val.findings`` is the canonical record of what was
        # detected DURING the validator run — including spec scrub
        # events whose original token was already replaced with
        # the sentinel or the real value in ``corrected_answer``.
        # The previous implementation re-scanned ``corrected_answer``
        # and found nothing (the token was gone), so the history
        # of "this fabrication was scrubbed" was lost. Persist
        # the validator's findings directly so Sales sees what
        # was rewritten; re-scanning the scrubbed text is kept
        # only as a safety net for findings the validator missed
        # entirely (e.g. facade phrases not anchored to a spec
        # token).
        spec_findings_from_validator = [
            f for f in (val.findings or [])
            if f.rule == RULE_HALLUCINATED_SPEC
        ]
        # Ratchet: only an explicit PASSTHROUGH promotes to OK.
        # Validator states:
        #   PASSTHROUGH -> OK         (no intervention needed)
        #   CORRECTED   -> CORRECTED  (numeric/spec scrub applied)
        #   FALLBACK    -> FALLBACK   (rule engine replaces LLM output)
        if val.outcome == "FALLBACK":
            outcome = "FALLBACK"
        elif val.outcome == "CORRECTED":
            outcome = "CORRECTED"
        elif val.outcome == "PASSTHROUGH":
            outcome = "OK"
        else:
            # Unknown validator outcome — stay at FALLBACK.
            logger.warning(
                "Unknown validator outcome=%r; staying FALLBACK.",
                val.outcome,
            )

        # spec hallucination check. There are TWO sources of truth:
        #
        #   1. ``val.findings`` (validator run on the raw LLM answer)
        #      — captures every spec that was scrubbed or flagged,
        #        BEFORE the answer text was rewritten. This is the
        #        "history" of corrections and must NOT be lost.
        #   2. The post-scrub dispatcher `_run_br09_spec_check` —
        #        a safety net for findings the validator missed
        #        (e.g. facade phrases the validator's regex didn't
        #        recognise). Re-scanning the scrubbed text is
        #        known to drop already-fixed items, so we ONLY
        #        trust the finding list for the actual original
        #        tokens.
        #
        # Both lists are merged and de-duplicated so the same
        # finding is not surfaced twice (validator + safety-net).
        spec_warnings: list[str] = []
        if merged_target_ids:
            spec_warnings = _merge_spec_warnings(
                validator_findings=spec_findings_from_validator,
                raw_answer=llm_result.answer or "",
                corrected_answer=corrected_answer,
                build=build,
                target_product_id=target_product_id,
                selected_product_ids=selected_product_ids,
                target_ids_for_dispatcher=merged_target_ids,
                target_variant_skus=pinned_variants or None,
            )
    else:
        # LLM call did NOT succeed (timeout/connect/http/empty). Surface
        # the gateway's error_class in ``warnings`` so the FE and the
        # operator can see WHY the content is empty.
        validation_warnings = [f"llm_unavailable:{llm_result.error_class or 'unknown'}"]
        logger.warning(
            "LLM unavailable — forcing outcome=FALLBACK. "
            "error_class=%s",
            llm_result.error_class,
        )

                                                                     
                                                                    
                                                                    
                                                                 
    final_generated = llm_result.answer or ""
    # A revision edits the article the Sales already approved, so the
    # standing three-sentence cap of a fresh reply must not trim it.
    is_revision = bool((previous_content or "").strip())
    # Customer reply: collapse a duplicated/headed/over-long draft into the
    # single message the Sales will actually send. Runs AFTER validation so
    # BR-09 has already judged the numbers, and never touches marketing.
    if content_type == "customer_reply" and final_generated.strip():
        final_generated = _normalize_customer_reply(
            final_generated, source_query=source_query, is_revision=is_revision,
            context=full_context,
        )
    if not final_generated.strip() and outcome == "OK":
        outcome = "FALLBACK"
        validation_warnings = list(validation_warnings) + [
            "invariant_violation:outcome_ok_with_empty_content",
        ]
        logger.warning(
            "outcome was OK with empty content_generated; forced FALLBACK.",
        )

    # A draft that refuses the task is not a draft. The model declined
    # the WRITING task itself, so the answer carries no product fact, no
    # policy condition and no request for the missing details — nothing
    # the Sales could send. It must never be recorded as a successful
    # draft, and it is not a candidate for the Sales to edit either.
    if content_type == "customer_reply" and _is_refusal(final_generated):
        outcome = "FALLBACK"
        validation_warnings = list(validation_warnings) + [
            "model_refused_task:no_usable_draft",
        ]
        logger.warning(
            "customer_reply draft refused the task; forced FALLBACK. text=%r",
            final_generated[:120],
        )
        final_generated = ""
        corrected_answer = ""

    # ---- 6. Persist ---------------------------------------------------
    doc = {
        "user_id": str(user.get("id") or user.get("_id") or ""),
        "user_role": user.get("role", ""),
        "content_type": content_type,
        "title": None,
        "source_query": source_query,
        "source_product_ids": selected_product_ids or [],
        "target_product_id": target_product_id,
        "channel": channel,
        "content_generated": final_generated,
        "content_final": (
            _normalize_customer_reply(
                corrected_answer, source_query=source_query,
                is_revision=is_revision, context=full_context,
            )
            if (llm_result.ok and final_generated and content_type == "customer_reply")
            else (corrected_answer if (llm_result.ok and final_generated) else "")
        ),
        # Links the draft to the chat it was written in, so a reload can
        # replay it in place. Stays None when the caller sends no id.
        "conversation_id": conversation_id,
        "tone": tone,
        "context_build_id": str(build.id or ""),
        "model_used": llm_result.model_used,
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "snapshot_version": int(build.snapshot_version or 0) or 1,
        "latency_ms": latency_ms,
        "warnings": validation_warnings,
        "spec_warnings": spec_warnings,
        "outcome": outcome,
    }
    created = await generated_contents_repo.create(doc)
    return _to_response(created, content_type)

async def _load_or_build_context(
    source_query: str,
    context_build_id: str | None,
    selected_product_ids: list[str] | None,
):
    """Load a stored ContextBuild or build a fresh one."""
    if context_build_id:
        # Try to load from messages collection (stored there by assistant.py)
        from repositories.messages import messages_repo
        row = await messages_repo.get_by_id(context_build_id)
        if row:
            # Reconstruct minimal ContextBuild-like object
            from services.context_assembly.orchestrator import ContextBuild
                                                         
            pass  # fall through to build_fresh
        # Fall through to build fresh if not found
    return await _build_fresh_context(source_query, selected_product_ids)

async def _build_fresh_context(
    source_query: str,
    selected_product_ids: list[str] | None,
):
    """Build a fresh CAA context from the source query.

    For marketing content, ``selected_product_ids`` contains the target
    product(s). We extract the product name(s) and pass them as
    ``product_keywords_hint`` so the collector finds the correct product
    in the R-block even when the session filter would otherwise exclude
    it (e.g. the product was added to the DB after the current DOCX
    session was approved).
    """
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.orchestrator import SnapshotNotBuilt

    # Build keyword hints from the target product names so the collector
    # always surfaces the correct product in the R-block.
    product_keywords: list[str] | None = None
    if selected_product_ids:
        from repositories.products import product_repo
        pids = [p for p in selected_product_ids if p]
        if pids:
            rows = await product_repo.get_by_ids(pids)
            product_keywords = [
                str(r.get("name") or "")
                for r in rows
                if r.get("name")
            ]

    try:
        build = await build_context(
            ContextBuildOptions(
                query=source_query,
                qty=1,
                product_keywords=product_keywords,
            )
        )
        return build
    except SnapshotNotBuilt:
        return None

def _to_response(doc: dict[str, Any], content_type: str) -> dict[str, Any]:
    """Map a stored document to the API response shape."""
    generated = doc.get("content_generated") or ""
    final = doc.get("content_final")
    # ``content`` in the response is whatever the client should render
    # right now: the Sales-edited version if present, else the AI draft.
    content = final if final is not None else generated
    feedback = doc.get("feedback") or None
    feedback_rating = feedback.get("rating") if feedback else None
    return {
        "id": doc.get("id") or "",
        "content_type": doc.get("content_type") or content_type,
        "content": content,
        "content_generated": generated,
        "source_query": doc.get("source_query") or "",
        "context_build_id": doc.get("context_build_id"),
        "model_used": doc.get("model_used"),
        "prompt_tokens": doc.get("prompt_tokens"),
        "completion_tokens": doc.get("completion_tokens"),
        "latency_ms": doc.get("latency_ms") or 0,
        "warnings": doc.get("warnings") or [],
                                                        
        # MarketingStudio can highlight individual hallucinations.
        "spec_warnings": doc.get("spec_warnings") or [],
        "snapshot_version": doc.get("snapshot_version") or 0,
        "outcome": doc.get("outcome") or "OK",
        # echo the Rule Engine figures so the FE can show
        # them alongside the prose and re-use them on PATCH.
        "quote_figures": doc.get("quote_figures") or None,
        # Sales' thumbs rating ("" if a fresh draft). The FE uses this
        # to restore the 👍 / 👎 state when the bubble is re-mounted
        # (e.g. when navigating History → conversation and back).
        "feedback_rating": feedback_rating,
        # Echoed so the FE knows which chat the draft belongs to and
        # which tone produced it, without a second round trip.
        "conversation_id": doc.get("conversation_id"),
        "tone": doc.get("tone"),
    }

# ---------------------------------------------------------------------------
# spec-hallucination dispatcher.
# ---------------------------------------------------------------------------

def _run_br09_spec_check(
    *,
    answer: str,
    build: Any,
    target_product_id: str | None,
    selected_product_ids: list[str] | None,
    target_variant_skus: list[str] | None = None,
) -> list[str]:


    # Lazy import to keep this module importable without the full
                                                                   
    from services.answer_validator import _detect_hallucinated_specs

    target_ids: list[str] = []
    if target_product_id:
        target_ids.append(str(target_product_id))
    if selected_product_ids:
        for pid in selected_product_ids:
            sp = str(pid)
            if sp not in target_ids:
                target_ids.append(sp)

    # Scan the answer argument (which is the scrubbed corrected text when
    # called from generate_content, or the raw answer in other contexts).
    # Scanning the scrubbed text keeps spec_warnings in sync with
    # content_final: if the validator replaced H2 with "[chưa có trong
    # hệ thống]", we report the replacement, not the original fabrication.
    findings, _ = _detect_hallucinated_specs(
        answer=answer,  # scrubbed corrected text
        build=build,
        target_product_ids=target_ids or None,
        target_variant_skus=target_variant_skus or None,
        scrub=False,
    )
    out: list[str] = []
    for f in findings:
        snippet = ""
        if getattr(f, "snippet", None):
            snippet = f" (trong: «{f.snippet[:80]}…»)" if len(f.snippet) > 80 else f" (trong: «{f.snippet}»)"
        out.append(f"[BR-09] {f.reason}{snippet}")
    return out


def _finding_to_warning(f: Any) -> str:
    """Convert a validator :class:`ValidationFinding` into a
    ``spec_warnings``-compatible string.

    Mirrors the format produced by ``_run_br09_spec_check`` so the FE
    (MarketingStudio badges, Admin Quality dashboard) does not need
    to know which code path produced each warning.
    """
    snippet = getattr(f, "snippet", None) or ""
    if snippet:
        snippet = (
            f" (trong: «{snippet[:80]}…»)"
            if len(snippet) > 80
            else f" (trong: «{snippet}»)"
        )
    return f"[BR-09] {getattr(f, 'reason', '')}{snippet}"


def _merge_spec_warnings(
    *,
    validator_findings: list[Any],
    raw_answer: str,
    corrected_answer: str,
    build: Any,
    target_product_id: str | None,
    selected_product_ids: list[str] | None,
    target_ids_for_dispatcher: list[str],
    target_variant_skus: list[str] | None = None,
) -> list[str]:
    """Build the human-readable ``spec_warnings`` list.

    Contract:
      * Findings produced by ``validate_answer`` (which scrubbed or
        flagged spec tokens in the raw answer) ALWAYS survive into the
        output, even when the offending token has been replaced in
        ``corrected_answer`` by the sentinel or the correct value.
        This is the "history of corrections" guarantee.
      * The dispatcher re-scan is ONLY a safety net for findings the
        validator missed (e.g. spec-shaped phrases that did not match
        its regex set); its results are merged in but de-duplicated
        against the validator findings so we never surface the same
        token twice.
      * The output preserves declaration order so the FE can render
        the badges in the order the corrections happened.
    """
    seen_keys: set[tuple[str, str]] = set()
    out: list[str] = []

    for f in validator_findings:
        raw = (getattr(f, "original_value", "") or "").strip()
        repl = getattr(f, "replaced_with", None)
        key = (
            raw.lower(),
            ("" if repl is None else str(repl)).lower(),
        )
        if not raw or key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(_finding_to_warning(f))

    safety_net = _run_br09_spec_check(
        answer=corrected_answer,
        build=build,
        target_product_id=target_product_id,
        selected_product_ids=selected_product_ids,
        target_variant_skus=target_variant_skus,
    )
    # The safety net scans the SCRUBBED text. Findings are
    # already strings; we treat them as new entries unless the
    # same "<raw_value>" already came from the validator path.
    for line in safety_net:
        m = re.search(r"«([^»]+)»", line)
        token = (m.group(1).lower() if m else line.lower()).strip()
        if token in {k[0] for k in seen_keys}:
            continue
        # Record the token so a follow-up pass cannot double-insert.
        seen_keys.add((token, "safety_net"))
        out.append(line)
    return out


# ---------------------------------------------------------------------------
# quote_email — Rule Engine numbers + AI prose only
# ---------------------------------------------------------------------------

_QUOTE_FIGURES_REQUIRED = (
    "unit_price_before_discount",
    "discount_percent",
    "unit_price_after_discount",
    "qty",
    "total_price",
)


def _quote_figures_complete(figures: dict[str, Any] | None) -> bool:
    """True only when every required Rule Engine number is present."""
    if not figures:
        return False
    for key in _QUOTE_FIGURES_REQUIRED:
        if figures.get(key) is None:
            return False
        try:
            float(figures[key])
        except (TypeError, ValueError):
            return False
    try:
        if int(figures["qty"]) < 1:
            return False
    except (TypeError, ValueError):
        return False
    return True


async def _generate_quote_email(
    *,
    user: dict[str, Any],
    source_query: str,
    tone: str,
    selected_product_ids: list[str] | None,
    target_product_id: str | None,
    context_build_id: str | None,
    figures: dict[str, Any],
) -> dict[str, Any]:
    """Compose a quote_email draft where numbers come from the Rule
    Engine and AI only writes the intro/outro prose.

    The body is deterministic (``compose_quote_body``); the LLM is
    given the body as a hard fact it MUST NOT reproduce and asked for
    at most two opening + two closing sentences that contain no
    figures. A post-validator scans the assembled text to confirm
    every Rule Engine figure is still present.
    """
    t_start = time.perf_counter()

    unit_price_before_discount = float(figures["unit_price_before_discount"])
    discount_percent = float(figures["discount_percent"])
    unit_price_after_discount = float(figures["unit_price_after_discount"])
    qty = int(figures["qty"])
    total_price = float(figures["total_price"])
    selected_tier = figures.get("selected_tier") or None
    discount_policy_title = figures.get("discount_policy_title")
    warranty_months = figures.get("warranty_months")
    policy_version = int((selected_tier or {}).get("version_no") or 0)

    body_text = compose_quote_body(
        unit_price_before_discount=unit_price_before_discount,
        discount_percent=discount_percent,
        unit_price_after_discount=unit_price_after_discount,
        qty=qty,
        total_price=total_price,
        selected_tier=selected_tier,
        discount_policy_title=discount_policy_title,
        warranty_months=int(warranty_months) if warranty_months is not None else None,
        policy_version=policy_version,
    )

    system_prompt = (
        "Bạn là trợ lý nội bộ của cửa hàng TechHardware, hỗ trợ nhân viên Sales "
        "soạn đoạn tin nhắn gửi cho khách hàng doanh nghiệp.\n"
        "Bạn sẽ nhận được phần số liệu đã được hệ thống tính sẵn từ Rule Engine "
        "và CHỈ viết phần mở đầu (tối đa 2 câu) và phần kết thúc (tối đa 2 câu) "
        "bằng tiếng Việt. Tuyệt đối KHÔNG chèn bất kỳ con số nào (giá, phần "
        "trăm, số lượng, ngày tháng, phiên bản, mã sản phẩm) trong phần bạn viết; "
        "các con số sẽ do hệ thống tự chèn vào giữa. Trả lời đúng 2 phần, "
        "phân cách bằng dòng '<<<OUTRO>>>'."
    )
    user_prompt = (
        f"Yêu cầu sales: \"{source_query}\"\n\n"
        "Số liệu đã có (do hệ thống chèn tự động; bạn không cần lặp lại):\n"
        f"- Số lượng: {qty}\n"
        f"- % chiết khấu: {discount_percent:g}%\n"
        f"- Bảo hành: {warranty_months or '—'} tháng\n"
        f"- Chính sách: {discount_policy_title or '—'}\n\n"
        "Hãy trả lời gồm:\n"
        "1) Phần mở đầu (tối đa 2 câu tiếng Việt, lịch sự).\n"
        "2) Một dòng duy nhất chứa '<<<OUTRO>>>'.\n"
        "3) Phần kết thúc (tối đa 2 câu tiếng Việt).\n"
        "Không viết thêm bất kỳ con số nào."
    )

    full_prompt = f"{system_prompt}\n\n{user_prompt}"

    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=full_prompt,
        model=None,
        num_predict=180,
        stream=False,
    ))

    raw_answer = (llm_result.answer or "").strip() if llm_result.ok else ""
    warnings: list[str] = []
    if not llm_result.ok:
        warnings.append(f"llm_unavailable:{llm_result.error_class or 'unknown'}")

    intro: str
    outro: str
    ai_fallback = False
    if raw_answer and "<<<OUTRO>>>" in raw_answer:
        parts = raw_answer.split("<<<OUTRO>>>", 1)
        candidate_intro = parts[0].strip()
        candidate_outro = parts[1].strip()
        bad_intro = bool(detect_numbers_in_text(candidate_intro))
        bad_outro = bool(detect_numbers_in_text(candidate_outro))
        if bad_intro or bad_outro or not candidate_intro or not candidate_outro:
            intro = DEFAULT_INTRO_VI
            outro = DEFAULT_OUTRO_VI
            ai_fallback = True
            warnings.append("ai_fallback:numbered_or_malformed")
        else:
            intro = candidate_intro
            outro = candidate_outro
    else:
        intro = DEFAULT_INTRO_VI
        outro = DEFAULT_OUTRO_VI
        ai_fallback = True
        if not raw_answer:
            warnings.append("ai_fallback:empty_answer")
        else:
            warnings.append("ai_fallback:missing_sentinel")

    final_text = assemble_full_text(intro, body_text, outro)

    validator_figs = QuoteFigures(
        unit_price_before_discount=unit_price_before_discount,
        discount_percent=discount_percent,
        unit_price_after_discount=unit_price_after_discount,
        total_price=total_price,
    )
    warnings.extend(validate_full_text(final_text, figures=validator_figs))

    if not warnings:
        outcome = "OK"
    elif any(w.startswith("ai_fallback") for w in warnings):
        outcome = "FALLBACK"
    else:
        outcome = "CORRECTED"

    latency_ms = int((time.perf_counter() - t_start) * 1000)

    doc = {
        "user_id": str(user.get("id") or user.get("_id") or ""),
        "user_role": user.get("role", ""),
        "content_type": "quote_email",
        "title": None,
        "source_query": source_query,
        "source_product_ids": selected_product_ids or [],
        "target_product_id": target_product_id,
        "channel": None,
        "content_generated": final_text,
        "content_final": None,
        "context_build_id": context_build_id or "",
        "model_used": llm_result.model_used,
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "snapshot_version": policy_version or 1,
        "latency_ms": latency_ms,
        "warnings": warnings,
        "spec_warnings": [],
        "outcome": outcome,
        "quote_figures": {
            "unit_price_before_discount": unit_price_before_discount,
            "discount_percent": discount_percent,
            "unit_price_after_discount": unit_price_after_discount,
            "total_price": total_price,
            "qty": qty,
            "selected_tier": selected_tier,
            "discount_policy_title": discount_policy_title,
            "warranty_months": warranty_months,
        },
    }
    created = await generated_contents_repo.create(doc)
    return _to_response(created, "quote_email")
