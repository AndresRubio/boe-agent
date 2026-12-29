"""The Pulumi program of the state bucket: calls `state_bucket.create` and exports its name."""

import pulumi

import state_bucket

for name, value in state_bucket.create().items():
    pulumi.export(name, value)
