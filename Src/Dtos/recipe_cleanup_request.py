from dataclasses import dataclass, field

from Src.Models.recipe_model import recipe_model


@dataclass(frozen=True)
class recipe_cleanup_change:
    """Хранит карту, её подготовленное состояние и число удаляемых строк."""

    recipe: recipe_model
    candidate: recipe_model
    removed_rows: int


@dataclass
class recipe_cleanup_request:
    """Передаёт подписчику карты и собирает подготовленные изменения."""

    item_code: str
    recipes: tuple[recipe_model, ...]
    changes: list[recipe_cleanup_change] = field(default_factory=list)
