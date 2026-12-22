"""``Config.attributes`` keys the hosting ``env.py`` reads."""

#: Database URL that wins over ``Settings()``: the setup wizard's locked database, or
#: the one doctor was asked to check.
DATABASE_URL_ATTRIBUTE = "sm.database_url"

#: When true, ``env.py`` does not create missing database extensions. It changes
#: nothing else, so set it only for a command that does not write, such as ``check``.
READ_ONLY_ATTRIBUTE = "sm.read_only"
