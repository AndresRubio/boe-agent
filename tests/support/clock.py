"""A clock that only advances when the test says so."""


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t
