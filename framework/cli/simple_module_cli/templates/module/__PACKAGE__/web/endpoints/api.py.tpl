"""REST API endpoints for {{MODULE_NAME}} — mounted under ``/api/{{MODULE_SLUG}}``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from simple_module_hosting.auth.permissions import RequiresPermission
{{TENANCY_IMPORT}}
from {{PACKAGE_NAME}}.contracts.schemas import (
    {{SINGULAR_CLASS}}Create,
    {{SINGULAR_CLASS}}Out,
    {{SINGULAR_CLASS}}Update,
)
from {{PACKAGE_NAME}}.core.constants import (
    NOT_FOUND_DETAIL,
    Permissions,
)
from {{PACKAGE_NAME}}.web.deps import get_{{SINGULAR}}_service
from {{PACKAGE_NAME}}.web.service import {{SINGULAR_CLASS}}Service

router = APIRouter({{ROUTER_DEPENDENCIES}})


@router.get(
    "/",
    response_model=list[{{SINGULAR_CLASS}}Out],
    dependencies=[Depends(RequiresPermission(Permissions.VIEW))],
)
async def list_items(
    service: {{SINGULAR_CLASS}}Service = Depends(get_{{SINGULAR}}_service),
) -> list[{{SINGULAR_CLASS}}Out]:
    return await service.get_all()


@router.get(
    "/{item_id}",
    response_model={{SINGULAR_CLASS}}Out,
    dependencies=[Depends(RequiresPermission(Permissions.VIEW))],
)
async def get_item(
    item_id: int,
    service: {{SINGULAR_CLASS}}Service = Depends(get_{{SINGULAR}}_service),
) -> {{SINGULAR_CLASS}}Out:
    result = await service.get_by_id(item_id)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


@router.post(
    "/",
    response_model={{SINGULAR_CLASS}}Out,
    status_code=201,
    dependencies=[Depends(RequiresPermission(Permissions.CREATE))],
)
async def create_item(
    data: {{SINGULAR_CLASS}}Create,
    service: {{SINGULAR_CLASS}}Service = Depends(get_{{SINGULAR}}_service),
) -> {{SINGULAR_CLASS}}Out:
    return await service.create(data)


@router.put(
    "/{item_id}",
    response_model={{SINGULAR_CLASS}}Out,
    dependencies=[Depends(RequiresPermission(Permissions.EDIT))],
)
async def update_item(
    item_id: int,
    data: {{SINGULAR_CLASS}}Update,
    service: {{SINGULAR_CLASS}}Service = Depends(get_{{SINGULAR}}_service),
) -> {{SINGULAR_CLASS}}Out:
    result = await service.update(item_id, data)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


@router.delete(
    "/{item_id}",
    status_code=204,
    dependencies=[Depends(RequiresPermission(Permissions.DELETE))],
)
async def delete_item(
    item_id: int,
    service: {{SINGULAR_CLASS}}Service = Depends(get_{{SINGULAR}}_service),
) -> None:
    if not await service.delete(item_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
