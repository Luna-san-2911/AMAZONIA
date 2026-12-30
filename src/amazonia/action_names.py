"""The approved action names: a leaf module, so the Home specs need no handler imports.

The names are the folder names of `action_defs`, found without importing the folders and
sorted, because `action_schema.action` lists them as an enum and the specs are an Egin
binding input that must be identical in every process. action_registry checks that the
folders it validates carry exactly these names.

Adding, removing or renaming an action changes the Home specs, so it is binding-breaking:
freeze the previous specs in agent/previous/ and add a row to home_migration.DEFINITIONS,
or every saved Home chat is refused.
"""
from .action_defs.definition import folder_names

ACTION_NAMES = folder_names()
