class Context:
    pass


class Star:
    def __init__(self, context, config=None):
        self.context = context


class StarTools:
    @staticmethod
    def get_data_dir(name):
        raise RuntimeError("patch me in tests")
