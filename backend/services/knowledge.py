import os
import tempfile
import pandas as pd
from typing import List, Dict, Any, Optional
from repositories.knowledge import group_repo, prompt_repo, knowledge_item_repo, document_repo
from schemas import KnowledgeMatrixResponse


class KnowledgeService:
    """Knowledge matrix rendering.

    The matrix is intentionally read-only: it joins ``knowledge_items``
    rows by (document, prompt) for a given group. Items carry their
    own ``status`` so the FE can distinguish ``Draft`` rows (not yet
    approved for the snapshot) from ``Approved`` ones. Generation is
    handled by the API router in ``api/v1/knowledge.py`` so the LLM
    call is wired alongside the queue, validator, and rate limits.
    """

    async def generate_matrix(self, group_id: str) -> KnowledgeMatrixResponse:
        documents = await document_repo.get_by_group(group_id)
        prompts = await prompt_repo.get_all(limit=100)
        # Snapshot input must come from Approved items only. Drafts
        # and PendingApproval rows live in the same collection but
        # are filtered out here so the matrix always shows the
        # version that is actually in the snapshot consumed by the AI.
        items = await knowledge_item_repo.get_approved_by_group(group_id)
        # Also peek at drafts so we can flag cells that already have
        # a newer draft awaiting review (per spec P.6 / MASTER_CONTEXT
        # §K.5 — UI must show "có bản nháp mới").
        drafts = await knowledge_item_repo.get_all(
            query={"group_id": group_id, "status": {"$in": ["Draft", "PendingApproval"]}},
            limit=500,
        )

        doc_titles = [d["title"] for d in documents] if documents else []
        prompt_names = [p["name"] for p in prompts] if prompts else []

        matrix: Dict[str, Dict[str, str]] = {}
        draft_flags: Dict[str, Dict[str, bool]] = {}
        for d in doc_titles:
            matrix[d] = {}
            draft_flags[d] = {}
            for p in prompt_names:
                # Render an explicit placeholder for un-done pairs so the
                # FE always has a row to display.
                matrix[d][p] = ""
                draft_flags[d][p] = False

        for item in items:
            d_title = item.get("document_title")
            p_name = item.get("prompt_name")
            ans = item.get("answer") or ""
            if d_title in matrix and ans.strip():
                matrix[d_title][p_name] = ans

        for draft in drafts:
            d_title = draft.get("document_title")
            p_name = draft.get("prompt_name")
            if d_title in draft_flags and p_name in draft_flags[d_title]:
                draft_flags[d_title][p_name] = True

        return KnowledgeMatrixResponse(
            records=doc_titles,
            prompts=prompt_names,
            matrix=matrix,
            draft_flags=draft_flags,
        )

    async def export_matrix_excel(self, group_id: str) -> str:
        matrix_data = await self.generate_matrix(group_id)

        rows: List[Dict[str, Any]] = []
        for record in matrix_data.records:
            row: Dict[str, Any] = {"Document / Component": record}
            for prompt in matrix_data.prompts:
                row[prompt] = matrix_data.matrix.get(record, {}).get(prompt, "")
            rows.append(row)

        df = pd.DataFrame(rows)

        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            file_path = tmp.name

        df.to_excel(file_path, index=False)
        return file_path

    async def parse_document_file(self, file_path: str, filename: str) -> str:
        """Parse document using markitdown."""
        try:
            from markitdown import MarkItDown
            md = MarkItDown()
            result = md.convert(file_path)
            return result.text_content
        except Exception as e:
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()
            except Exception:
                return f"Content extracted from {filename} (MarkItDown fallback)"


knowledge_service = KnowledgeService()