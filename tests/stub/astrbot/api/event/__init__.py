class AstrMessageEvent:  # stub
    pass
from . import filter  # noqa: E402,F401


class MessageChain:  # stub
    def __init__(self, chain=None):
        self.chain = list(chain or [])

    def message(self, text):
        from astrbot.api.message_components import Plain
        self.chain.append(Plain(text))
        return self
