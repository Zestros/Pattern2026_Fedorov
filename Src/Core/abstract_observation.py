from abc import ABC, abstractmethod
from typing import Any


class abstract_observation(ABC):
    """Общий контракт подписчика на события источника."""

    @abstractmethod
    def handler(self, event: Any) -> None:
        """Обрабатывает событие наблюдаемого источника."""
        pass
