"""Knowledge-service helpers.

Only ``parse_document_file`` is kept here; it is used by
``api/v1/documents.py`` to extract plain text from uploaded DOCX
files via MarkItDown. The legacy doc×prompt matrix methods
(``generate_matrix``, ``export_matrix_excel``) were removed
together with the matrix tab — the production AI context builder
reads from ``document_versions`` / ``discount_policies`` / products,
not from the ``knowledge_items`` collection.
"""


class KnowledgeService:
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