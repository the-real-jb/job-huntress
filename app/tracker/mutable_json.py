from __future__ import annotations

import weakref
from collections.abc import Iterable
from typing import Any, SupportsIndex, cast

from sqlalchemy.ext.mutable import MutableDict, MutableList


class _NestedMutableContainer:
    _container_parent_ref: weakref.ReferenceType[_NestedMutableContainer] | None

    def _set_container_parent(self, parent: _NestedMutableContainer) -> None:
        self._container_parent_ref = weakref.ref(parent)

    def _notify_container_parent(self) -> None:
        if self._container_parent_ref is None:
            return
        parent = self._container_parent_ref()
        if parent is not None:
            parent.changed()

    def changed(self) -> None:
        raise NotImplementedError


class NestedMutableDict(MutableDict[str, Any], _NestedMutableContainer):
    """Mutable JSON mapping that propagates changes from nested containers."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._container_parent_ref = None
        values: dict[str, Any] = dict(*args, **kwargs)
        dict.__init__(self)
        for key, value in values.items():
            dict.__setitem__(self, key, _coerce_nested(value, parent=self))

    @classmethod
    def coerce(cls, key: str, value: Any) -> NestedMutableDict | None:
        if isinstance(value, cls):
            return value
        if isinstance(value, dict):
            return cls(value)
        return cast(NestedMutableDict | None, super().coerce(key, value))

    def __setitem__(self, key: str, value: Any) -> None:
        dict.__setitem__(self, key, _coerce_nested(value, parent=self))
        self.changed()

    def setdefault(self, key: str, value: Any = None) -> Any:
        if key in self:
            return self[key]
        self[key] = value
        return self[key]

    def update(self, *args: Any, **kwargs: Any) -> None:
        values: dict[str, Any] = dict(*args, **kwargs)
        for key, value in values.items():
            dict.__setitem__(self, key, _coerce_nested(value, parent=self))
        self.changed()

    def changed(self) -> None:
        MutableDict.changed(self)
        self._notify_container_parent()


class NestedMutableList(MutableList[Any], _NestedMutableContainer):
    """Mutable JSON list that propagates changes from nested containers."""

    def __init__(self, values: Iterable[Any] = ()) -> None:
        self._container_parent_ref = None
        list.__init__(self, (_coerce_nested(value, parent=self) for value in values))

    @classmethod
    def coerce(cls, key: str, value: Any) -> NestedMutableList | None:
        if isinstance(value, cls):
            return value
        if isinstance(value, list):
            return cls(value)
        return cast(NestedMutableList | None, super().coerce(key, value))

    def __setitem__(
        self,
        index: SupportsIndex | slice,
        value: Any | Iterable[Any],
    ) -> None:
        if isinstance(index, slice):
            values = cast(Iterable[Any], value)
            wrapped: Any = [_coerce_nested(item, parent=self) for item in values]
        else:
            wrapped = _coerce_nested(value, parent=self)
        list.__setitem__(self, index, wrapped)
        self.changed()

    def append(self, value: Any) -> None:
        list.append(self, _coerce_nested(value, parent=self))
        self.changed()

    def extend(self, values: Iterable[Any]) -> None:
        list.extend(self, (_coerce_nested(value, parent=self) for value in values))
        self.changed()

    def insert(self, index: SupportsIndex, value: Any) -> None:
        list.insert(self, index, _coerce_nested(value, parent=self))
        self.changed()

    def __iadd__(  # type: ignore[misc]
        self,
        values: Iterable[Any],
    ) -> NestedMutableList:
        self.extend(values)
        return self

    def changed(self) -> None:
        MutableList.changed(self)
        self._notify_container_parent()


def _coerce_nested(value: Any, *, parent: _NestedMutableContainer) -> Any:
    if isinstance(value, NestedMutableDict | NestedMutableList):
        value._set_container_parent(parent)
        return value
    if isinstance(value, dict):
        nested_dict = NestedMutableDict(value)
        nested_dict._set_container_parent(parent)
        return nested_dict
    if isinstance(value, list):
        nested_list = NestedMutableList(value)
        nested_list._set_container_parent(parent)
        return nested_list
    return value
