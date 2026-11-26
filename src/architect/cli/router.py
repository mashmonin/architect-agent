"""Роутер моделей (ADR 0002): команда -> цепочка моделей, переключение на fallback при ошибке."""
from architect.cli.llm import LLMError
from architect.cli.llm import chat as default_chat


def resolve_chain(cfg, command, override=None):
    """Цепочка моделей для команды: [основная, fallback1, fallback2, ...].

    --model (override) — явный выбор пользователя: используем только его, без fallback.
    """
    if override:
        return [override]
    route = cfg.routes.get(command)
    if route:
        return [route.model, *route.fallback]
    return [cfg.default_model]


class FallbackChat:
    """chat() с переходом по цепочке моделей. Подставляется в агента вместо llm.chat.

    Аргумент model из сигнатуры chat() игнорируется: модели берутся из цепочки.
    Переключение «липкое»: упавшую модель в этом запуске больше не пробуем.
    """

    def __init__(self, chain, notify=None, chat=default_chat):
        self.chain = list(chain)
        self.notify = notify or (lambda text: None)
        self.chat = chat
        self.index = 0  # текущая модель в цепочке

    @property
    def current(self):
        return self.chain[min(self.index, len(self.chain) - 1)]

    def __call__(self, model, messages, **kwargs):
        errors = []
        while self.index < len(self.chain):
            model = self.chain[self.index]
            try:
                return self.chat(model, messages, **kwargs)
            except LLMError as e:
                errors.append(f"{model}: {e}")
                self.index += 1
                if self.index < len(self.chain):
                    self.notify(f"⚠️ Модель {model} недоступна, переключаюсь на {self.chain[self.index]}")
        raise LLMError("Все модели в цепочке недоступны:\n" + "\n".join(errors))
