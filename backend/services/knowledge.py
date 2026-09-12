import os
import tempfile
import pandas as pd
from typing import List, Dict, Any, Optional
from repositories.knowledge import group_repo, prompt_repo, knowledge_item_repo, document_repo
from schemas import KnowledgeMatrixResponse

class KnowledgeService:
    async def generate_matrix(self, group_id: str) -> KnowledgeMatrixResponse:
        documents = await document_repo.get_by_group(group_id)
        prompts = await prompt_repo.get_all(limit=100)
        items = await knowledge_item_repo.get_by_group(group_id)
        
        doc_titles = [d["title"] for d in documents] if documents else ["Overview", "Technical Spec"]
        prompt_names = [p["name"] for p in prompts] if prompts else ["Summary", "Key Findings"]
        
        matrix: Dict[str, Dict[str, str]] = {}
        for d in doc_titles:
            matrix[d] = {}
            for p in prompt_names:
                matrix[d][p] = "Pending analysis or not available"

        for item in items:
            d_title = item.get("document_title")
            p_name = item.get("prompt_name")
            ans = item.get("answer", "")
            if d_title in matrix:
                matrix[d_title][p_name] = ans

        return KnowledgeMatrixResponse(
            records=doc_titles,
            prompts=prompt_names,
            matrix=matrix
        )

    async def export_matrix_excel(self, group_id: str) -> str:
        matrix_data = await self.generate_matrix(group_id)
        
        # Build DataFrame: rows = records, columns = prompts
        rows = []
        for record in matrix_data.records:
            row = {"Document / Component": record}
            for prompt in matrix_data.prompts:
                row[prompt] = matrix_data.matrix.get(record, {}).get(prompt, "")
            rows.append(row)
            
        df = pd.DataFrame(rows)
        
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            file_path = tmp.name
            
        df.to_excel(file_path, index=False)
        return file_path

    async def parse_document_file(self, file_path: str, filename: str) -> str:
        """Parse document using markitdown"""
        try:
            from markitdown import MarkItDown
            md = MarkItDown()
            result = md.convert(file_path)
            return result.text_content
        except Exception as e:
            # Fallback text reading
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()
            except Exception:
                return f"Content extracted from {filename} (MarkItDown fallback)"

knowledge_service = KnowledgeService()
