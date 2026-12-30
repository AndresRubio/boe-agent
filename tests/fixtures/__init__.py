"""Data captured from the real sources, and the scripts that capture it.

The folder is a package so that each module is imported once, by its full path. Loaded twice, the
natural person guard would be two modules free to diverge. So run a script as a module:

    uv run python -m tests.fixtures.capture_grant_populations capture <raw_dir>
"""
