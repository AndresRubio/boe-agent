"""Un reloj que sólo avanza cuando la prueba se lo dice."""


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t
