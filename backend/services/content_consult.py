


from __future__ import annotations

import logging
import re
import time
import unicodedata
from typing import Any

from services.llm_gateway import LLMRequest, llm_gateway
from services.answer_validator import (
    RULE_HALLUCINATED_SPEC,
    _fallback_answer,
    _VND_RE,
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


_TONE_LABEL = {
    "friendly": "thân thiện, gần gũi",
    "formal": "trang trọng, lịch sự",
    "concise": "ngắn gọn, đi thẳng vào vấn đề",
                                                               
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
- Với câu hỏi về SỐ LƯỢNG hoặc TỔNG TIỀN: nêu rõ số lượng và tổng
  tiền đúng như [SỰ KIỆN ĐÃ XÁC MINH] ("Thành tiền N sp: ..."). Khi
  yêu cầu có nhắc tới tổng, câu trả lời PHẢI có dòng tổng tiền — thiếu
  dòng tổng là trả lời chưa đủ.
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
- CHỈ áp dụng mục này khi khách hỏi rõ về đổi trả, lỗi máy, hoàn tiền
  do lỗi. Với mọi câu hỏi khác (giá, tồn kho, cấu hình, pin, sạc, màu,
  trả góp, bảo hành định kỳ, chào hỏi), TUYỆT ĐỐI KHÔNG nhắc chính sách
  đổi trả, KHÔNG mở đầu bằng "Theo chính sách đổi trả của cửa hàng".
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
rồi nói điều kiện — NHƯNG chỉ khi khách hỏi rõ về đổi trả / lỗi máy
như mục trên. Với mọi yêu cầu khác, mở đầu bằng nội dung khách hỏi
(giá, tồn kho, cấu hình) và KHÔNG dùng cụm này. Câu đầu tiên KHÔNG được
bắt đầu bằng lời xin lỗi, lời cảm ơn, lời chào hay câu giới thiệu.

KHI KHÁCH HỎI ĐỔI MÁY MỚI NHƯNG THIẾU THÔNG TIN — CHỈ áp dụng khuôn
3 câu dưới khi khách hỏi rõ về đổi trả / lỗi máy. Với mọi yêu cầu khác,
KHÔNG dùng khuôn này, KHÔNG tự chèn điều kiện đổi trả vào câu trả lời.
Khi áp dụng, dựng đúng 3 câu theo KHUÔNG DƯỚI, giữ nguyên thứ tự,
không thêm câu nào:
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

_REVISION_TYPES = _MARKETING_TYPES | {"customer_reply"}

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



_TASK_REFUSAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"khong the\s*(?:giup|viet|soan|lam|thuc|tao ra|tra loi|giai dap)", "cannot do the task"),
    (r"toi la mo hinh ai", "ai disclaimer"),
    (r"toi khong phai la", "ai disclaimer"),
    (r"toi la tro ly", "ai disclaimer"),
)

_SUPPLY_REFUSAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"khong the\s*cung cap", "cannot provide"),
)

