"""Los mocks de Pulumi para las pruebas de la demo en AWS: ninguna llamada sale a
AWS. `recursos` declara la pila una vez y devuelve lo registrado por
`(tipo, nombre)`, con sus entradas tal como Pulumi las pasa al proveedor;
`recursos_estado`, lo mismo para la del bucket del estado (`estado/`); `salidas`, las
salidas de `infra.crear` ya resueltas; `MOCKS.dependencias`, de qué recursos depende cada
uno (por URN)."""

import sys
from pathlib import Path

import pulumi
import pytest
from pulumi.runtime.mocks import MockMonitor

AQUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(AQUI / "estado"))

AMI_FALSA = "ami-0prueba"
AMI_SECRETA = "ami-0marcada-secreta"
#: La clave que RDS gestiona para el administrador, como la daría al crear la base.
SECRETO_FALSO = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:rds!db-prueba"


class Mocks(pulumi.runtime.Mocks):
    def __init__(self):
        self.registrados = []
        self.invocaciones = []
        #: Por `(tipo, nombre)`, las opciones `protect` y `retainOnDelete` que llegan al motor.
        self.opciones = {}
        #: Por `(tipo, nombre)`, las URN de los recursos de los que depende.
        self.dependencias = {}

    def new_resource(self, args):
        self.registrados.append(args)
        estado = dict(args.inputs)
        # Lo que AWS daría de vuelta y las referencias entre recursos necesitan.
        estado.setdefault("name", args.name)
        estado.setdefault("arn", f"arn:prueba:{args.name}")
        if args.typ == "aws:s3/bucket:Bucket":
            # El nombre que pide la pila o, con `bucket_prefix`, uno de prueba.
            estado.setdefault("bucket", "boe-demo-prueba")
            estado["arn"] = f"arn:aws:s3:::{estado['bucket']}"
        if args.typ == "aws:rds/instance:Instance":
            # Lo que RDS da al crearla: el identificador, su nombre en DNS y la clave que gestiona.
            estado.setdefault("identifier", "base-prueba")
            estado.setdefault("address", "base-prueba.abc.eu-west-1.rds.amazonaws.com")
            estado.setdefault("masterUserSecrets", [{"secretArn": SECRETO_FALSO}])
        if args.typ == "aws:cloudwatch/logGroup:LogGroup":
            # Como lo da el proveedor: sin el `:*` que añade la API (diseño
            # 2026-10-29-registro-cloudwatch §1.4).
            estado["arn"] = f"arn:aws:logs:eu-west-1:123456789012:log-group:{estado['name']}"
        return f"{args.name}-id", estado

    def call(self, args):
        # Un dict y no (dict, None): pulumi 3.268 itera el segundo elemento sin mirar si es None.
        self.invocaciones.append(args)
        if args.token == "aws:ssm/getParameter:getParameter":
            # `value` distinto de `insecureValue` para que se vea cuál de los dos lee la pila.
            return {"id": args.args["name"], "name": args.args["name"], "value": AMI_SECRETA,
                    "insecureValue": AMI_FALSA, "type": "String", "arn": "arn:prueba",
                    "version": 1, "withDecryption": True}
        return {}


class Monitor(MockMonitor):
    """El monitor de los mocks, que además apunta las opciones que `new_resource` no recibe."""

    def RegisterResource(self, request):
        self.mocks.opciones[(request.type, request.name)] = {
            "protect": request.protect, "retainOnDelete": request.retainOnDelete}
        self.mocks.dependencias[(request.type, request.name)] = list(request.dependencies)
        return super().RegisterResource(request)


MOCKS = Mocks()
pulumi.runtime.set_mocks(MOCKS, preview=False, monitor=Monitor(MOCKS))


def declarar(crear) -> tuple[dict, dict]:
    """Llama a `crear` con los mocks, espera sus salidas y devuelve lo que registró, y sólo
    eso, por `(tipo, nombre)`, junto con las salidas ya resueltas: las dos pilas comparten
    los mocks."""
    antes = len(MOCKS.registrados)
    resueltas: dict = {}

    @pulumi.runtime.test
    def esperar():
        return pulumi.Output.all(**crear()).apply(resueltas.update)

    esperar()
    return {(r.typ, r.name): r.inputs for r in MOCKS.registrados[antes:]}, resueltas


@pytest.fixture(scope="session")
def ajustes(tmp_path_factory):
    import infra

    d = tmp_path_factory.mktemp("salida")
    (d / "boe-agent.bundle").write_bytes(b"bundle")
    (d / "boe_demo.dump").write_bytes(b"dump")
    return infra.Ajustes(
        tipo_instancia="m7i-flex.large", modelo=infra.MODELO, modelo_base=infra.MODELO_BASE,
        correo_avisos="avisos@example.org", limite_mensual_usd="10", revision="abc123",
        bundle=str(d / "boe-agent.bundle"), volcado=str(d / "boe_demo.dump"),
        zona="eu-west-1a")


@pytest.fixture(scope="session")
def declarada(ajustes):
    import infra

    return declarar(lambda: infra.crear(ajustes, "eu-west-1"))


@pytest.fixture(scope="session")
def recursos(declarada):
    return declarada[0]


@pytest.fixture(scope="session")
def salidas(declarada):
    return declarada[1]


@pytest.fixture(scope="session")
def recursos_estado():
    import bucket_estado

    return declarar(bucket_estado.crear)[0]
