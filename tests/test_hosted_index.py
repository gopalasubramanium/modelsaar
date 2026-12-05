"""A hosted document set keeps its quota and embedding space across concurrent imports."""

import asyncio

import pytest

from modelsaar.config import Config, EmbeddingContract, FileSearchTool, HostedToolsConfig
from modelsaar.hosted_tools import HostedTools
from modelsaar.protocol.openai import ProtocolError
from modelsaar.store import Store


@pytest.fixture
def index(tmp_path):
    database = Store(tmp_path / "state.sqlite")
    cfg = Config(
        embeddings=(EmbeddingContract(alias="search", deployments=("local/embed",)),),
        hosted_tools=HostedToolsConfig(
            enabled=True,
            file_search=(FileSearchTool(name="manual", embedding_alias="search", max_documents=1, chunk_chars=200, chunk_overlap=0),),
        ),
    )
    try:
        yield lambda embed: HostedTools(cfg, database, embed)
    finally:
        database.close()


def test_concurrent_imports_share_one_quota(index):
    async def run():
        both_started = asyncio.Event()
        started = 0

        async def embed(caller, alias, texts, deadline):
            nonlocal started
            started += 1
            if started == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=3)
            return [[1.0] for _ in texts], "local/embed", "edition-one"

        tools = index(embed)
        results = await asyncio.gather(
            tools.add_document("manual", "alpha.txt", "first entry", "admin"),
            tools.add_document("manual", "beta.txt", "second entry", "admin"),
            return_exceptions=True,
        )
        assert sum(isinstance(r, dict) for r in results) == 1
        denied = next(r for r in results if isinstance(r, ProtocolError))
        assert (denied.status, denied.code) == (413, "document_set_full")
        assert len(tools.documents("manual")) == 1

    asyncio.run(run())


def test_replacing_document_preserves_original_when_embedding_space_changes(index):
    batch_id = 0

    async def embed(caller, alias, texts, deadline):
        nonlocal batch_id
        batch_id += 1
        return [[1.0] for _ in texts], "local/embed", "edition-one" if batch_id <= 2 else "edition-two"

    async def run():
        tools = index(embed)
        await tools.add_document("manual", "guide.txt", "original", "admin")
        before = tools.documents("manual")
        with pytest.raises(ProtocolError) as exc:
            await tools.add_document("manual", "guide.txt", "new content " * 410, "admin")
        assert (exc.value.status, exc.value.code) == (409, "index_stale")
        assert tools.documents("manual") == before

    asyncio.run(run())
