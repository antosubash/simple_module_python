"""Tenants exports its invalidation channels through its contracts (#1376)."""

from tenants.contracts import HOSTS_CHANNEL, MEMBERSHIP_CHANNEL
from tenants.core import constants


def test_tenant_channels_are_the_ones_the_resolvers_publish_on():
    assert MEMBERSHIP_CHANNEL == constants.INVALIDATION_CHANNEL
    assert HOSTS_CHANNEL == constants.HOSTS_INVALIDATION_CHANNEL
    # Wire names are public: other repos subscribe to them, so changing one is breaking.
    assert (MEMBERSHIP_CHANNEL, HOSTS_CHANNEL) == ("tenants.membership", "tenants.hosts")
