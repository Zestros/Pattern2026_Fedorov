from abc import ABC
from threading import Lock
from weakref import WeakValueDictionary

from Src.Core.abstract_observation import abstract_observation
from Src.Dtos.operation_event_dto import operation_event_dto


class abstract_event_source(ABC):
    """Хранит слабые ссылки на подписчиков и рассылает события источника."""

    def __init__(self) -> None:
        """Создаёт независимый набор подписок в порядке регистрации."""
        self.__subscribers: WeakValueDictionary[int, abstract_observation] = WeakValueDictionary()
        self.__subscriptions_lock = Lock()

    def subscribe(self, subscriber: abstract_observation) -> None:
        """Регистрирует экземпляр подписчика без повторной подписки."""
        with self.__subscriptions_lock:
            self.__subscribers[id(subscriber)] = subscriber

    def unsubscribe(self, subscriber: abstract_observation) -> None:
        """Удаляет подписку переданного экземпляра."""
        with self.__subscriptions_lock:
            self.__subscribers.pop(id(subscriber), None)

    def _has_subscribers(self) -> bool:
        """Проверяет, есть ли действующие подписки перед подготовкой события."""
        with self.__subscriptions_lock:
            return bool(self.__subscribers)

    def _notify(self, event: operation_event_dto) -> None:
        """Вызывает подписчиков по снимку списка, освободив блокировку подписок."""
        with self.__subscriptions_lock:
            subscribers = tuple(self.__subscribers.values())
        for subscriber in subscribers:
            subscriber.handler(event)
