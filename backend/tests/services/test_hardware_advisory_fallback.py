"""T5.11-freeze: HardwareAdvisoryFallbackProvider returns a single neutral sentence for ANY query."""
import asyncio
from services.ai import HardwareAdvisoryFallbackProvider

_NEUTRAL = 'Hệ thống tạm thời chưa soạn được câu trả lời. Dữ liệu đã tra cứu được hiển thị bên dưới.'

_FORBIDDEN = (
    "Ryzen", "RTX", "7800X3D", "14900K", "4080", "Socket", "DDR4",
    "DDR5", "Corsair", "ASUS", "mainboard", "PSU", "TECH10",
    "BUILD5", "SMEVIP", "bo mach", "CPU", "GPU", "VGA",
    "iPhone", "Galaxy", "Xiaomi", "AMD", "Intel",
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

def test_neutral_legacy_pc():
    out = asyncio.run(_run('Ryzen 7 7800X3D dung voi RAM DDR4 duoc khong?'))
    _assert_neutral(out, "legacy_pc")

def test_neutral_marketing():
    out = asyncio.run(_run('Viet bai marketing cho chip Intel Core i9-14900K'))
    _assert_neutral(out, "marketing")

def test_neutral_sales_script():
    out = asyncio.run(_run('Soan kich ban tu van khach cho PC gaming 50 trieu'))
    _assert_neutral(out, "sales_script")

def test_neutral_promo():
    out = asyncio.run(_run('Ma TECH10 co con ap dung khong?'))
    _assert_neutral(out, "promo")

def test_neutral_4080_psu():
    out = asyncio.run(_run('Card RTX 4080 can nguon may watt?'))
    _assert_neutral(out, "4080_psu")

def test_no_forbidden_pc_keyword_in_any_query():
    queries = [
        'Gia iPhone 18 Pro 512GB la bao nhieu?',
        'Ryzen 7 7800X3D gia bao nhieu?',
        'Intel Core i9-14900K con hang khong?',
        'Card RTX 4080 Super dung voi nguon 750W duoc khong?',
        'Tu van cau hinh PC gaming 30 trieu',
        'Ma giam gia TECH10 con su dung duoc khong?',
    ]
    for q in queries:
        out = asyncio.run(_run(q))
        for word in _FORBIDDEN:
            assert word not in out, f"query {q!r} -> {word!r} in {out!r}"
