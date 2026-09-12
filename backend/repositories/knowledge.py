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

class DocumentRepository(BaseRepository):
    def __init__(self):
        super().__init__("documents")

    async def get_by_group(self, group_id: str) -> List[Dict[str, Any]]:
        return await self.get_all(query={"group_id": group_id}, limit=100)

group_repo = KnowledgeGroupRepository()
prompt_repo = KnowledgePromptRepository()
knowledge_item_repo = KnowledgeItemRepository()
document_repo = DocumentRepository()
