from typing import Any, Dict, List, Optional
from repositories.base import BaseRepository

class CategoryRepository(BaseRepository):
    def __init__(self):
        super().__init__("categories")

    async def get_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        return await self.get_one({"slug": slug})

category_repo = CategoryRepository()
