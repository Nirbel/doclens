"""The cluster smoke script's Qdrant round trip also runs here, so it cannot silently rot."""

from qdrant_client import AsyncQdrantClient

from scripts.smoke_services import qdrant_roundtrip


async def test_qdrant_roundtrip_passes_on_the_in_memory_backend() -> None:
    summary = await qdrant_roundtrip(AsyncQdrantClient(":memory:"), "test_")
    assert "hybrid RRF" in summary and "expiry delete" in summary
