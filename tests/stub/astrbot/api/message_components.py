class Plain:
    def __init__(self, text=""):
        self.text = text


class Record:
    def __init__(self, file="", text=""):
        self.file, self.text = file, text


class Image:
    def __init__(self, file=""):
        self.file = file
