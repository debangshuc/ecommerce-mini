"""Base schema for camelCase JSON bodies (specs/03 conventions)."""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """Serializes/accepts camelCase; internal Python stays snake_case."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)
