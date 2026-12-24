"""R38 Stage A replay corpus.

A package so pytest imports these modules as ``r38.*``. Without it, tests/r38/conftest.py
would be imported as the top-level module ``conftest`` and break ``from conftest import
remote_path`` in tests/test_campaign.py and four other modules.
"""
