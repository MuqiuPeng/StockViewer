"""
Data sources API endpoints.
"""
from typing import List

from fastapi import APIRouter
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ...providers.registry import get_provider
from ...models.responses import ApiResponse, DataSourcesData, Meta
from ...routing import get_router

router = APIRouter()


class ProviderOption(BaseModel):
    id: str
    name: str


class SourceProvidersData(BaseModel):
    data_source: str
    providers: List[ProviderOption]


@router.get(
    "/sources/{data_source}/providers",
    response_model=ApiResponse[SourceProvidersData],
)
async def get_source_providers(data_source: str):
    """
    Providers that can serve a data source, in routing order.

    The first entry is what a request without `provider` would try first.
    Any `id` here can be passed as `provider` to /history to pin a request
    to it; one not listed is refused rather than silently rerouted.
    """
    def collect() -> List[ProviderOption]:
        return [
            ProviderOption(id=name, name=get_provider(name).provider_name)
            for name in get_router().candidates(data_source)
        ]

    providers = await run_in_threadpool(collect)
    return ApiResponse(
        success=True,
        data=SourceProvidersData(data_source=data_source, providers=providers),
        meta=Meta(),
    )


@router.get("/sources", response_model=ApiResponse[DataSourcesData])
async def get_data_sources():
    """
    Get list of available data sources.

    Returns all supported data sources with their configurations,
    including required parameters, symbol format, and examples.
    """
    result = get_provider().get_data_sources()

    return ApiResponse(
        success=True,
        data=DataSourcesData(sources=result["data"]["sources"]),
        meta=Meta(),
    )
