from threading import RLock
from collections.abc import Iterable, Callable
from contextlib import ExitStack
from Src.Core.abstract_entity_repository import abstract_entity_repository, validate_entity_type
from Src.Core.abstract_event_source import abstract_event_source
from Src.Core.entity_model import entity_model
from Src.Core.entity_conflict_exception import entity_conflict_exception
from Src.Core.event_phase import event_phase
from Src.Core.exception import arguments_exception
from Src.Core.log_subsystem import log_subsystem
from Src.Core.validator import validator
from Src.Dtos.operation_event_dto import operation_event_dto
from Src.Dtos.recipe_cleanup_request import recipe_cleanup_change, recipe_cleanup_request
from Src.Logics.reference_graph import reference_graph
from Src.Logics.entity_state import entity_state
from Src.Models.item_model import item_model
from Src.Models.recipe_model import recipe_model
from Src.Models.transaction_model import transaction_model


class storage_repository(abstract_entity_repository, abstract_event_source):
    """Хранит объекты по коду и атомарно регистрирует граф их зависимостей."""
    def __init__(self) -> None:
        """Создаёт независимый каталог, граф ссылок и общую блокировку операций."""
        super().__init__()
        self.__models = {}
        self.__graph = reference_graph()
        self.__lock = RLock()

    def list(self, entity_type: type[entity_model]) -> tuple[entity_model, ...]:
        """Возвращает снимок состава коллекции в порядке регистрации."""
        validate_entity_type(entity_type)
        with self.__lock:
            return tuple(model for model in self.__models.values() if isinstance(model, entity_type))

    def find(self, entity_type: type[entity_model], code: str) -> entity_model | None:
        """Находит зарегистрированный объект по типу и коду."""
        validate_entity_type(entity_type)
        validator.validate(code, str, field="code")
        with self.__lock:
            model = self.__models.get(code.strip())
            return model if isinstance(model, entity_type) else None

    def add(self, entity_type: type[entity_model], value: entity_model) -> None:
        """Регистрирует сущность, используя те же проверки, что и загрузка коллекций."""
        validate_entity_type(entity_type)
        validator.validate(value, entity_type)
        self.register_models((value,))

    def find_references(self, entity_type: type[entity_model], code: str) -> tuple[entity_model, ...]:
        """Находит владельцев входящих ссылок, включая строки и характеристики массы."""
        with self.__lock:
            model = self.find(entity_type, code)
            if model is None:
                return ()
            return tuple(self.__models[owner] for owner in self.__graph.owners(model.unique_code))

    def delete(self, entity_type: type[entity_model], code: str) -> bool:
        """Удаляет сущность, очищая допустимые ссылки из составов карт."""
        with self.__lock:
            model = self.find(entity_type, code)
            if model is None:
                return False
            model_code = model.unique_code
            targets = self.__graph.targets(model)
            references = self.find_references(entity_type, code)
            changes = self.__cleanup_recipe_references(model, references) if references else ()
            self.__graph.remove(model_code, targets)
            del self.__models[model_code]
            model._set_registered(False)

            events = [
                operation_event_dto(
                    subsystem=log_subsystem.CRUD, operation="recipe_ingredients_removed", phase=event_phase.COMPLETED,
                    entity_type="recipe", entity_code=change.recipe.unique_code,
                    details={"item_code": model_code, "removed_rows": change.removed_rows},
                )
                for change in changes
            ]
        for event in events:
            self._notify(event)
        return True

    def __cleanup_recipe_references(
        self, model: entity_model, references: tuple[entity_model, ...],
    ) -> tuple[recipe_cleanup_change, ...]:
        """Применяет подготовленные составы после проверки всех входящих ссылок."""
        recipes = tuple(owner for owner in references if isinstance(owner, recipe_model))
        if not isinstance(model, item_model) or len(recipes) != len(references):
            raise entity_conflict_exception("code", "На сущность ссылаются другие сущности")

        try:
            request = recipe_cleanup_request(model.unique_code, recipes)
            self._notify(request)
            changes = tuple(request.changes)
            prepared_recipes = {id(change.recipe) for change in changes}
            if len(changes) != len(recipes) or prepared_recipes != {id(recipe) for recipe in recipes}:
                raise arguments_exception("ingredients", "В картах остались ссылки на номенклатуру")

            with ExitStack() as staged:
                outgoing = {}
                for change in changes:
                    old_targets = self.__graph.targets(change.recipe)
                    new_targets = self.__graph.validate_targets(
                        self.__models, {}, change.candidate, original=change.recipe,
                    )
                    if model.unique_code in new_targets:
                        raise arguments_exception("ingredients", "В картах остались ссылки на номенклатуру")
                    staged.enter_context(entity_state.apply(change.recipe, change.candidate))
                    outgoing[change.recipe.unique_code] = (old_targets, new_targets)

                for change in changes:
                    self.__graph.validate_affected(self.__models, change.recipe.unique_code, change.recipe)
        except arguments_exception as error:
            raise entity_conflict_exception("code", f"Удаление нарушает состав рецепта. {error}") from error

        for recipe_code, (old_targets, new_targets) in outgoing.items():
            self.__graph.remove(recipe_code, old_targets - new_targets)
            self.__graph.add(recipe_code, new_targets - old_targets)
        return changes

    def update(
        self, entity_type: type[entity_model], code: str, fields: dict[str, object],
    ) -> entity_model | None:
        """Проверяет частичное изменение и сохраняет идентичность существующей модели."""
        return self.change(entity_type, code, lambda model: model.updated_copy(fields))

    def change(
        self, entity_type: type[entity_model], code: str,
        prepare: Callable[[entity_model], entity_model],
    ) -> entity_model | None:
        """Атомарно принимает подготовленное состояние без словаря полей и рефлексии сборки."""
        with self.__lock:
            model = self.find(entity_type, code)
            if model is None:
                return None
            candidate = prepare(model)
            if type(candidate) is not type(model) or candidate.is_registered:
                raise arguments_exception("candidate", "Ожидается новый экземпляр того же типа")
            old_code = model.unique_code
            new_code = candidate.unique_code
            if new_code != old_code:
                if self.find_references(entity_type, old_code):
                    raise entity_conflict_exception("unique_code", "На сущность ссылаются другие сущности")
                if new_code in self.__models:
                    raise entity_conflict_exception("unique_code", "Объект с таким кодом уже существует")

            pending = {new_code: candidate}
            self.__collect_dependencies(pending, original=model)
            del pending[new_code]
            new_targets = self.__graph.validate_targets(self.__models, pending, candidate, original=model)
            for value in pending.values():
                self.__graph.validate_targets(self.__models, pending, value)
            old_targets = self.__graph.targets(model)
            with entity_state.apply(model, candidate):
                self.__graph.validate_affected(self.__models, old_code, model)
                for value in pending.values():
                    value.validate_state()
                outgoing = {code: self.__graph.targets(value) for code, value in pending.items()}

            self.__publish(pending, outgoing)

            self.__graph.remove(old_code, old_targets)
            if new_code != old_code:
                del self.__models[old_code]
                self.__models[new_code] = model
            self.__graph.add(new_code, new_targets)
            return model

    def register_models(self, values: Iterable[entity_model]) -> None:
        """Регистрирует корни и ещё не сохранённые зависимости единым пакетом."""
        with self.__lock:
            pending: dict[str, entity_model] = {}
            for value in values:
                validator.validate(value, entity_model)
                self.__stage(pending, value)

            self.__collect_dependencies(pending)
            outgoing = {}
            for code, value in pending.items():
                outgoing[code] = self.__graph.validate_targets(self.__models, pending, value)
                value.validate_state()
            self.__publish(pending, outgoing)

            if not self._has_subscribers():
                return
            events = [
                operation_event_dto(
                    subsystem=log_subsystem.STORAGE, operation="movement_recorded", phase=event_phase.COMPLETED,
                    entity_type="transaction", entity_code=movement.unique_code,
                    details={
                        "warehouse_code": movement.warehouse.unique_code,
                        "item_code": movement.item.unique_code,
                        "unit_code": movement.unit.unique_code,
                        "quantity": movement.quantity,
                    },
                )
                for movement in pending.values()
                if isinstance(movement, transaction_model)
            ]
        for event in events:
            self._notify(event)

    def __collect_dependencies(self, pending: dict, original: entity_model | None = None) -> None:
        """Обходит каждый новый объект один раз, переиспользуя сохранённые зависимости."""
        queue = list(pending.values())
        while queue:
            owner = queue.pop()
            for field, target in self.__graph.references(owner):
                validator.validate(target, entity_model, field=field)
                if target is original:
                    continue
                known = pending.get(target.unique_code) or self.__models.get(target.unique_code)
                if known is target:
                    continue
                if known is not None:
                    raise entity_conflict_exception(field, "Разные объекты имеют одинаковый код")
                self.__stage(pending, target)
                queue.append(target)

    def __publish(self, pending: dict, outgoing: dict) -> None:
        """Публикует проверенные объекты и связи под общей блокировкой репозитория."""
        self.__models.update(pending)
        for code, value in pending.items():
            self.__graph.add(code, outgoing[code])
            value._set_registered(True)

    def __stage(self, pending: dict[str, entity_model], value: entity_model) -> None:
        """Отклоняет повторную регистрацию и конфликт кода между типами."""
        code = value.unique_code
        if code in pending or code in self.__models:
            raise entity_conflict_exception("unique_code", "Объект с таким кодом уже существует")
        if value.is_registered:
            raise entity_conflict_exception("value", "Сущность уже зарегистрирована в другом хранилище")
        pending[code] = value
