"""Positive acknowledgements are mandatory even if a USB helper exits with code zero."""
from dataclasses import dataclass, field


@dataclass
class Receipt:
    expected: tuple[str, ...]
    confirmed: list[str] = field(default_factory=list)
    current: str = ""
    completed: bool = False
    error: str = ""

    def __post_init__(self):
        if not self.expected or len(set(self.expected)) != len(self.expected):
            raise ValueError("В плане нет разделов или есть повторяющиеся имена.")

    def reject(self, reason):
        self.error = self.error or reason or "Нет подтверждения записи."
        self.completed = False

    def begin(self, name):
        n = len(self.confirmed)
        if self.completed or self.current or n >= len(self.expected) or self.expected[n] != name:
            self.reject(f"Непредвиденный порядок записи разделов. Получен {name}.")
            return False
        self.current = name
        return True

    def acknowledge(self, name):
        if not name or name != self.current or self.completed:
            self.reject(f"Неожиданное подтверждение для {name}.")
            return False
        self.confirmed.append(name)
        self.current = ""
        return True

    def finish(self, count):
        if (self.completed or self.current or type(count) is not int or count != len(self.expected)
                or tuple(self.confirmed) != self.expected):
            self.reject("Модуль завершил работу без всех подтверждений.")
        self.completed = not self.error

    def result(self, code, normal, stopped=False):
        if stopped:
            self.reject("Операция остановлена пользователем.")
        if not normal or code != 0:
            self.reject(f"Модуль завершил работу с кодом {code}.")
        if not self.completed:
            self.reject("Нет итогового подтверждения от модуля прошивки.")
        n = len(self.confirmed)
        ok = not self.error and self.completed
        message = f"Подтверждено {n} из {len(self.expected)}."
        if self.current:
            message += f" Нет подтверждения для {self.current}."
        if self.error:
            message += "\n" + self.error
        return ok, message
