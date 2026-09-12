from typing import List, Dict, Any, Optional
from schemas import BuildItem, CompatibilityCheckResponse, CompatibilityIssue
from repositories.products import product_repo

class CompatibilityService:
    async def check_build_compatibility(self, items: List[BuildItem]) -> CompatibilityCheckResponse:
        product_ids = [item.product_id for item in items]
        products = await product_repo.get_by_ids(product_ids)
        product_map = {p["id"]: p for p in products}

        issues: List[CompatibilityIssue] = []
        cpu_item = None
        mb_item = None
        ram_items = []
        gpu_items = []
        psu_item = None
        case_item = None
        
        total_price = 0.0
        total_wattage = 80  # Base system consumption (motherboard, fans, storage)

        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            
            total_price += prod.get("price", 0.0)
            cat = item.category.lower()
            tags = prod.get("compatibility_tags", {})
            specs = prod.get("specifications", {})
            
            # Extract wattage
            tdp = tags.get("tdp_watts") or specs.get("tdp") or specs.get("tdp_watts") or 0
            try:
                total_wattage += int(str(tdp).replace("W", "").strip())
            except Exception:
                pass

            if cat in ["cpu", "processor"]:
                cpu_item = prod
            elif cat in ["motherboard", "mainboard"]:
                mb_item = prod
            elif cat in ["ram", "memory"]:
                ram_items.append(prod)
            elif cat in ["gpu", "graphics_card", "vga"]:
                gpu_items.append(prod)
            elif cat in ["psu", "power_supply"]:
                psu_item = prod
            elif cat in ["case", "chassis"]:
                case_item = prod

        # 1. CPU vs Motherboard Socket Compatibility
        if cpu_item and mb_item:
            cpu_socket = (cpu_item.get("compatibility_tags", {}).get("socket") or 
                          cpu_item.get("specifications", {}).get("socket") or "").strip().upper()
            mb_socket = (mb_item.get("compatibility_tags", {}).get("socket") or 
                         mb_item.get("specifications", {}).get("socket") or "").strip().upper()
            
            if cpu_socket and mb_socket and cpu_socket != mb_socket:
                issues.append(CompatibilityIssue(
                    level="error",
                    component_a=cpu_item["name"],
                    component_b=mb_item["name"],
                    message=f"Incompatible Sockets: CPU uses {cpu_socket} while Motherboard supports {mb_socket}."
                ))
            elif cpu_socket and mb_socket:
                issues.append(CompatibilityIssue(
                    level="info",
                    component_a=cpu_item["name"],
                    component_b=mb_item["name"],
                    message=f"Socket Match: Both components use socket {cpu_socket}."
                ))

        # 2. Motherboard vs RAM Memory Standard (DDR4 / DDR5)
        if mb_item and ram_items:
            mb_memory = (mb_item.get("compatibility_tags", {}).get("memory") or 
                         mb_item.get("specifications", {}).get("memory_type") or "").strip().upper()
            
            for ram in ram_items:
                ram_memory = (ram.get("compatibility_tags", {}).get("memory") or 
                              ram.get("specifications", {}).get("memory_type") or "").strip().upper()
                if mb_memory and ram_memory and mb_memory != ram_memory:
                    issues.append(CompatibilityIssue(
                        level="error",
                        component_a=mb_item["name"],
                        component_b=ram["name"],
                        message=f"Memory Standard Mismatch: Motherboard requires {mb_memory}, but RAM is {ram_memory}."
                    ))

        # 3. Power Supply Wattage Sufficiency
        recommended_psu_wattage = int(total_wattage * 1.3)  # 30% safety headroom
        if psu_item:
            psu_wattage = (psu_item.get("compatibility_tags", {}).get("wattage") or 
                           psu_item.get("specifications", {}).get("wattage") or 0)
            try:
                psu_watts = int(str(psu_wattage).replace("W", "").strip())
                if psu_watts < total_wattage:
                    issues.append(CompatibilityIssue(
                        level="error",
                        component_a=psu_item["name"],
                        component_b="System Total",
                        message=f"Critical Power Shortage: PSU is only {psu_watts}W, while estimated system load is {total_wattage}W."
                    ))
                elif psu_watts < recommended_psu_wattage:
                    issues.append(CompatibilityIssue(
                        level="warning",
                        component_a=psu_item["name"],
                        component_b="System Total",
                        message=f"Tight Power Headroom: PSU is {psu_watts}W. We recommend at least {recommended_psu_wattage}W for peak transients."
                    ))
                else:
                    issues.append(CompatibilityIssue(
                        level="info",
                        component_a=psu_item["name"],
                        component_b="System Total",
                        message=f"Excellent Power Headroom: {psu_watts}W is sufficient for the {total_wattage}W estimated load."
                    ))
            except Exception:
                pass

        # 4. Form Factor (Case vs Motherboard)
        if case_item and mb_item:
            mb_form = (mb_item.get("compatibility_tags", {}).get("form_factor") or 
                       mb_item.get("specifications", {}).get("form_factor") or "").upper()
            case_form = (case_item.get("compatibility_tags", {}).get("supported_motherboards") or 
                         case_item.get("specifications", {}).get("supported_motherboards") or "").upper()
            
            if mb_form and case_form and mb_form not in case_form:
                issues.append(CompatibilityIssue(
                    level="warning",
                    component_a=mb_item["name"],
                    component_b=case_item["name"],
                    message=f"Check Physical Clearance: Motherboard is {mb_form}. Please verify case specs ({case_form})."
                ))

        has_errors = any(i.level == "error" for i in issues)

        return CompatibilityCheckResponse(
            is_compatible=not has_errors,
            total_wattage=total_wattage,
            recommended_psu_wattage=recommended_psu_wattage,
            issues=issues,
            total_price=round(total_price, 2)
        )

compatibility_service = CompatibilityService()
