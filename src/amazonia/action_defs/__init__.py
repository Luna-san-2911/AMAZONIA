"""One folder per approved action: its effect class, contract, preflight check and handler.

`action_registry` discovers the folders and `action_names` lists them without importing
them. Adding an action means adding a folder here (see definition.ActionDef) and
regenerating docs/ACTIONS.md and the frozen Home specs.
"""
