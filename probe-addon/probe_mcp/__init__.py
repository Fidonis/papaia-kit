"""Probe add-on of the papaia kit: a small MCP server that proves the integration contract.

The server serves the entries of its own manifest (``papaia-app.yaml``): the
tool server ``probe.notes`` (read, write and delete a note, the standard
operations, the event ``probe.note.deleted``) and the personal-area interface
``probe.me`` (one personal setting, export and erasure of the person's data).
Every request runs the kit check chain; every write and delete writes one
``papaia.audit/1`` row through the kit audit writer in the same transaction as
its effect.
"""

__version__ = "0.1.0"
