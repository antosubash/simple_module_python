"""SQLModel tables for the {{MODULE_NAME}} module."""

from simple_module_db.models.base import create_module_base
from simple_module_db.models.mixins import {{MIXIN_IMPORTS}}
from sqlmodel import Field

from {{PACKAGE_NAME}}.core.constants import (
    DESCRIPTION_MAX_LENGTH,
    NAME_MAX_LENGTH,
    TABLE_{{SINGULAR_UPPER}},
)

Base = create_module_base("{{PACKAGE_NAME}}")


class {{SINGULAR_CLASS}}(Base, {{MODEL_MIXINS}}, table=True):  # ty: ignore[unsupported-base]
    """A {{SINGULAR}} entity."""

    __tablename__ = TABLE_{{SINGULAR_UPPER}}

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    is_active: bool = Field(default=True)
