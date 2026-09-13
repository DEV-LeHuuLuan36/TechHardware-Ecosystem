import asyncio
import sys
import os
import glob
from datetime import datetime

# Add backend directory to sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
sys.path.insert(0, backend_dir)

from motor.motor_asyncio import AsyncIOMotorClient
from core.config import settings
from core.security import get_password_hash

async def seed():
    print(f"Connecting to MongoDB at {settings.EFFECTIVE_MONGODB_URI} -> {settings.MONGODB_DATABASE}...")
    client = AsyncIOMotorClient(settings.EFFECTIVE_MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]

    # Clean existing collections in tech_hardware_db.
    # NB: ``documents`` is intentionally NOT in this list — T1.2 migration
    # reads from the legacy ``documents`` collection and produces
    # ``documents`` + ``document_versions``. Wiping it here would lose
    # the source data.
    # NB: ``pricing_policies`` is intentionally NOT in this list — T1.3 migration
    # reads from the legacy ``pricing_policies`` collection and produces
    # ``discount_policies`` + ``discount_tiers``. Wiping it here would lose
    # the source data.
    print("Initializing collections...")
    for coll in [
        "users", "categories", "products", "orders",
        "knowledge_groups", "knowledge_prompts", "knowledge_items",
        "warranty_policies",
        "document_versions", "approval_records", "audit_logs",
        "price_lists", "discount_policies", "discount_tiers",
    ]:
        await db[coll].delete_many({})

    # 1. SEED USERS (T1.1 RBAC: four roles)
    print("Seeding Users (4 RBAC roles)...")
    # Drop any user with a legacy 3-role role first (defensive idempotency).
    await db["users"].delete_many({"role": {"$in": ["admin", "staff", "customer"]}})

    now = datetime.utcnow()
    users = [
        {"username": "sales", "email": "sales@techhardware.com",
         "full_name": "Sales Representative",
         "hashed_password": get_password_hash("Sales@2026"),
         "role": "SALES", "is_admin": False, "is_active": True,
         "created_at": now},
        {"username": "product_admin", "email": "product_admin@techhardware.com",
         "full_name": "Product Administrator",
         "hashed_password": get_password_hash("ProdAdm@2026"),
         "role": "PRODUCT_ADMIN", "is_admin": False, "is_active": True,
         "created_at": now},
        {"username": "sales_manager", "email": "sales_manager@techhardware.com",
         "full_name": "Sales Manager",
         "hashed_password": get_password_hash("SalesMgr@2026"),
         "role": "SALES_MANAGER", "is_admin": False, "is_active": True,
         "created_at": now},
        {"username": "sysadmin", "email": "sysadmin@techhardware.com",
         "full_name": "System Administrator",
         "hashed_password": get_password_hash("SysAdm@2026"),
         "role": "SYSTEM_ADMIN", "is_admin": True, "is_active": True,
         "created_at": now},
    ]
    # Idempotent upsert by username; re-running seed will not duplicate.
    for u in users:
        await db["users"].update_one(
            {"username": u["username"]},
            {"$setOnInsert": u},
            upsert=True,
        )

    # 2. SEED ALL 11 HARDWARE CATEGORIES
    print("Seeding All 11 Computer Hardware Categories...")
    categories = [
        {"name": "Bộ vi xử lý (CPU)", "slug": "cpu", "icon": "Cpu", "description": "Bộ vi xử lý máy tính để bàn Intel & AMD Ryzen"},
        {"name": "Bo mạch chủ (Mainboard)", "slug": "mainboard", "icon": "Layers", "description": "Bo mạch chủ chuẩn Socket AM5 & LGA 1700 hỗ trợ DDR5/DDR4"},
        {"name": "Bộ nhớ RAM (RAM)", "slug": "ram", "icon": "Server", "description": "Bộ nhớ kênh đôi DDR5 và DDR4 tốc độ cao"},
        {"name": "Card đồ họa (GPU)", "slug": "gpu", "icon": "Monitor", "description": "Card xử lý đồ họa NVIDIA GeForce RTX 40-Series & AMD Radeon"},
        {"name": "Ổ cứng thể rắn (SSD)", "slug": "ssd", "icon": "HardDrive", "description": "Ổ cứng thể rắn chuẩn PCIe 4.0 và PCIe 5.0 NVMe M.2"},
        {"name": "Ổ cứng cơ (HDD)", "slug": "hdd", "icon": "Database", "description": "Ổ cứng lưu trữ dung lượng lớn Seagate, WD 3.5 inch SATA 6Gb/s"},
        {"name": "Nguồn máy tính (PSU)", "slug": "psu", "icon": "Zap", "description": "Bộ nguồn chuẩn ATX 3.0, 80 Plus Gold & Platinum chịu tải cao"},
        {"name": "Vỏ máy tính (Case)", "slug": "case", "icon": "Box", "description": "Vỏ máy tính Mid-Tower & Dual-Chamber kính cường lực"},
        {"name": "Tản nhiệt CPU (Cooler)", "slug": "cooler", "icon": "Wind", "description": "Tản nhiệt khí tháp đôi và tản nhiệt nước AIO 360mm"},
        {"name": "Màn hình máy tính (Monitor)", "slug": "monitor", "icon": "Tv", "description": "Màn hình chuyên game OLED 240Hz và màn hình đồ họa chuẩn màu"},
        {"name": "Máy tính xách tay (Laptop)", "slug": "laptop", "icon": "Laptop", "description": "Laptop Gaming & Workstation hiệu năng cao"}
    ]
    cat_res = await db["categories"].insert_many(categories)
    cat_ids = {cat["slug"]: str(res_id) for cat, res_id in zip(categories, cat_res.inserted_ids)}

    # 3. SEED PRODUCTS COVERING ALL 11 CATEGORIES
    print("Seeding Hardware Products with specs, compatibility & pricing...")
    products = [
        # 1. CPU
        {
            "name": "AMD Ryzen 7 7800X3D Gaming Processor",
            "slug": "amd-ryzen-7-7800x3d",
            "category_id": cat_ids["cpu"],
            "brand": "AMD",
            "price": 449.99,
            "original_price": 499.99,
            "stock": 35,
            "images": ["https://images.unsplash.com/photo-1555617981-dac3880eac6e?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1555617981-dac3880eac6e?w=400&auto=format&fit=crop&q=80",
            "short_desc": "8 Cores, 16 Threads với 96MB 3D V-Cache độc quyền - vi xử lý gaming mạnh mẽ và tiết kiệm điện nhất.",
            "description": "AMD Ryzen 7 7800X3D thống trị bảng xếp hạng FPS game 1440p và 4K. Công nghệ xếp tầng 3D V-Cache mang lại độ trễ khung hình cực thấp và chỉ số 1% low FPS ổn định hoàn hảo.",
            "specifications": {
                "socket": "AM5",
                "cores": "8",
                "threads": "16",
                "base_clock": "4.2 GHz",
                "boost_clock": "5.0 GHz",
                "cache": "104MB (L2+L3 3D V-Cache)",
                "tdp_watts": 120,
                "memory_support": "DDR5-5200 / EXPO 6000MHz",
                "pcie_lanes": "PCIe 5.0 (24 Lanes)"
            },
            "compatibility_tags": {"socket": "AM5", "memory": "DDR5", "tdp_watts": 120},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 5.0,
            "review_count": 142,
            "created_at": datetime.utcnow()
        },
        {
            "name": "Intel Core i9-14900K Desktop Processor",
            "slug": "intel-core-i9-14900k",
            "category_id": cat_ids["cpu"],
            "brand": "Intel",
            "price": 549.99,
            "original_price": 599.99,
            "stock": 25,
            "images": ["https://images.unsplash.com/photo-1591799264318-7e6ef8ddb7ea?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1591799264318-7e6ef8ddb7ea?w=400&auto=format&fit=crop&q=80",
            "short_desc": "24 cores (8P + 16E) lên tới 6.0 GHz với Intel Thermal Velocity Boost.",
            "description": "Vi xử lý máy trạm cao cấp 24 nhân 32 luồng tối ưu mạnh mẽ cho render đồ họa 3D, dựng phim Premiere 4K/8K và đa nhiệm nặng.",
            "specifications": {
                "socket": "LGA1700",
                "cores": "24 (8 P-Cores + 16 E-Cores)",
                "threads": "32",
                "base_clock": "3.2 GHz",
                "boost_clock": "6.0 GHz",
                "cache": "36MB Intel Smart Cache",
                "tdp_watts": 125,
                "max_turbo_power": 253,
                "memory_support": "DDR5-5600, DDR4-3200"
            },
            "compatibility_tags": {"socket": "LGA1700", "memory": "DDR5", "tdp_watts": 253},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 86,
            "created_at": datetime.utcnow()
        },

        # 2. MAINBOARD
        {
            "name": "ASUS ROG STRIX B650E-F GAMING WIFI",
            "slug": "asus-rog-strix-b650e-f-wifi",
            "category_id": cat_ids["mainboard"],
            "brand": "ASUS",
            "price": 269.99,
            "original_price": 299.99,
            "stock": 28,
            "images": ["https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1518770660439-4636190af475?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Bo mạch chủ AM5 ATX với PCIe 5.0 x16, DDR5 6400+ OC, Wi-Fi 6E và 12+2 pha nguồn 80A.",
            "description": "Thiết kế tản nhiệt VRM dày dặn, hỗ trợ chuẩn cắm PCIe 5.0 cho card đồ họa và SSD M.2 thế hệ mới, âm thanh SupremeFX đỉnh cao.",
            "specifications": {
                "socket": "AM5",
                "chipset": "AMD B650E",
                "form_factor": "ATX",
                "memory_type": "DDR5",
                "memory_slots": 4,
                "max_memory": "192GB",
                "pcie_slots": "1x PCIe 5.0 x16, 1x PCIe 4.0 x16",
                "m2_slots": "1x M.2 PCIe 5.0, 2x M.2 PCIe 4.0"
            },
            "compatibility_tags": {"socket": "AM5", "memory": "DDR5", "form_factor": "ATX"},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 94,
            "created_at": datetime.utcnow()
        },
        {
            "name": "MSI MAG Z790 TOMAHAWK WIFI",
            "slug": "msi-mag-z790-tomahawk-wifi",
            "category_id": cat_ids["mainboard"],
            "brand": "MSI",
            "price": 249.99,
            "original_price": 279.99,
            "stock": 32,
            "images": ["https://images.unsplash.com/photo-1563770660941-20978e870e26?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1563770660941-20978e870e26?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Bo mạch chủ Intel LGA 1700 ATX với 16+1+1 Duet Rail VRM, DDR5 7200+ OC và 4 khe M.2 Shield Frozr.",
            "description": "Lựa chọn hàng đầu cho các cấu hình Intel Core i7 và i9 ép xung ổn định, trang bị Wi-Fi 6E và cổng LAN 2.5Gbps.",
            "specifications": {
                "socket": "LGA1700",
                "chipset": "Intel Z790",
                "form_factor": "ATX",
                "memory_type": "DDR5",
                "memory_slots": 4,
                "max_memory": "192GB",
                "pcie_slots": "1x PCIe 5.0 x16",
                "m2_slots": "4x M.2 PCIe 4.0"
            },
            "compatibility_tags": {"socket": "LGA1700", "memory": "DDR5", "form_factor": "ATX"},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 4.8,
            "review_count": 67,
            "created_at": datetime.utcnow()
        },

        # 3. RAM
        {
            "name": "Corsair Vengeance RGB DDR5 32GB (2x16GB) 6000MHz CL30",
            "slug": "corsair-vengeance-rgb-ddr5-32gb-6000mhz",
            "category_id": cat_ids["ram"],
            "brand": "Corsair",
            "price": 124.99,
            "original_price": 149.99,
            "stock": 55,
            "images": ["https://images.unsplash.com/photo-1562976540-1502c2145186?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1562976540-1502c2145186?w=400&auto=format&fit=crop&q=80",
            "short_desc": "DDR5-6000MHz CL30-36-36-76 độ trễ siêu thấp hỗ trợ AMD EXPO và Intel XMP 3.0.",
            "description": "Kit RAM tối ưu hiệu năng cao nhất cho CPU AMD Ryzen 7000/9000 và Intel Gen 14, tản nhiệt nhôm đen mờ với LED RGB 10 vùng sống động.",
            "specifications": {
                "memory_type": "DDR5",
                "capacity": "32GB (2x16GB)",
                "speed": "6000 MT/s",
                "timing": "CL30-36-36-76",
                "voltage": "1.40V"
            },
            "compatibility_tags": {"memory": "DDR5", "tdp_watts": 15},
            "warranty_months": 60,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 115,
            "created_at": datetime.utcnow()
        },

        # 4. GPU
        {
            "name": "ASUS TUF Gaming GeForce RTX 4080 Super 16GB GDDR6X",
            "slug": "asus-tuf-gaming-geforce-rtx-4080-super",
            "category_id": cat_ids["gpu"],
            "brand": "ASUS",
            "price": 1049.99,
            "original_price": 1149.99,
            "stock": 18,
            "images": ["https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=400&auto=format&fit=crop&q=80",
            "short_desc": "10,240 nhân CUDA, 16GB GDDR6X 256-bit, DLSS 3.5 Frame Generation và linh kiện đạt chuẩn quân đội.",
            "description": "Card đồ họa 4K Ultra mượt mà với tản nhiệt quạt bạc đạn kép, khung kim loại nguyên khối chống cong vênh và độ bền chuẩn TUF.",
            "specifications": {
                "vram": "16GB GDDR6X",
                "bus_width": "256-bit",
                "tdp_watts": 320,
                "recommended_psu": "750W - 850W",
                "interface": "PCIe 4.0 x16",
                "dimensions": "348.2 x 150 x 72.6 mm"
            },
            "compatibility_tags": {"interface": "PCIe 4.0 x16", "tdp_watts": 320},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 64,
            "created_at": datetime.utcnow()
        },
        {
            "name": "MSI GeForce RTX 4070 Ventus 2X 12G OC",
            "slug": "msi-geforce-rtx-4070-ventus-2x",
            "category_id": cat_ids["gpu"],
            "brand": "MSI",
            "price": 549.99,
            "original_price": 599.99,
            "stock": 30,
            "images": ["https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Card đồ họa 2K 144Hz nhỏ gọn 2 quạt TORX 4.0, công suất chỉ 200W TDP.",
            "description": "Lựa chọn cân bằng hoàn hảo cho các thùng máy kích thước gọn gàng, hiệu năng chiến mượt 1440p High/Ultra.",
            "specifications": {
                "vram": "12GB GDDR6X",
                "bus_width": "192-bit",
                "tdp_watts": 200,
                "recommended_psu": "650W"
            },
            "compatibility_tags": {"interface": "PCIe 4.0 x16", "tdp_watts": 200},
            "warranty_months": 36,
            "is_featured": False,
            # T2.1 / BR-05: discontinued because the RTX 4080 Super above is
            # the recommended upgrade in the same price band.
            "status": "Discontinued",
            "rating": 4.8,
            "review_count": 48,
            "created_at": datetime.utcnow()
        },

        # 5. SSD
        {
            "name": "Samsung 990 PRO 2TB PCIe 4.0 NVMe M.2 SSD",
            "slug": "samsung-990-pro-2tb-nvme-ssd",
            "category_id": cat_ids["ssd"],
            "brand": "Samsung",
            "price": 179.99,
            "original_price": 219.99,
            "stock": 65,
            "images": ["https://images.unsplash.com/photo-1597872200969-2b65d56bd16b?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1597872200969-2b65d56bd16b?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Tốc độ đọc tuần tự 7,450 MB/s, ghi tuần tự 6,900 MB/s, độ bền 1,200 TBW.",
            "description": "Ổ cứng SSD NVMe Gen 4 hiệu năng nhanh nhất cho workstation đồ họa và thời gian load màn chơi game gần như tức thì.",
            "specifications": {
                "capacity": "2TB",
                "interface": "PCIe Gen 4.0 x4, NVMe 2.0",
                "form_factor": "M.2 2280",
                "seq_read": "7450 MB/s",
                "seq_write": "6900 MB/s",
                "tbw": "1200 TBW"
            },
            "compatibility_tags": {"form_factor": "M.2 2280", "tdp_watts": 8},
            "warranty_months": 60,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 150,
            "created_at": datetime.utcnow()
        },

        # 6. HDD
        {
            "name": "Seagate BarraCuda 4TB 3.5 Inch SATA 6Gb/s HDD",
            "slug": "seagate-barracuda-4tb-hdd",
            "category_id": cat_ids["hdd"],
            "brand": "Seagate",
            "price": 89.99,
            "original_price": 99.99,
            "stock": 45,
            "images": ["https://images.unsplash.com/photo-1531492746076-161ca9bcad58?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1531492746076-161ca9bcad58?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Ổ cứng cơ 3.5 inch dung lượng lớn 4TB, tốc độ 5400 RPM với 256MB Cache lưu trữ dự phòng.",
            "description": "Giải pháp lưu trữ tài liệu, project phim ảnh và sao lưu dữ liệu máy chủ văn phòng SME chi phí tối ưu.",
            "specifications": {
                "capacity": "4TB",
                "form_factor": "3.5 inch",
                "interface": "SATA 6Gb/s",
                "rpm": "5400 RPM",
                "cache": "256MB"
            },
            "compatibility_tags": {"form_factor": "3.5 inch", "tdp_watts": 10},
            "warranty_months": 24,
            "is_featured": False,
            # T2.1 / BR-05: discontinued as spinning rust is no longer in
            # the recommended catalog (the seed only ships one storage SKU
            # and the recommendation goes to the 990 PRO SSD above).
            "status": "Discontinued",
            "rating": 4.7,
            "review_count": 33,
            "created_at": datetime.utcnow()
        },

        # 7. PSU
        {
            "name": "Corsair RM850x Shift 850W 80 Plus Gold ATX 3.0",
            "slug": "corsair-rm850x-shift-850w-gold",
            "category_id": cat_ids["psu"],
            "brand": "Corsair",
            "price": 159.99,
            "original_price": 179.99,
            "stock": 40,
            "images": ["https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Nguồn chuẩn ATX 3.0 & PCIe 5.0 có sẵn cáp 16-pin 12V-2x6, bảng cắm xoay hông độc quyền.",
            "description": "100% tụ điện Nhật Bản định mức 105°C, quạt 140mm FDB Zero RPM êm ái tuyệt đối, bảo hành chính hãng 10 năm.",
            "specifications": {
                "wattage": 850,
                "efficiency": "80 Plus Gold",
                "modularity": "Full Modular (Shift Interface)",
                "standard": "ATX 3.0 & PCIe 5.0 Ready",
                "fan": "140mm FDB with Zero RPM Mode"
            },
            "compatibility_tags": {"wattage": 850},
            "warranty_months": 120,
            "is_featured": True,
            "rating": 5.0,
            "review_count": 92,
            "created_at": datetime.utcnow()
        },

        # 8. CASE
        {
            "name": "Lian Li O11 Dynamic EVO Mid-Tower Case",
            "slug": "lian-li-o11-dynamic-evo-case",
            "category_id": cat_ids["case"],
            "brand": "Lian Li",
            "price": 149.99,
            "original_price": 169.99,
            "stock": 25,
            "images": ["https://images.unsplash.com/photo-1587202372634-32705e3bf49c?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1587202372634-32705e3bf49c?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Thiết kế buồng kép panoramic kính cường lực, hỗ trợ tản nhiệt nước Radiator 360mm ở 3 vị trí.",
            "description": "Vỏ case huyền thoại cho giới độ máy tính với khả năng xoay đảo ngược chiều linh hoạt, thông thoáng và tối ưu luồng gió.",
            "specifications": {
                "form_factor": "Mid-Tower Dual Chamber",
                "motherboard_support": "E-ATX, ATX, Micro-ATX, Mini-ITX",
                "gpu_clearance": "422 mm",
                "cpu_cooler_clearance": "167 mm",
                "radiator_support": "Top 360mm, Side 360mm, Bottom 360mm"
            },
            "compatibility_tags": {"form_factor": "ATX", "gpu_clearance_mm": 422},
            "warranty_months": 24,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 81,
            "created_at": datetime.utcnow()
        },

        # 9. COOLER
        {
            "name": "DeepCool AK620 Digital CPU Air Cooler",
            "slug": "deepcool-ak620-digital-cooler",
            "category_id": cat_ids["cooler"],
            "brand": "DeepCool",
            "price": 79.99,
            "original_price": 89.99,
            "stock": 35,
            "images": ["https://images.unsplash.com/photo-1544716278-ca5e3f4abd8c?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1544716278-ca5e3f4abd8c?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Tản nhiệt khí tháp đôi 6 ống đồng với màn hình LED hiển thị nhiệt độ CPU và tải thời gian thực.",
            "description": "Hiệu năng giải nhiệt lên tới 260W TDP, độ ồn cực thấp dưới 28 dBA, tương thích cả Intel LGA1700 và AMD AM5.",
            "specifications": {
                "type": "Dual-Tower Air Cooler",
                "heatpipes": "6x 6mm Copper Heatpipes",
                "tdp_support": "Up to 260W",
                "socket_support": "LGA1700, LGA1200, AM5, AM4",
                "display": "Real-time Temperature & CPU Usage Screen"
            },
            "compatibility_tags": {"socket": "AM5, LGA1700", "height_mm": 162, "tdp_watts": 5},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 4.8,
            "review_count": 52,
            "created_at": datetime.utcnow()
        },

        # 10. MONITOR
        {
            "name": "ASUS ROG Swift OLED PG27AQDM 27 Inch 240Hz 0.03ms",
            "slug": "asus-rog-swift-oled-pg27aqdm-monitor",
            "category_id": cat_ids["monitor"],
            "brand": "ASUS",
            "price": 799.99,
            "original_price": 899.99,
            "stock": 15,
            "images": ["https://images.unsplash.com/photo-1527443224154-c4a3942d3acf?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1527443224154-c4a3942d3acf?w=400&auto=format&fit=crop&q=80",
            "short_desc": "26.5 inch 2K QHD (2560x1440) OLED 240Hz, phản hồi 0.03ms GTG, 99% DCI-P3, HDR1000.",
            "description": "Màn hình Esports đỉnh cao với màu đen vô cực, độ tương phản tuyệt đối và bảo hành chống burn-in 3 năm chính hãng.",
            "specifications": {
                "screen_size": "26.5 inch",
                "resolution": "2560 x 1440 (QHD 2K)",
                "panel_type": "OLED with Anti-Glare micro-texture",
                "refresh_rate": "240Hz",
                "response_time": "0.03ms (GTG)",
                "color_gamut": "99% DCI-P3, sRGB 135%"
            },
            "compatibility_tags": {"resolution": "2560x1440", "refresh_rate": 240},
            "warranty_months": 36,
            "is_featured": True,
            "rating": 5.0,
            "review_count": 44,
            "created_at": datetime.utcnow()
        },

        # 11. LAPTOP
        {
            "name": "ASUS ROG Zephyrus G16 OLED Core Ultra 9 RTX 4070",
            "slug": "asus-rog-zephyrus-g16-oled-laptop",
            "category_id": cat_ids["laptop"],
            "brand": "ASUS",
            "price": 1999.99,
            "original_price": 2199.99,
            "stock": 10,
            "images": ["https://images.unsplash.com/photo-1603302576837-37561b2e2302?w=800&auto=format&fit=crop&q=80"],
            "thumbnail": "https://images.unsplash.com/photo-1603302576837-37561b2e2302?w=400&auto=format&fit=crop&q=80",
            "short_desc": "Laptop đồ họa & AI siêu mỏng nhẹ: Intel Core Ultra 9 185H, RTX 4070 8GB, 32GB LPDDR5X, 1TB SSD, màn 2.5K OLED 240Hz.",
            "description": "Khung nhôm CNC nguyên khối chỉ dày 1.49cm nặng 1.85kg, màn hình OLED ROG Nebula đỉnh cao cho kỹ sư đồ họa và doanh nhân di động.",
            "specifications": {
                "cpu": "Intel Core Ultra 9 185H (16 Cores, 22 Threads, 5.1 GHz)",
                "gpu": "NVIDIA GeForce RTX 4070 Laptop GPU 8GB (105W TGP)",
                "ram": "32GB LPDDR5X 7467MHz",
                "storage": "1TB PCIe 4.0 NVMe SSD",
                "display": "16 inch 2.5K OLED (2560x1600) 240Hz 0.2ms 100% DCI-P3",
                "weight": "1.85 kg"
            },
            "compatibility_tags": {"portable": True, "type": "Gaming & Workstation Laptop"},
            "warranty_months": 24,
            "is_featured": True,
            "rating": 4.9,
            "review_count": 29,
            "created_at": datetime.utcnow()
        }
    ]
    await db["products"].insert_many(products)

    # BR-05 (T2.1): backfill status="Active" for any pre-existing product
    # row that the seed script doesn't touch (re-runs are idempotent; this
    # only updates rows that don't yet have a status field).
    backfill = await db["products"].update_many(
        {"status": {"$exists": False}},
        {"$set": {"status": "Active"}},
    )
    if backfill.modified_count:
        print(
            f"  Migrated {backfill.modified_count} pre-existing product(s) "
            f"-> status='Active'"
        )

    # 4. SEED PRICING & DISCOUNT POLICIES
    print("Seeding Pricing Policies & Promo Codes...")
    pricing_policies = [
        {
            "name": "Mã Khuyến Mãi Linh Kiện TECH10",
            "code": "TECH10",
            "discount_percentage": 10,
            "min_order_amount": 300.0,
            "is_active": True,
            "description": "Giảm ngay 10% trên tổng giá trị hóa đơn cho mọi đơn hàng linh kiện từ $300 trở lên.",
            "created_at": datetime.utcnow()
        },
        {
            "name": "Ưu Đãi Ráp PC Trọn Bộ BUILD5",
            "code": "BUILD5",
            "discount_percentage": 5,
            "min_order_amount": 800.0,
            "is_active": True,
            "description": "Giảm thêm 5% và miễn phí lắp ráp, cài đặt, test tải nặng khi mua từ 5 linh kiện chính trở lên.",
            "created_at": datetime.utcnow()
        },
        {
            "name": "Chiết Khấu Doanh Nghiệp SMEVIP",
            "code": "SMEVIP",
            "discount_percentage": 12,
            "min_order_amount": 3000.0,
            "is_active": True,
            "description": "Chiết khấu đặc biệt 12% cho công ty/studio mua số lượng từ 3 bộ máy hoặc hóa đơn trên $3000.",
            "created_at": datetime.utcnow()
        }
    ]
    await db["pricing_policies"].insert_many(pricing_policies)

    # 5. SEED WARRANTY POLICIES
    print("Seeding Warranty Policies...")
    warranty_policies = [
        {"name": "Bộ vi xử lý (CPU)", "category": "cpu", "months": 36, "terms": "Bảo hành 36 tháng chính hãng tại Intel/AMD. 1 đổi 1 trong 30 ngày đầu."},
        {"name": "Bo mạch chủ (Mainboard)", "category": "mainboard", "months": 36, "terms": "Bảo hành 36 tháng chính hãng. Hỗ trợ cập nhật BIOS miễn phí trọn đời."},
        {"name": "Bộ nhớ RAM", "category": "ram", "months": 60, "terms": "Bảo hành 60 tháng (Lifetime Limited). Đổi mới ngay khi có lỗi chip nhớ."},
        {"name": "Card đồ họa (GPU)", "category": "gpu", "months": 36, "terms": "Bảo hành 36 tháng chính hãng. Kiểm tra và tra keo tản nhiệt định kỳ miễn phí."},
        {"name": "Ổ cứng SSD", "category": "ssd", "months": 60, "terms": "Bảo hành 60 tháng hoặc theo hạn mức TBW ghi tối đa."},
        {"name": "Ổ cứng HDD", "category": "hdd", "months": 24, "terms": "Bảo hành 24 tháng chính hãng tại Seagate/Western Digital."},
        {"name": "Nguồn máy tính (PSU)", "category": "psu", "months": 120, "terms": "Bảo hành 10 năm (120 tháng) cho các dòng Corsair 80 Plus Gold."},
        {"name": "Vỏ máy tính (Case)", "category": "case", "months": 24, "terms": "Bảo hành 24 tháng cho hệ thống cổng cắm và nút nguồn."},
        {"name": "Tản nhiệt CPU (Cooler)", "category": "cooler", "months": 36, "terms": "Bảo hành 36 tháng cho quạt và màn hình kỹ thuật số."},
        {"name": "Màn hình OLED (Monitor)", "category": "monitor", "months": 36, "terms": "Bảo hành 36 tháng chính hãng bao gồm bảo vệ chống hiện tượng burn-in."},
        {"name": "Máy tính xách tay (Laptop)", "category": "laptop", "months": 24, "terms": "Bảo hành 24 tháng chính hãng ASUS ROG toàn cầu."}
    ]
    await db["warranty_policies"].insert_many(warranty_policies)

    # 6. SEED CENTRALIZED KNOWLEDGE BASE & LOAD MARKDOWN FILES
    print("Seeding Knowledge Base Domain and Ingesting Markdown Knowledge...")
    kg = {
        "name": "SME Sales & Computer Hardware Knowledge Base",
        "slug": "hardware-sales-knowledge",
        "description": "Kho tri thức chuẩn hóa về linh kiện máy tính, quy tắc tương thích, kịch bản chốt sale và chính sách giá."
    }
    kg_res = await db["knowledge_groups"].insert_one(kg)
    group_id = str(kg_res.inserted_id)

    # Read all markdown files from knowledge/ directory and ingest into MongoDB
    knowledge_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "knowledge"))
    md_files = glob.glob(os.path.join(knowledge_dir, "*.md"))
    print(f"Ingesting {len(md_files)} knowledge markdown files from {knowledge_dir}...")

    for file_path in md_files:
        fname = os.path.basename(file_path)
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            doc = {
                "title": fname.replace(".md", "").replace("_", " ").title(),
                "filename": fname,
                "file_type": "md",
                "file_size": len(content.encode("utf-8")),
                "content": content,
                "parsed_content": content,
                "group_id": group_id,
                "created_at": datetime.utcnow()
            }
            await db["documents"].insert_one(doc)
            print(f"  [OK] Ingested: {fname} ({len(content)} chars)")
        except Exception as e:
            print(f"  [ERROR] Ingesting {fname}: {e}")

    # Seed Prompt templates
    prompts = [
        {"name": "Tư Vấn Thông Số Kỹ Thuật (Specs Consultation)", "content": "Tra cứu và giải thích thông số CPU, GPU, RAM, Socket và chuẩn giao tiếp.", "category": "Technical"},
        {"name": "Kiểm Tra Tương Thích & Công Suất Nguồn", "content": "Đối soát Socket, RAM DDR4/DDR5, tính tổng TDP và đề xuất công suất PSU chuẩn an toàn.", "category": "Compatibility"},
        {"name": "Soạn Câu Trả Lời Gửi Khách Hàng (Customer Reply)", "content": "Tự động tạo câu trả lời chuyên nghiệp, đầy đủ thông số và giá để gửi cho khách hàng.", "category": "CustomerReply"},
        {"name": "Tạo Kịch Bản Tư Vấn Bán Hàng (Sales Script)", "content": "Xây dựng kịch bản tư vấn theo nhu cầu Gaming/Đồ họa/Văn phòng và kỹ thuật xử lý từ chối.", "category": "SalesScript"},
        {"name": "Tạo Bài Viết Marketing & Khuyến Mãi", "content": "Soạn bài viết quảng cáo, bài so sánh và chương trình ưu đãi hấp dẫn có kêu gọi hành động.", "category": "Marketing"}
    ]
    await db["knowledge_prompts"].insert_many(prompts)

    # ------------------------------------------------------------------
    # T1.2 — Document Lifecycle migration.
    #
    # Pre-T1.2 the ``documents`` collection was flat: one row per file,
    # no versions, no approval workflow. T1.2 splits it into:
    #   documents          — logical concept (title, file_type, group_id)
    #   document_versions  — one row per upload iteration
    #
    # This migration is idempotent and conservative:
    #   1. Rename legacy collection ``documents`` to ``_legacy_documents``.
    #      (No-op if already renamed; safe to re-run.)
    #   2. Create one ``Document`` row per legacy document.
    #   3. Create one ``DocumentVersion`` row (version_no=1, status=Draft)
    #      per legacy document, preserving the original parsed content.
    #
    # We mark migrated docs with ``migrated_at`` so re-running the seed
    # does not produce duplicate Document rows.
    # ------------------------------------------------------------------
    print("Migrating documents to T1.2 lifecycle (idempotent)...")
    legacy_coll_name = "documents"
    legacy_stored_name = "_legacy_documents"
    legacy = db[legacy_coll_name]
    # 1. Rename the legacy collection once.
    existing_legacy = await db.list_collection_names()
    if legacy_coll_name in existing_legacy and legacy_stored_name not in existing_legacy:
        try:
            await db.rename_collection(legacy_coll_name, legacy_stored_name)
            print(f"  Renamed {legacy_coll_name} -> {legacy_stored_name}")
        except Exception as e:  # pragma: no cover - defensive
            print(f"  WARN: rename failed ({e}); continuing")
    legacy = db[legacy_stored_name]

    new_docs = db["documents"]
    new_versions = db["document_versions"]

    cursor = legacy.find({"migrated_at": {"$exists": False}})
    migrated_count = 0
    async for old in cursor:
        new_doc = {
            "title": old.get("title") or old.get("filename") or "Untitled",
            "file_type": (old.get("file_type") or "txt").lower(),
            "group_id": old.get("group_id"),
            "created_at": old.get("created_at") or datetime.utcnow(),
            "latest_version_no": 1,
            "latest_status": "Draft",
        }
        res = await new_docs.insert_one(new_doc)
        doc_id = res.inserted_id
        content = old.get("content", "") or ""
        # Use a heuristic token count for migrated versions so we don't
        # depend on Ollama during seed.
        token_count = max(int(len(content) / 3.5), 1)
        await new_versions.insert_one({
            "document_id": doc_id,
            "version_no": 1,
            "content_text": content,
            "token_count": token_count,
            "file_path": old.get("file_path"),
            "file_size": old.get("file_size", 0),
            "status": "Draft",
            "created_by": "product_admin",  # legacy seed creator
            "created_by_role": "PRODUCT_ADMIN",
            "created_at": new_doc["created_at"],
        })
        await legacy.update_one(
            {"_id": old["_id"]},
            {"$set": {"migrated_at": datetime.utcnow(),
                      "migrated_to_document_id": str(doc_id)}},
        )
        migrated_count += 1
    if migrated_count:
        print(f"  Migrated {migrated_count} document(s) -> documents/document_versions")
    else:
        print("  No legacy documents to migrate (already done or empty)")

    # ------------------------------------------------------------------
    # T1.3 — Pricing & Discount Policy migration.
    #
    # Pre-T1.3 the ``pricing_policies`` collection was flat:
    #   { name, category_id, discount_percentage, min_quantity, start_date, end_date, code, ... }
    #
    # T1.3 introduces three new collections:
    #   price_lists          — bảng giá niêm yết (not migrated here;
    #                          price already denormalized on Product schema)
    #   discount_policies    — chính sách chiết khấu theo bậc số lượng
    #   discount_tiers       — 1 row per tier
    #
    # Migration rules (per approved plan decision #2):
    #   - Only rows with ``min_quantity`` (qty-based) are migrated.
    #   - Rows with ONLY ``min_order_amount`` (money-based) → remain in
    #     ``_legacy_pricing_policies`` (not migrated).
    #   - Rows with ``code`` → remain legacy (promo codes not in scope).
    #   - Status = "Approved" (treated as pre-existing, approved by default).
    #   - migrated_at is set so re-running is idempotent.
    # ------------------------------------------------------------------
    print("Migrating pricing_policies to T1.3 lifecycle (idempotent)...")
    pp_coll_name = "pricing_policies"
    pp_legacy_name = "_legacy_pricing_policies"
    pp_legacy = db[pp_coll_name]
    existing = await db.list_collection_names()
    if pp_coll_name in existing and pp_legacy_name not in existing:
        try:
            await db.rename_collection(pp_coll_name, pp_legacy_name)
            print(f"  Renamed {pp_coll_name} -> {pp_legacy_name}")
        except Exception as e:
            print(f"  WARN: rename failed ({e}); continuing")
    pp_legacy = db[pp_legacy_name]

    new_dp = db["discount_policies"]
    new_dt = db["discount_tiers"]

    migrated_count = 0
    cursor = pp_legacy.find({"migrated_at": {"$exists": False}})
    async for old in cursor:
        # Decision #2: only migrate qty-based rows
        has_min_qty = "min_quantity" in old and old["min_quantity"] is not None
        has_code = "code" in old and old.get("code")
        has_min_order_amount_only = (
            "min_order_amount" in old
            and old["min_order_amount"] is not None
            and not has_min_qty
        )
        if has_code or has_min_order_amount_only:
            # Leave in legacy collection
            await pp_legacy.update_one(
                {"_id": old["_id"]},
                {"$set": {"migrated_at": datetime.utcnow(), "migrated_reason": "code_or_money_only"}},
            )
            continue

        if not has_min_qty:
            # No min_quantity field at all → also legacy
            await pp_legacy.update_one(
                {"_id": old["_id"]},
                {"$set": {"migrated_at": datetime.utcnow(), "migrated_reason": "no_min_quantity"}},
            )
            continue

        # Map to DiscountPolicy
        migrated_policy = {
            "title": old.get("name") or old.get("title") or "Migrated Policy",
            "product_ids": [],           # legacy has no product_id granularity
            "category_ids": (
                [old["category_id"]]
                if old.get("category_id") else []
            ),
            "tiers": [{
                "min_qty": int(old["min_quantity"]),
                "max_qty": None,
                "percent": float(old.get("discount_percentage", 0)),
            }],
            "effective_from": old.get("start_date") or old.get("created_at") or datetime.utcnow(),
            "effective_to": old.get("end_date"),
            "status": "Approved",  # pre-existing, treated as approved
            "created_by": "product_admin",
            "created_at": old.get("created_at") or datetime.utcnow(),
        }
        res = await new_dp.insert_one(migrated_policy)
        policy_id = res.inserted_id

        # Insert the single tier
        await new_dt.insert_one({
            "discount_policy_id": policy_id,
            "min_qty": int(old["min_quantity"]),
            "max_qty": None,
            "percent": float(old.get("discount_percentage", 0)),
            "created_at": datetime.utcnow(),
        })

        await pp_legacy.update_one(
            {"_id": old["_id"]},
            {"$set": {
                "migrated_at": datetime.utcnow(),
                "migrated_to_discount_policy_id": str(policy_id),
            }},
        )
        migrated_count += 1

    if migrated_count:
        print(f"  Migrated {migrated_count} pricing_policy(s) -> discount_policies + discount_tiers")
    else:
        print("  No pricing_policies to migrate (already done or empty)")

    print("\n==========================================================")
    print("  SEED DATA COMPLETED 100% WITH 11 HARDWARE CATEGORIES!")
    print("==========================================================")
    client.close()

if __name__ == "__main__":
    asyncio.run(seed())
