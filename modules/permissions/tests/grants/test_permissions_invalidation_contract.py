"""Permissions exports its grant invalidation channels through its contracts (#1376)."""

from permissions.contracts import ROLE_GRANTS_CHANNEL, USER_GRANTS_CHANNEL
from permissions.grants import role_invalidation, source


def test_grant_channels_are_the_ones_the_producers_publish_on():
    assert USER_GRANTS_CHANNEL == source.CHANNEL
    assert ROLE_GRANTS_CHANNEL == role_invalidation.CHANNEL
    # Wire names are public: other repos subscribe to them, so changing one is breaking.
    assert (USER_GRANTS_CHANNEL, ROLE_GRANTS_CHANNEL) == (
        "permissions.user_grants",
        "permissions.role_grants",
    )
