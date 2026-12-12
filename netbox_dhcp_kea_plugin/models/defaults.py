"""Field defaults read from the plugin's ``model_defaults`` setting.

Migrations refer to these functions as ``netbox_dhcp_kea_plugin.models.<name>``,
so the package keeps exporting them."""


def get_model_default(model_name, field_name, fallback=None):
    """Return a default value from plugin config ``model_defaults.<Model>.<field>``."""
    from netbox.plugins.utils import get_plugin_config

    model_defaults = get_plugin_config("netbox_dhcp_kea_plugin", "model_defaults") or {}
    return model_defaults.get(model_name, {}).get(field_name, fallback)


def get_default_reservations_global():
    return get_model_default("Subnet", "reservations_global", False)


def get_default_reservations_in_subnet():
    return get_model_default("Subnet", "reservations_in_subnet", True)


def get_default_reservations_out_of_pool():
    return get_model_default("Subnet", "reservations_out_of_pool", True)


def get_default_reservations_only():
    return get_model_default("Subnet", "reservations_only", False)


def get_default_server_valid_lifetime():
    return get_model_default("DHCPServer", "valid_lifetime", 3600)


def get_default_server_max_valid_lifetime():
    return get_model_default("DHCPServer", "max_valid_lifetime", 7200)


def get_default_decline_probation_period():
    """Default probation window for new servers.

    None means the key is omitted and KEA applies its own 86400 — a full day per
    declined address. A deployment that wants something shorter everywhere sets
    it here rather than on each server.
    """
    return get_model_default("DHCPServer", "decline_probation_period", None)


def get_default_valid_lifetime():
    return get_model_default("Subnet", "valid_lifetime", 3600)


def get_default_max_lifetime():
    return get_model_default("Subnet", "max_lifetime", 7200)


def get_default_secret_backend():
    """The secret backend of a new TSIG key: the ``ddns_secret_backend`` setting."""
    from netbox.plugins.utils import get_plugin_config

    return get_plugin_config("netbox_dhcp_kea_plugin", "ddns_secret_backend") or "plaintext"
