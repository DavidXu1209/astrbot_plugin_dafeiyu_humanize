import enum


class EventMessageType(enum.Enum):
    PRIVATE_MESSAGE = 1
    GROUP_MESSAGE = 2
    ALL = 3


def _deco(*a, **k):
    return lambda f: f


event_message_type = on_llm_request = on_llm_response = on_decorating_result = after_message_sent = _deco
