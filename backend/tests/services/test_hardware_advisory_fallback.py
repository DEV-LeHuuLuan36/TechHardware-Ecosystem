"""T5.11-freeze: HardwareAdvisoryFallbackProvider returns a single neutral sentence for ANY query."""
import asyncio
from services.ai import HardwareAdvisoryFallbackProvider

_NEUTRAL = 'Hệ thống tạm thời chưa soạn được câu trả lời. Dữ liệu đã tra cứu được hiển thị bên dưới.'

# PC-builder keywords that MUST NOT appear in the fallback under any circumstance.
_FORBIDDEN = (
    "Ryzen", "RTX", "7800X3D", "14900K", "4080", "Socket", "DDR4",
    "DDR5", "Corsair", "ASUS", "mainboard", "PSU", "Zephyrus",
    "BUILD5", "bo mạch", "linh kiện lắp ráp",
)

async def _run(query):
    p = HardwareAdvisoryFallbackProvider()
    return await p.generate([{"role": "user", "content": query}])

def _assert_neutral(out, query):
    norm = " ".join(out.split())
    assert norm == _NEUTRAL, f"query={query!r} out={out!r}"

def test_neutral_pricing():
    out = asyncio.run(_run('Gia 30 chiec iPhone 18 Pro 512GB Bac la bao nhieu?'))
    _assert_neutral(out, "pricing")

def test_neutral_accessory_compat():
    out = asyncio.run(_run('Day dong ho 42mm co lap duoc Apple Watch 46mm khong?'))
    _assert_neutral(out, "accessory_compat")

def test_neutral_marketing():
    out = asyncio.run(_run('Viet bai Facebook gioi thieu iPhone 18 Pro'))
    _assert_neutral(out, "marketing")

def test_neutral_sales_script():
    out = asyncio.run(_run('Soan kich ban tu van khach mua MacBook'))
    _assert_neutral(out, "sales_script")

def test_no_forbidden_keyword_in_any_query():
    queries = [
        'Gia iPhone 18 Pro 512GB la bao nhieu?',
        'Ryzen 7 7800X3D gia bao nhieu?',
        'Intel Core i9-14900K con hang khong?',
        'Card RTX 4080 Super dung voi nguon 750W duoc khong?',
        'Tu van cau hinh PC gaming 30 trieu',
    ]
    for q in queries:
        out = asyncio.run(_run(q))
        _assert_neutral(out, q)
        for word in _FORBIDDEN:
            assert word not in out, f"query {q!r} -> {word!r} in {out!r}"
