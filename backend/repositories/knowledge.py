from typing import Any, Dict, List, Optional
from repositories.base import BaseRepository


class KnowledgeGroupRepository(BaseRepository):
    """Repository for the canonical knowledge group.

    The matrix tab used to write here via a separate prompt + items
    pair; that flow was removed together with the matrix UI. The
    group collection is still the parent id for ``documents``
    (``documents.group_id``) and is therefore needed by
    ``DocumentManager`` (``GET /knowledge/groups``) and by the DOCX
    apply path (``ensure_knowledge_group``).
    """

    def __init__(self):
        super().__init__("knowledge_groups")


group_repo = KnowledgeGroupRepository()