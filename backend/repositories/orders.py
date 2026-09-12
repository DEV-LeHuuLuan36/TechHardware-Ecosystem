from typing import Any, Dict, List, Optional
from repositories.base import BaseRepository

class OrderRepository(BaseRepository):
    def __init__(self):
        super().__init__("orders")

    async def get_by_user(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        return await self.get_all(query={"user_id": user_id}, limit=limit)

order_repo = OrderRepository()
