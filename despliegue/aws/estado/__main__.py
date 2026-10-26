"""El programa de Pulumi del bucket del estado (diseño 2026-10-13-demo-aws, DA-4): llama a
`bucket_estado.crear` y exporta el nombre del bucket."""

import pulumi

import bucket_estado

for nombre, valor in bucket_estado.crear().items():
    pulumi.export(nombre, valor)
