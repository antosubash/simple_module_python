"""Users exports the session-revocation channel through its contracts (#1376)."""

from users.accounts import session_revocation
from users.contracts import SESSION_VERSION_CHANNEL


def test_session_version_channel_is_the_one_revocation_publishes_on():
    assert SESSION_VERSION_CHANNEL == session_revocation.CHANNEL
    # The wire name is public: other repos subscribe to it, so changing it is breaking.
    assert SESSION_VERSION_CHANNEL == "users.session_version"
