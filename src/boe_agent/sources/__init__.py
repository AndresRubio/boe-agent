"""What is specific to each source, `bdns` and `boe`: URLs, endpoints, parameter names and response shapes.

`network/` knows nothing about either, and nothing here handles HTTP: no retries, status codes or encodings.
A module takes a `Client`, asks it for a URL and reads the answer. See `docs/architecture.md`.
"""
