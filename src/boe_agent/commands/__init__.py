"""The `python -m` entry points, one per module. `docs/commands.md` lists them.

They read `sys.argv` by hand, with no command-line framework. This layer sits above the whole
stack and nothing below imports it, so it alone opens the connection, applies the pending
migrations, orders the batches and prints.
"""
