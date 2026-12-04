import os

# Tests never look online for a newer toolkit version (tests/test_newversion.py tests that part on its own).
os.environ.setdefault("CEHBIO_NO_UPDATE_CHECK", "1")
