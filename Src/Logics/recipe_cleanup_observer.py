from Src.Core.abstract_observation import abstract_observation
from Src.Dtos.recipe_cleanup_request import recipe_cleanup_change, recipe_cleanup_request
from Src.Models.item_model import item_model


class recipe_cleanup_observer(abstract_observation):
    """Готовит составы карт после исключения номенклатуры."""

    def handler(self, event: object) -> None:
        """Готовит копии карт по запросу на очистку."""
        if not isinstance(event, recipe_cleanup_request):
            return
        for recipe in event.recipes:
            original = recipe.ingredients
            remaining = tuple(
                row for row in original
                if not isinstance(row.item, item_model) or row.item.unique_code != event.item_code
            )
            removed_rows = len(original) - len(remaining)
            if removed_rows:
                event.changes.append(recipe_cleanup_change(
                    recipe=recipe,
                    candidate=recipe.updated_copy({"ingredients": remaining}),
                    removed_rows=removed_rows,
                ))
