"""Los mocks de Pulumi para las pruebas de la demo en AWS: ninguna llamada sale a
AWS. `recursos` declara la pila una vez y devuelve lo registrado por
`(tipo, nombre)`, con sus entradas tal como Pulumi las pasa al proveedor."""

import sys
from pathlib import Path

import pulumi
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

AMI_FALSA = "ami-0prueba"
AMI_SECRETA = "ami-0marcada-secreta"


class Mocks(pulumi.runtime.Mocks):
    def __init__(self):
        self.registrados = []
        self.invocaciones = []

    def new_resource(self, args):
        self.registrados.append(args)
        estado = dict(args.inputs)
        # Lo que AWS daría de vuelta y las referencias entre recursos necesitan.
        estado.setdefault("name", args.name)
        estado.setdefault("arn", f"arn:prueba:{args.name}")
        if args.typ == "aws:s3/bucket:Bucket":
            estado.update(bucket="boe-demo-prueba", arn="arn:aws:s3:::boe-demo-prueba")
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


MOCKS = Mocks()
pulumi.runtime.set_mocks(MOCKS, preview=False)


@pytest.fixture(scope="session")
def ajustes(tmp_path_factory):
    import infra

    d = tmp_path_factory.mktemp("salida")
    (d / "boe-agent.bundle").write_bytes(b"bundle")
    (d / "boe_demo.dump").write_bytes(b"dump")
    return infra.Ajustes(
        tipo_instancia="m7i-flex.large", modelo=infra.MODELO, modelo_base=infra.MODELO_BASE,
        correo_avisos="avisos@example.org", limite_mensual_usd="10", revision="abc123",
        bundle=str(d / "boe-agent.bundle"), volcado=str(d / "boe_demo.dump"))


@pytest.fixture(scope="session")
def recursos(ajustes):
    import infra

    @pulumi.runtime.test
    def declarar():
        return pulumi.Output.all(*infra.crear(ajustes, "eu-west-1").values())

    declarar()
    return {(r.typ, r.name): r.inputs for r in MOCKS.registrados}
