from typing import Any, Dict, List, Optional
from repositories.base import BaseRepository

class KnowledgeGroupRepository(BaseRepository):
    def __init__(self):
        super().__init__("knowledge_groups")

class KnowledgePromptRepository(BaseRepository):
    def __init__(self):
        super().__init__("knowledge_prompts")

class KnowledgeItemRepository(BaseRepository):
    def __init__(self):
        super().__init__("knowledge_items")

    async def get_by_group(self, group_id: str) -> List[Dict[str, Any]]:
        return await self.get_all(query={"group_id": group_id}, limit=500)

    async def get_approved_by_group(self, group_id: str) -> List[Dict[str, Any]]:
        """Only the Approved items — the source of truth for the matrix.

        The knowledge matrix must show the approved version of every
        (document, prompt) cell. Drafts / PendingApproval / Rejected /
        superseded items are stored in the same collection but never
        leak into the matrix or the snapshot consumed by the AI.
        """
        return await self.get_all(
            query={"group_id": group_id, "status": "Approved"},
            limit=500,
        )

class DocumentRepository(BaseRepository):
    def __init__(self):
        super().__init__("documents")

    async def get_by_group(self, group_id: str) -> List[Dict[str, Any]]:
        return await self.get_all(query={"group_id": group_id}, limit=100)

group_repo = KnowledgeGroupRepository()
prompt_repo = KnowledgePromptRepository()
knowledge_item_repo = KnowledgeItemRepository()
document_repo = DocumentRepository()
