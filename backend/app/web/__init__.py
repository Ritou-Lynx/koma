"""Optional web-search capability for the AI ask panel."""

from app.web.search import (
    WebSearchOutcome,
    WebSource,
    format_search_block,
    parse_responses_payload,
    search_web,
    should_search,
)

__all__ = [
    "WebSearchOutcome",
    "WebSource",
    "format_search_block",
    "parse_responses_payload",
    "search_web",
    "should_search",
]
