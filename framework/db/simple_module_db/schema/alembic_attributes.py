"""``Config.attributes`` keys the hosting ``env.py`` reads. No imports: boot loads this."""

#: Database URL that wins over ``Settings()``: the setup wizard's locked database, or
#: the one doctor was asked to check.
DATABASE_URL_ATTRIBUTE = "sm.database_url"

#: When true, ``env.py`` leaves the database untouched (no ``CREATE EXTENSION``).
READ_ONLY_ATTRIBUTE = "sm.read_only"
