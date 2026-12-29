import logging

# Unconfigured, log events go nowhere, not even to `logging`'s last-resort handler, which would write the warnings
# to stderr. Only a command's `__main__` block routes them.
logging.getLogger(__name__).addHandler(logging.NullHandler())