_ACTIONABLE_MARKERS: tuple[str, ...] = (
    "?", "cho em xin", "cho khach", "anh chi", "ban vui long", "vui long",
    "kiem tra", "xac nhan", "xac minh", "dieu kien", "theo chinh sach",
    "trong ", "ngay mua", "bieu hien", "mua may", "de em", "giup em",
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


_QTY_UNIT_RE = re.compile(
    r"(\d{1,5})\s*(chi[eế]c|c[aá]i|b[oộ]|m[aá]y|sp|con)\b",
    re.IGNORECASE,
)


def _extract_qty(text: str) -> int | None:
    """Return the order quantity stated in the text, if any.

    Only a number with a unit word counts ("20 chiếc"). A bare number
    is ignored so a sentence budget ("tối đa 3 câu") and a storage
    capacity ("256GB") are never read as an order size.
    """
    folded = _fold_vi(text or "")
    m = _QTY_UNIT_RE.search(folded)
    if not m:
        return None
    try:
        qty = int(m.group(1))
    except ValueError:
        return None
    return qty if qty >= 1 else None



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
    for pat, _label in _TASK_REFUSAL_PATTERNS:
        if re.search(pat, low):
            return True
    for pat, _label in _SUPPLY_REFUSAL_PATTERNS:
        if re.search(pat, low) and not actionable:
            return True
    if len(body) > 240:
        return False
    if re.search(r"khong the", low) and not actionable:
        return True
    return False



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


_CLOSING_REQUEST_RE = re.compile(
    r"(cung\s*cấp|cho\s+em\s*xin|cho\s+em\s*biết|gửi\s+em|cho\s+bạn\s*biết)\b",
    re.IGNORECASE,
)

_META_SENTENCE_RE = re.compile(
    r"^dưới\s*đây\s*là\s+(?:một\s+)?(?:câu\s+trả\s+lời|lời\s*nhắn|tin\s+nhắn"
    r"|thông\s+báo|đoạn\s+trò\s+chuyện)"
    r"|^đây\s+là\s+(?:một\s+)?(?:câu\s+trả\s+lời|lời\s*nhắn|tin\s+nhắn)"
    r"|^(?:lời\s*nhắn\s*trả\s*lời\s*khách\s*hàng|câu\s+trả\s+lời(?:\s*khách\s*hàng)?)\s*[:\-]?$"
    r"|^tôi\s+xin\s+lỗi\s+vì\s+chưa\s+hiểu\s+rõ"
    r"|^(?:bạn\s+cần\s+tôi|bạn\s+muốn\s+tôi|tôi\s+sẽ\s+trả\s+lời"
    r"|tôi\s+trả\s+lời\s+câu\s+hỏi\s+của\s+khách"
    r"|tôi\s+xin\s+trả\s+lời\s+như\s+sau"
    r"|tôi\s+sẽ\s+trả\s+lời\s+như\s+sau"
    r"|như\s+sau\s*là\s*:)"
    r"[^.?!]*[.?!]"
    r"|^[^.?!]*\[(?:sự\s+kiện\s+đã\s+xác\s+minh|ngữ\s+cảnh\s+đã\s+duyệt)"
    r"[^]]*\][^.?!]*[.?!]?$",
    re.IGNORECASE,
)

_CLOSING_STATEMENT_RE = re.compile(
    r"^(?:bạn\s+)?(?:cần\s+)?(?:cung\s*cấp|cho\s+em\s*xin|gửi\s+em)\b",
    re.IGNORECASE,
)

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


#: "Bạn đã đặt mua 10 chiếc" — the draft must not claim the customer
#: placed an order; nothing in the knowledge base confirms an order.
_FALSE_ORDER_CLAIM_RE = re.compile(
    r"(?:bạn|anh/chị|quý\s+khách|khách)\s+đã\s+(?:đặt\s+mua|đặt\s+đơn|mua\s+rồi|"
    r"đặt\s+hàng|chốt\s+đơn|chốt\s+đơn\s+rồi|hoàn\s+tất\s+đặt\s+mua)"
    r"|(?:đơn\s+hàng|đơn\s+của\s+bạn|đơn\s+đã\s+được\s+tạo)\s+đã\s+"
    r"(?:được\s+)?(?:gửi|tạo|chốt|hoàn\s+tất)",
    re.IGNORECASE,
)


def _strip_false_order_claims(text: str) -> str:
    """Remove sentences that claim an order the system never took."""
    if not text or not _FALSE_ORDER_CLAIM_RE.search(text):
        return text
    parts = re.split(r"(?<=[.!?…])\s+", text)
    kept = [p for p in parts if not _FALSE_ORDER_CLAIM_RE.search(p)]
    if not kept:
        return text
    return " ".join(kept)


def _as_question(sentence: str) -> str:
    """Make a stated request a question the customer can answer."""
    text = sentence.rstrip()
    if text.endswith("?"):
        return text
    return f"{text.rstrip('.!,;: ')}?"


_RETURN_CONDITION_RE = re.compile(
    r"^loi\b.*?\bdo\b\s+\S+.*?\b\d+\s+ngay\b[^:]*:",
    re.IGNORECASE,
)

_EXCHANGE_TOPIC_RE = re.compile(
    r"\b(doi\s*tra|tra\s*doi|doi\s*mau\s*moi|doi\s*may\s*moi|doi\s*mau\s*hang|"
    r"thu\s*cu|may\s*bi\s*loi|bi\s*loi|loi\s*may|loi\s*san\s*pham|"
    r"loi\s+cua\s*may)\b",
    re.IGNORECASE,
)

_DATE_GIVEN_RE = re.compile(
    r"mua[^\d]{0,20}\d{1,2}\s*[/.\-]\s*\d{1,2}"
    r"|\d{1,2}\s*[/.\-]\s*\d{1,2}[^\d]{0,20}mua",
    re.IGNORECASE,
)

_EXCHANGE_EXPLICIT_RE = re.compile(
    r"(doi\s*mau\s*moi|doi\s*may\s*moi|doi\s*mau\s*hang|thu\s*cu)",
    re.IGNORECASE,
)

_DEFECT_MENTION_RE = re.compile(
    r"(may\s*bi\s*loi|bi\s*loi|loi\s*may|loi\s*san\s*pham|"
    r"loi\s*cua\s*may|loi\s*nha\s*san\s*xuat|chai\s*pin|sut\s*pin|"
    r"khong\s*len\s*nguon|khong\s*sac\s*duoc|"
    r"man\s*hinh\s*(den|trang|soc|liet|hong|vo)|"
    r"vo\s*man|hong\s*man|nut\s*(liet|hong))",
    re.IGNORECASE,
)


def _mentions_defect(folded_query: str) -> bool:
    return bool(_DEFECT_MENTION_RE.search(folded_query or ""))


#: "Theo chính sách đổi trả của cửa hàng, ..."
_EXCHANGE_CLAIM_RE = re.compile(
    r"chinh\s*sach\s+doi\s*tra\s+cua\s+cua\s*hang"
    r"|theo\s+chinh\s*sach\s+doi\s*tra"
    r"|duoc\s+doi\s+san\s*pham\s+moi"
    r"|doi\s+mau\s*moi\s+cung\s+mau",
    re.IGNORECASE,
)


def _off_topic_draft(draft: str, *, source_query: str) -> str | None:
    """Name the reason a draft answered a different topic, or None.

    The exchange-policy clause is the one topic the model reaches for on
    its own: a price question can come back as a return-policy answer.
    When the request did not ask about it, the draft is off topic and
    the Rule Engine facts are used instead.
    """
    text = (draft or "").strip()
    if not text:
        return None
    if _asks_about_exchange(source_query):
        return None
    # The patterns are unaccented, so the draft is folded before matching.
    if not _EXCHANGE_CLAIM_RE.search(_fold_vi(text)):
        return None
    return (
        "draft answered the exchange policy while the request asked for "
        "a quote; Rule Engine facts returned instead"
    )


#: "Tồn kho: chưa xác nhận." — the caveat the catalogue demands.
_STOCK_UNCONFIRMED_RE = re.compile(
    r"ch[ưu]a\s*x[aá]c\s*nh[aậ]n|kh[aô]ng\s*x[aá]c\s*nh[aậ]n|"
    r"t[oồ]n\s*kho\s*ch[ưu]a|t[oồ]n\s*kho\s*kh[aâ]ng\s*x[aá]c\s*nh[aậ]n",
    re.IGNORECASE,
)


def _strip_off_topic_paragraphs(
    paragraphs: list[str], *, source_query: str,
) -> list[str]:
    """Drop the parts that answer a topic the request did not ask about.

    A price request can come back with an exchange-policy paragraph
    appended, or with the policy sentence glued onto the price
    paragraph. The off-topic sentence carries no requested information
    and reads as an unsolicited lecture, so it goes; the price stays.
    """
    if _asks_about_exchange(source_query):
        return paragraphs
    kept: list[str] = []
    for para in paragraphs:
        if not _EXCHANGE_CLAIM_RE.search(_fold_vi(para)):
            kept.append(para)
            continue
        sentences = _split_sentences(para)
        remaining = [
            s for s in sentences
            if not _EXCHANGE_CLAIM_RE.search(_fold_vi(s))
        ]
        if remaining:
            kept.append(" ".join(remaining).strip())
    return [p for p in kept if p]


def _split_sentences(text: str) -> list[str]:
    """Split a paragraph into sentences, keeping the punctuation."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]


def _ensure_stock_caveat(paragraphs: list[str], *, context: str) -> list[str]:
    """Keep the unconfirmed-stock caveat the catalogue requires.

    A bulk quote is priced by the Rule Engine, but the catalogue leaves
    the stock count unconfirmed. A draft that drops the caveat reads as
    a promise of availability, so the caveat is restored from the
    verified context when the draft left it out.
    """
    if not context:
        return paragraphs
    if not re.search(r"ch[ưu]a\s*x[aá]c\s*nh[aậ]n", context, re.IGNORECASE):
        return paragraphs
    joined = "\n".join(paragraphs)
    if _STOCK_UNCONFIRMED_RE.search(joined):
        return paragraphs
    caveat = "Tồn kho: chưa xác nhận."
    if paragraphs:
        return [*paragraphs, caveat]
    return [caveat]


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
    folded = _fold_vi(text)
    if _EXCHANGE_EXPLICIT_RE.search(folded):
        return True
    if not _EXCHANGE_TOPIC_RE.search(folded):
        return False
    return "doi tra" in folded or "tra doi" in folded or _mentions_defect(folded)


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
    head, sep, tail = body.partition(":")
    if not sep:
        head, tail = "", body
    head = head.strip().rstrip(",;")
    tail = tail.strip()
    if not head:
        return ""
    if not tail:
        return f"Theo chính sách đổi trả của cửa hàng, {head}."
    outcome = tail if tail.startswith("được") else f"được {tail}"
    return (
        "Theo chính sách đổi trả của cửa hàng, nếu "
        f"{head[0].lower() + head[1:]} thì {outcome}."
    )


_CONTENT_MARKERS: tuple[str, ...] = (
    "điều kiện", "chính sách", "trong vòng", "ngày mua", "biểu hiện",
    "thông tin", "cần", "bảo hành", "giá", "đổi mới", "đổi trả",
)

_ANSWER_MARKERS: tuple[str, ...] = (
    "giá", "bảo hành", "khuyến mãi", "niêm yết", "tháng",
    "tồn kho", "còn hàng", "còn máy", "sẵn hàng",
    "đơn giá", "tổng tiền", "thành tiền", "chiết khấu",
)


def _content_score(sentence: str) -> int:
    """How much a sentence is worth of the reply's limited slots."""
    low = sentence.lower()
    if any(marker in low for marker in _ANSWER_MARKERS):
        return 2
    if any(marker in low for marker in _CONTENT_MARKERS):
        return 1
    return 0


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
    return not _SENTENCE_WORD_RE.search(text)


def _cap_customer_reply(
    paragraphs: list[str], cap: int = 3, *, keep_procedure: bool = False,
) -> list[str]:
    """Cap a customer reply to ``cap`` sentences, keeping the question."""
    sentences: list[str] = []
    for para in paragraphs:
        sentences.extend(_split_sentences(para))
    while sentences and _FILLER_OPENER_RE.match(sentences[0].strip()):
        sentences.pop(0)
    sentences = [s for s in sentences if not _META_SENTENCE_RE.match(s.strip())]
    sentences = [s for s in sentences if not _is_product_name_only(s)]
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


_ASKED_PROCEDURE_RE = re.compile(
    r"(hoàn\s*tiền|tiền\s+hoàn|thời\s+gian\s+hoàn|thanh\s*toán\s+lại|"
    r"đăng\s*xuất|tài\s*khoản\s+(?:Google|iCloud|Samsung)|"
    r"thủ\s*tục|hóa\s*đơn|mang\s+máy\s+đến)",
    re.IGNORECASE,
)


def _customer_asked_procedure(source_query: str) -> bool:
    """True when the customer explicitly asked about refund or payment."""
    return bool(_ASKED_PROCEDURE_RE.search(source_query or ""))


#: "Cảm ơn bạn đã yêu cầu tôi viết lại trang trọng hơn." — the model
#: acknowledges the revision instruction instead of writing the reply.
_INSTRUCTION_ECHO_RE = re.compile(
    r"^(?:c[ảa]m\s+ơn\s+b[ạa]n|em\s+c[ảa]m\s+ơn|c[ảa]m\s+ơn\s+(?:anh|ch[ịi])"
    r"|t[ôo]i\s+đ[ãa]\s+vi[ếe]t\s+l[ạa]i|em\s+đ[ãa]\s+vi[ếe]t\s+l[ạa]i)"
    r"[^\n]*\b(?:y[êe]u\s+c[ầa]u|vi[ếe]t\s+l[ạa]i|r[uú]t\s+g[ọo]n|"
    r"trang\s+tr[ọo]ng|gi[ữu]\s+nguy[êe]n|ng[ắa]n\s+g[ọo]n)",
    re.IGNORECASE,
)


def _strip_instruction_echo(paragraphs: list[str]) -> list[str]:
    """Drop a paragraph that only acknowledges the revision instruction.

    "Cảm ơn bạn đã yêu cầu tôi viết lại trang trọng hơn" restates the
    instruction to the Sales, not to the customer, so it goes.
    """
    if len(paragraphs) < 2:
        return paragraphs
    if _INSTRUCTION_ECHO_RE.match(paragraphs[0].strip()):
        return paragraphs[1:]
    return paragraphs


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
    rest = "\n".join(paragraphs[1:])
    if rest.strip():
        return paragraphs[1:]
    return paragraphs


def _unwrap_quoted_script(paragraphs: list[str]) -> list[str]:
    """Remove the quotation marks around a scripted message.

    The draft is a message to send, not a document quoting one, so the
    surrounding double quotes must not reach the customer. A quote pair
    may wrap one paragraph or the whole draft, so the outer quotes are
    removed first and the per-paragraph ones afterwards.
    """
    if not paragraphs:
        return paragraphs
    text = "\n".join(paragraphs).strip()
    if (
        len(text) >= 2
        and text.startswith('"')
        and text.endswith('"')
        and text.count('"') % 2 == 0
    ):
        text = text[1:-1].strip()
    out: list[str] = []
    for para in text.split("\n"):
        chunk = para.strip()
        if len(chunk) >= 2 and chunk.startswith('"') and chunk.endswith('"'):
            chunk = chunk[1:-1].strip()
        out.append(chunk)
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
    paragraphs = _strip_instruction_echo(paragraphs)
    paragraphs = _unwrap_quoted_script(paragraphs)
    paragraphs = _drop_leading_greeting(paragraphs)
    paragraphs = _drop_trailing_greeting(paragraphs)
    paragraphs = [
        _strip_false_order_claims(p) for p in paragraphs
    ]
    paragraphs = _strip_off_topic_paragraphs(
        paragraphs, source_query=source_query,
    )

    cap = _requested_sentence_cap(source_query)
    if cap:
        paragraphs = _enforce_sentence_cap(paragraphs, cap)
    elif not is_revision:
        paragraphs = _cap_customer_reply(
            paragraphs,
            keep_procedure=_customer_asked_procedure(source_query),
        )

    if context:
        paragraphs = _ensure_stock_caveat(paragraphs, context=context)
        paragraphs = _ensure_policy_condition(
            paragraphs, context, source_query,
        )

    out = "\n\n".join(paragraphs).strip()
    return out or text.strip()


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
    cap = _requested_sentence_cap(source_query)
    if cap and cap < 3:
        return paragraphs
    if _date_already_given(source_query):
        need, closing = _NEED_SYMPTOM_SENTENCE, _QUESTION_SYMPTOM
    else:
        need, closing = _NEED_BOTH_SENTENCE, _QUESTION_BOTH
    return [condition, need, closing]

                                                                 
_NUM_PREDICT_BY_TYPE = {
    "customer_reply": 1200,
    "quote_email": 1200,
    "cskh_script": 1200,
    "marketing_post": 700,
    "marketing_description": 700,
}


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
    qty: int = 1,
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

    ``qty`` is the order quantity the draft quotes. A revision turn
    ("khách đổi thành 20 chiếc") states it in the request, so the
    Rule Engine must price that quantity instead of a single unit.
    """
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

    build = await _load_or_build_context(
        source_query=source_query,
        context_build_id=context_build_id,
        selected_product_ids=selected_product_ids,
        qty=qty,
        prior_product_id=target_product_id,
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

    system_prompt = _build_system_prompt(tone, content_type)
    full_context = build.C or ""
    tone_label = _TONE_LABEL.get(tone, "thuyết phục")

    if content_type in _MARKETING_TYPES:
        instruction = _INSTRUCTIONS[content_type].format(
            query=source_query,
            tone=tone_label,
        )
    else:
        instruction = _INSTRUCTIONS.get(content_type, "").format(query=source_query)
    prompt = f"{system_prompt}\n\n[NGỮ CẢNH ĐÃ DUYỆT]\n{full_context}\n\n{instruction}"

    prior = (previous_content or "").strip()
    if prior and content_type in _REVISION_TYPES:
        tone_rules = _tone_edit_guidance(tone)
        qty_note = ""
        new_qty = _extract_qty(source_query)
        if new_qty and new_qty >= 1:
            qty_note = (
                f"\n- YÊU CẦU CHỈNH SỬA NÀY ĐỔI SỐ LƯỢNG: bài sau chỉnh phải "
                f"dùng {new_qty} chiếc. Số lượng, đơn giá và TỔNG TIỀN phải "
                f"theo đúng số lượng {new_qty} chiếc trong [SỰ KIỆN ĐÃ XÁC "
                f"MINH]; tuyệt đối không giữ lại số lượng hay tổng tiền của "
                f"bài cũ.\n"
            )
        prompt += (
            "\n\n[BÀI ĐÃ VIẾT — CẦN CHỈNH SỬA]\n"
            f"{prior}\n\n"
            f"YÊU CẦU CHỈNH SỬA: {source_query}\n"
            f"GIỌNG VĂN CỦA LƯỢT NÀY: {tone_label}\n"
            "- Sửa đúng bài trên theo yêu cầu, giữ nguyên sản phẩm, biến thể, "
            "số liệu và mọi điều kiện đã xác minh trong bài cũ.\n"
            "- CHỈ đổi cách diễn đạt và độ dài, KHÔNG đổi phạm vi nội dung: "
            "thông tin nào có trong bài cũ thì giữ, thông tin nào không có "
            "trong bài cũ thì KHÔNG được thêm vào — kể cả khi ngữ cảnh có "
            "sẵn thông số kỹ thuật của máy. Khách hỏi gì thì trả lời đúng "
            "phần đó.\n"
            "- Nếu yêu cầu chỉnh sửa có nói độ dài hoặc số câu, bài sau chỉnh "
            "phải bám theo đúng độ dài/số câu đó. Giới hạn số câu tính cho "
            "TOÀN BỘ bài, kể cả lời chào và câu kết.\n"
            f"{qty_note}"
            f"- Giọng văn bắt buộc của bài sau chỉnh: {tone_label}. Giọng của "
            "bài cũ chỉ giữ khi yêu cầu chỉnh sửa không đổi giọng.\n"
            f"{tone_rules}\n"
            "- Chỉ xuất nội dung đã chỉnh, KHÔNG thêm tiêu đề, không đánh "
            "dấu mục như 'Lời nhắn trả lời khách hàng:', không lặp lại bài, "
            "không chào thêm ở cuối, không giải thích thêm."
        )

    num_predict = _NUM_PREDICT_BY_TYPE.get(content_type, 1200)
    outcome = "FALLBACK"
    validation_warnings: list[str] = []
    from config.llm import OLLAMA_NUM_CTX
    from core.local_tokenizer import LocalLlamaTokenizer
    try:
        prompt_tokens = LocalLlamaTokenizer.count(prompt)
    except Exception:
        prompt_tokens = None
    if prompt_tokens is not None and prompt_tokens + num_predict > OLLAMA_NUM_CTX:
        logger.warning(
            "content prompt over budget: prompt_tokens=%s num_predict=%s limit=%s",
            prompt_tokens, num_predict, OLLAMA_NUM_CTX,
        )
        return await _prompt_over_budget_response(
            user=user, content_type=content_type, source_query=source_query,
            tone=tone, selected_product_ids=selected_product_ids,
            target_product_id=target_product_id, channel=channel,
            context_build_id=str(getattr(build, "id", None) or context_build_id or ""),
            conversation_id=conversation_id, t_start=t_start,
            prompt_tokens=prompt_tokens, num_predict=num_predict,
        )
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=prompt,
        model=None,
        num_predict=num_predict,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)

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

        citations = build_citations_from_segments(
            getattr(build, "segments", None),
        )

        val = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=citations,
            llm_outcome="OK",
            pricing_results=list(
                getattr(build, "F_pricing_results", []) or []
            ),
            target_product_ids=merged_target_ids or None,
            target_variant_skus=pinned_variants or None,
            query=source_query,
        )
        if val.corrected_answer:
            corrected_answer = val.corrected_answer
        validation_warnings = list(val.warnings)
        spec_findings_from_validator = [
            f for f in (val.findings or [])
            if f.rule == RULE_HALLUCINATED_SPEC
        ]
        if val.outcome == "FALLBACK":
            outcome = "FALLBACK"
        elif val.outcome == "CORRECTED":
            outcome = "CORRECTED"
        elif val.outcome == "PASSTHROUGH":
            outcome = "OK"
        else:
            logger.warning(
                "Unknown validator outcome=%r; staying FALLBACK.",
                val.outcome,
            )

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

        off_topic = _off_topic_draft(
            corrected_answer, source_query=source_query,
        )
        if off_topic:
            validation_warnings = list(validation_warnings) + [off_topic]
            # The off-topic paragraphs go, but the price paragraphs stay:
            # a blank answer would leave the Sales with nothing to send.
            _kept = _strip_off_topic_paragraphs(
                [p.strip() for p in re.split(r"\n{2,}", corrected_answer) if p.strip()],
                source_query=source_query,
            )
            # A leftover that carries no price cannot answer a quote
            # request, so the verified facts take its place.
            if _kept and not _VND_RE.search("\n".join(_kept)):
                _kept = []
            if _kept:
                corrected_answer = "\n\n".join(_kept)
                logger.warning(
                    "customer_reply draft answered another topic; "
                    "off-topic paragraphs removed. %s",
                    off_topic,
                )
            else:
                outcome = "FALLBACK"
                # The Rule Engine facts are the deliverable: a blank
                # answer would leave the Sales with nothing to send.
                corrected_answer = _fallback_answer(f_block_text)
                logger.warning(
                    "customer_reply draft answered another topic; forced "
                    "FALLBACK. %s",
                    off_topic,
                )
    else:
        validation_warnings = [f"llm_unavailable:{llm_result.error_class or 'unknown'}"]
        logger.warning(
            "LLM unavailable — forcing outcome=FALLBACK. "
            "error_class=%s",
            llm_result.error_class,
        )

                                                                     
                                                                    
                                                                    
                                                                 
    final_generated = llm_result.answer or ""
    is_revision = bool((previous_content or "").strip())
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
    *,
    qty: int = 1,
    prior_product_id: str | None = None,
):
    """Load a stored ContextBuild or build a fresh one."""
    if context_build_id:
        from repositories.messages import messages_repo
        row = await messages_repo.get_by_id(context_build_id)
        if row:
            from services.context_assembly.orchestrator import ContextBuild

            pass
    return await _build_fresh_context(
        source_query,
        selected_product_ids,
        qty=qty,
        prior_product_id=prior_product_id,
    )


async def _build_fresh_context(
    source_query: str,
    selected_product_ids: list[str] | None,
    *,
    qty: int = 1,
    prior_product_id: str | None = None,
):
    """Build a fresh CAA context from the source query.

    For marketing content, ``selected_product_ids`` contains the target
    product(s). We extract the product name(s) and pass them as
    ``product_keywords_hint`` so the collector finds the correct product
    in the R-block even when the session filter would otherwise exclude
    it (e.g. the product was added to the DB after the current DOCX
    session was approved).

    A revision turn ("viết lại ngắn gọn", "khách đổi thành 20 chiếc")
    names no product, so the collector finds no R-block and the F-block
    comes back empty — the LLM then has no verified fact to quote and
    the draft degrades into a refusal. ``prior_product_id`` carries the
    product the previous draft was about, so the revision is priced and
    described against the same catalogue row.
    """
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.orchestrator import SnapshotNotBuilt

    product_keywords: list[str] | None = None
    pin_ids = [p for p in (selected_product_ids or []) if p]
    if prior_product_id and prior_product_id not in pin_ids:
        pin_ids.append(prior_product_id)
    if pin_ids:
        from repositories.products import product_repo
        rows = await product_repo.get_by_ids(pin_ids)
        product_keywords = [
            str(r.get("name") or "")
            for r in rows
            if r.get("name")
        ]

    # The product is pinned by id, not looked up by name: the catalogue
    # may spell the line differently from the way the user typed it, and
    # a keyword search would then rank other rows above the right one.
    try:
        build = await build_context(
            ContextBuildOptions(
                query=source_query,
                qty=qty,
                product_keywords=product_keywords,
                pinned_product_ids=pin_ids or None,
            )
        )
        return build
    except SnapshotNotBuilt:
        return None

def _to_response(doc: dict[str, Any], content_type: str) -> dict[str, Any]:
    """Map a stored document to the API response shape."""
    generated = doc.get("content_generated") or ""
    final = doc.get("content_final")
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
        "spec_warnings": doc.get("spec_warnings") or [],
        "snapshot_version": doc.get("snapshot_version") or 0,
        "outcome": doc.get("outcome") or "OK",
        "quote_figures": doc.get("quote_figures") or None,
        "feedback_rating": feedback_rating,
        "conversation_id": doc.get("conversation_id"),
        "tone": doc.get("tone"),
    }


async def _prompt_over_budget_response(
    *, user: dict[str, Any], content_type: str, source_query: str,
    tone: str, selected_product_ids: list[str] | None,
    target_product_id: str | None, channel: str | None,
    context_build_id: str, conversation_id: str | None,
    t_start: float, prompt_tokens: int | None, num_predict: int,
) -> dict[str, Any]:
    """Persist a controlled over-budget draft instead of calling the LLM."""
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
        "conversation_id": conversation_id,
        "tone": tone,
        "context_build_id": context_build_id,
        "model_used": None,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": None,
        "snapshot_version": 1,
        "latency_ms": latency_ms,
        "warnings": ["prompt_over_budget"],
        "spec_warnings": [],
        "outcome": "FALLBACK",
    }
    created = await generated_contents_repo.create(doc)
    created["prompt_tokens"] = prompt_tokens
    return _to_response(created, content_type)


def _run_br09_spec_check(
    *,
    answer: str,
    build: Any,
    target_product_id: str | None,
    selected_product_ids: list[str] | None,
    target_variant_skus: list[str] | None = None,
) -> list[str]:


                                                                   
    from services.answer_validator import _detect_hallucinated_specs

    target_ids: list[str] = []
    if target_product_id:
        target_ids.append(str(target_product_id))
    if selected_product_ids:
        for pid in selected_product_ids:
            sp = str(pid)
            if sp not in target_ids:
                target_ids.append(sp)

    findings, _ = _detect_hallucinated_specs(
        answer=answer,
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
    for line in safety_net:
        m = re.search(r"«([^»]+)»", line)
        token = (m.group(1).lower() if m else line.lower()).strip()
        if token in {k[0] for k in seen_keys}:
            continue
        seen_keys.add((token, "safety_net"))
        out.append(line)
    return out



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

    try:
        from config.llm import OLLAMA_NUM_CTX as _QUOTE_CTX
        from core.local_tokenizer import LocalLlamaTokenizer as _QUOTE_TOK
        _quote_tokens = _QUOTE_TOK.count(full_prompt)
    except Exception:
        _quote_tokens = None
    if _quote_tokens is not None and _quote_tokens + 180 > _QUOTE_CTX:
        logger.warning(
            "quote_email prompt over budget: prompt_tokens=%s limit=%s",
            _quote_tokens, _QUOTE_CTX,
        )
        intro = DEFAULT_INTRO_VI
        outro = DEFAULT_OUTRO_VI
        final_text = assemble_full_text(intro, body_text, outro)
        _over_warnings: list[str] = ["prompt_over_budget"]
        _over_warnings.extend(validate_full_text(
            final_text,
            figures=QuoteFigures(
                unit_price_before_discount=unit_price_before_discount,
                discount_percent=discount_percent,
                unit_price_after_discount=unit_price_after_discount,
                total_price=total_price,
            ),
        ))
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
            "model_used": None,
            "prompt_tokens": _quote_tokens,
            "completion_tokens": None,
            "snapshot_version": policy_version or 1,
            "latency_ms": latency_ms,
            "warnings": _over_warnings,
            "spec_warnings": [],
            "outcome": "FALLBACK",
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
