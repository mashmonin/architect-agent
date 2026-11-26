"""Роутер моделей (ADR 0002): команда -> цепочка моделей, переключение на fallback при ошибке."""
import os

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


def call_kwargs(model, settings, environ):
    """Параметры вызова модели из её настроек (адрес, сертификаты, таймаут, ключ из окружения).

    Общая для FallbackChat и `architect doctor --ping`: проверка идёт с теми же настройками, что и реальный запуск.
    Если именованной переменной с ключом нет — LLMError с её именем (значение не раскрывается).
    """
    kw = {}
    if settings.api_base:
        kw["api_base"] = settings.api_base
    if settings.ca_bundle:
        kw["ca_bundle"] = settings.ca_bundle
    if settings.timeout:
        kw["timeout"] = settings.timeout
    if settings.api_key_env:
        value = environ.get(settings.api_key_env)
        if not value:
            raise LLMError(f"не задана переменная окружения {settings.api_key_env} с ключом для модели {model}. "
                           "Задайте её в окружении или в файле .env (образец — .env.example)")
        kw["api_key"] = value
    return kw


class FallbackChat:
    """chat() с переходом по цепочке моделей. Подставляется в агента вместо llm.chat.

    Аргумент model из сигнатуры chat() игнорируется: модели берутся из цепочки.
    Переключение «липкое»: упавшую модель в этом запуске больше не пробуем.
    settings_for(модель) -> ModelSettings: настройки у каждой модели свои (адрес, сертификаты, ключ из окружения),
    поэтому адрес одного провайдера не может попасть к другому (ADR 0013).
    """

    def __init__(self, chain, notify=None, chat=default_chat, settings_for=None, environ=None):
        self.chain = list(chain)
        self.notify = notify or (lambda text: None)
        self.chat = chat
        self.settings_for = settings_for
        self.environ = os.environ if environ is None else environ
        self.index = 0  # текущая модель в цепочке

    def _call_kwargs(self, model, kwargs):
        kw = dict(kwargs)
        if self.settings_for is not None:
            kw.update(call_kwargs(model, self.settings_for(model), self.environ))
        return kw

    @property
    def current(self):
        return self.chain[min(self.index, len(self.chain) - 1)]

    def __call__(self, model, messages, **kwargs):
        errors = []
        while self.index < len(self.chain):
            model = self.chain[self.index]
            try:
                return self.chat(model, messages, **self._call_kwargs(model, kwargs))
            except LLMError as e:
                errors.append(f"{model}: {e}")
                self.index += 1
                if self.index < len(self.chain):
                    reason = str(e).splitlines()[0]
                    if len(reason) > 140:  # режем по границе слова, чтобы не обрывать на середине
                        reason = reason[:139].rsplit(" ", 1)[0] + "…"
                    self.notify(f"⚠️ Модель {model} недоступна ({reason}), переключаюсь на {self.chain[self.index]}")
        raise LLMError("Все модели в цепочке недоступны:\n" + "\n".join(errors))
