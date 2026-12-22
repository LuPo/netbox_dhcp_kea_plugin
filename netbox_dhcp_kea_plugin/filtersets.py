import django_filters
from dcim.choices import DeviceStatusChoices
from dcim.models import Manufacturer
from django.db.models import Q
from ipam.models import IPAddress
from netbox.filtersets import NetBoxModelFilterSet
from netbox.plugins.utils import get_plugin_config
from utilities.filtersets import register_filterset

from .models import (
    ClientClass,
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DDNSServerOverride,
    DHCPHARelationship,
    DHCPServer,
    Hook,
    HookGroup,
    OptionData,
    OptionDefinition,
    ReservationProfile,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    SubnetPool,
    TSIGKey,
    VendorOptionSpace,
)


def next_server_address_filter():
    """The client classes or subnets whose next server is one of these IPAM addresses."""
    return django_filters.ModelMultipleChoiceFilter(
        field_name="next_server_address",
        queryset=IPAddress.objects.all(),
        label="Next server (IPAM)",
    )


@register_filterset
class DHCPServerFilterSet(NetBoxModelFilterSet):
    status = django_filters.MultipleChoiceFilter(choices=DeviceStatusChoices, label="Status")
    ha_relationship = django_filters.ModelChoiceFilter(
        queryset=DHCPHARelationship.objects.all(), label="HA Relationship"
    )
    ha_role = django_filters.ChoiceFilter(choices=DHCPServer.HA_ROLE_CHOICES, label="HA Role")
    ha_auto_failover = django_filters.BooleanFilter(label="HA Auto Failover")
    reservations_global = django_filters.BooleanFilter(label="Reservations Global")
    reservations_in_subnet = django_filters.BooleanFilter(label="Reservations In-Subnet")
    reservations_out_of_pool = django_filters.BooleanFilter(label="Reservations Out-of-Pool")
    ctrl_socket_type = django_filters.ChoiceFilter(
        choices=DHCPServer.CTRL_SOCKET_TYPE_CHOICES, label="Control Socket Type"
    )
    next_server_address_id = next_server_address_filter()
    stork_agent_group = django_filters.ModelChoiceFilter(
        queryset=StorkAgentGroup.objects.all(), label="Stork Agent Group"
    )
    d2_daemon = django_filters.ModelChoiceFilter(queryset=D2Daemon.objects.all(), label="D2 Daemon")
    ddns_policy = django_filters.ModelChoiceFilter(queryset=DDNSPolicy.objects.all(), label="DDNS Policy")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            if "stork_agent_group" in self.filters:
                del self.filters["stork_agent_group"]
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for fname in ("d2_daemon", "ddns_policy"):
                if fname in self.filters:
                    del self.filters[fname]

    class Meta:
        model = DHCPServer
        fields = [
            "id",
            "name",
            "kea_version",
            "status",
            "ha_relationship",
            "ha_role",
            "ha_auto_failover",
            "pki_fqdn",
            "stork_agent_group",
            "ctrl_socket_type",
            "d2_daemon",
            "ddns_policy",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "allocator",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class VendorOptionSpaceFilterSet(NetBoxModelFilterSet):
    manufacturer = django_filters.ModelChoiceFilter(queryset=Manufacturer.objects.all(), label="Manufacturer")

    class Meta:
        model = VendorOptionSpace
        fields = ["id", "name", "enterprise_id", "manufacturer"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(manufacturer__name__icontains=value) | Q(description__icontains=value)
        )


@register_filterset
class OptionDefinitionFilterSet(NetBoxModelFilterSet):
    is_standard = django_filters.BooleanFilter(
        label="Standard Option", help_text="Filter by standard (RFC-defined) or custom options"
    )
    vendor_option_space = django_filters.ModelChoiceFilter(
        queryset=VendorOptionSpace.objects.all(), label="Vendor Option Space", null_label="-- Standard (dhcp4/dhcp6) --"
    )
    vendor_option_space_id = django_filters.CharFilter(
        method="filter_vendor_option_space_id", label="Vendor Option Space (ID)"
    )
    option_space = django_filters.ChoiceFilter(
        choices=OptionDefinition.OPTION_SPACE_CHOICES, label="Option Space", method="filter_option_space"
    )
    option_type = django_filters.ChoiceFilter(choices=OptionDefinition.OPTION_TYPE_CHOICES, label="Option Type")

    class Meta:
        model = OptionDefinition
        fields = [
            "id",
            "name",
            "code",
            "option_type",
            "option_space",
            "vendor_option_space",
            "vendor_option_space_id",
            "is_standard",
            "is_array",
        ]

    def filter_vendor_option_space_id(self, queryset, name, value):
        """Filter by vendor_option_space_id. If value is 'null', empty, or 0, show non-vendor definitions."""
        if value is None or value == "" or value == "null" or value == "0":
            return queryset.filter(vendor_option_space__isnull=True)
        return queryset.filter(vendor_option_space_id=int(value))

    def filter_option_space(self, queryset, name, value):
        """Filter by option_space, but skip when a vendor option space is selected."""
        if not value:
            return queryset
        # If vendor_option_space_id is set, vendor definitions have their own space — skip this filter
        vos = self.data.get("vendor_option_space_id", "")
        if vos and vos not in ("", "null", "0"):
            return queryset
        return queryset.filter(option_space=value)

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class OptionDataFilterSet(NetBoxModelFilterSet):
    definition = django_filters.ModelChoiceFilter(queryset=OptionDefinition.objects.all(), label="Option Definition")
    vendor_option_space = django_filters.ModelChoiceFilter(
        queryset=VendorOptionSpace.objects.all(), label="Vendor Option Space"
    )
    delivery_type = django_filters.ChoiceFilter(choices=OptionData.DELIVERY_TYPE_CHOICES, label="Delivery Type")
    always_send = django_filters.BooleanFilter(label="Always Send")
    # Reverse relations, so a page can list the option data attached to one object.
    client_class_id = django_filters.ModelMultipleChoiceFilter(
        field_name="client_classes", queryset=ClientClass.objects.all(), label="Client Class (ID)"
    )
    server_id = django_filters.ModelMultipleChoiceFilter(
        field_name="dhcp_servers", queryset=DHCPServer.objects.all(), label="DHCP Server (ID)"
    )
    subnet_id = django_filters.ModelMultipleChoiceFilter(
        field_name="subnet_items", queryset=Subnet.objects.all(), label="Subnet (ID)"
    )
    pool_id = django_filters.ModelMultipleChoiceFilter(
        field_name="pool_configs", queryset=SubnetPool.objects.all(), label="Subnet Pool (ID)"
    )

    class Meta:
        model = OptionData
        fields = [
            "id",
            "distinctive_name",
            "definition",
            "vendor_option_space",
            "delivery_type",
            "always_send",
            "csv_format",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(distinctive_name__icontains=value) | Q(description__icontains=value) | Q(data__icontains=value)
        )


@register_filterset
class ClientClassFilterSet(NetBoxModelFilterSet):
    only_in_additional_list = django_filters.BooleanFilter(
        field_name="only_in_additional_list", label="Only in Additional List"
    )
    template_test = django_filters.BooleanFilter(field_name="template_test", label="Template Class")
    server_id = django_filters.ModelChoiceFilter(
        field_name="servers",
        queryset=DHCPServer.objects.all(),
        label="Server",
    )
    # The classes a pool of this subnet can use: those of the subnet's server
    subnet_id = django_filters.ModelChoiceFilter(
        queryset=Subnet.objects.all(),
        method="filter_subnet",
        label="Server of subnet",
    )
    next_server_address_id = next_server_address_filter()
    reservation_profile_id = django_filters.ModelMultipleChoiceFilter(
        field_name="reservation_profiles",
        queryset=ReservationProfile.objects.all(),
        label="Reservation profile (ID)",
    )

    class Meta:
        model = ClientClass
        fields = [
            "id",
            "name",
            "only_in_additional_list",
            "template_test",
            "server_id",
            "subnet_id",
            "next_server_address_id",
            "reservation_profile_id",
        ]

    def filter_subnet(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.filter(servers=value.server.config_source())

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(description__icontains=value) | Q(test_expression__icontains=value)
        )


@register_filterset
class SubnetFilterSet(NetBoxModelFilterSet):
    server = django_filters.ModelChoiceFilter(queryset=DHCPServer.objects.all(), label="DHCP Server")
    client_class = django_filters.ModelChoiceFilter(queryset=ClientClass.objects.all(), label="Client Class")
    reservations_global = django_filters.BooleanFilter(label="Reservations Global")
    reservations_in_subnet = django_filters.BooleanFilter(label="Reservations In-Subnet")
    reservations_out_of_pool = django_filters.BooleanFilter(label="Reservations Out-of-Pool")
    reservations_only = django_filters.BooleanFilter(label="Reservations Only")
    auto_reservations = django_filters.BooleanFilter(label="Auto Reservations")
    next_server_address_id = next_server_address_filter()

    class Meta:
        model = Subnet
        fields = [
            "id",
            "prefix",
            "server",
            "client_class",
            "next_server_address_id",
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "reservations_only",
            "auto_reservations",
            "allocator",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(prefix__prefix__icontains=value))


@register_filterset
class SubnetPoolFilterSet(NetBoxModelFilterSet):
    subnet = django_filters.ModelChoiceFilter(queryset=Subnet.objects.all(), label="Subnet")
    client_class = django_filters.ModelChoiceFilter(queryset=ClientClass.objects.all(), label="Client Class")

    class Meta:
        model = SubnetPool
        fields = ["id", "subnet", "ip_range", "client_class"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(description__icontains=value) | Q(subnet__prefix__prefix__icontains=value))


@register_filterset
class StaticReservationFilterSet(NetBoxModelFilterSet):
    subnet = django_filters.ModelChoiceFilter(queryset=Subnet.objects.all(), label="Subnet")
    source = django_filters.CharFilter(label="Source")
    external_id = django_filters.CharFilter(label="External ID")
    profile_id = django_filters.ModelMultipleChoiceFilter(
        field_name="profiles",
        queryset=ReservationProfile.objects.all(),
        label="Reservation profile (ID)",
    )

    class Meta:
        model = StaticReservation
        fields = ["id", "subnet", "ip_address", "mac_address", "source", "external_id", "profile_id"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(hostname__icontains=value)
            | Q(description__icontains=value)
            | Q(external_id__icontains=value)
            | Q(mac_address__mac_address__icontains=value)
        )


def _picked_filter(picker, label):
    """The profiles that pick one of these values in a picker."""
    return django_filters.ModelMultipleChoiceFilter(
        field_name=picker,
        queryset=ReservationProfile._meta.get_field(picker).related_model.objects.all(),
        label=label,
    )


@register_filterset
class ReservationProfileFilterSet(NetBoxModelFilterSet):
    manufacturer_id = _picked_filter("manufacturers", "Manufacturer (ID)")
    device_type_id = _picked_filter("device_types", "Device type (ID)")
    role_id = _picked_filter("roles", "Role (ID)")
    platform_id = _picked_filter("platforms", "Platform (ID)")
    site_id = _picked_filter("sites", "Site (ID)")
    tenant_id = _picked_filter("tenants", "Tenant (ID)")
    host_tag_id = _picked_filter("host_tags", "Tag of hosts (ID)")
    client_class_id = django_filters.ModelMultipleChoiceFilter(
        field_name="client_classes",
        queryset=ClientClass.objects.all(),
        label="Client class (ID)",
    )
    next_server_address_id = next_server_address_filter()

    class Meta:
        model = ReservationProfile
        fields = [
            "id",
            "name",
            "weight",
            "manufacturer_id",
            "device_type_id",
            "role_id",
            "platform_id",
            "site_id",
            "tenant_id",
            "host_tag_id",
            "client_class_id",
            "next_server_address_id",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value)
            | Q(description__icontains=value)
            | Q(server_hostname__icontains=value)
            | Q(boot_file_name__icontains=value)
        )


@register_filterset
class DHCPHARelationshipFilterSet(NetBoxModelFilterSet):
    mode = django_filters.ChoiceFilter(choices=DHCPHARelationship.HA_MODE_CHOICES, label="HA Mode")
    enable_multi_threading = django_filters.BooleanFilter(label="Enable Multi-Threading")

    class Meta:
        model = DHCPHARelationship
        fields = ["id", "name", "mode", "kea_version", "enable_multi_threading", "restrict_commands"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class HookFilterSet(NetBoxModelFilterSet):
    is_standard = django_filters.BooleanFilter(label="Standard Hook")
    allowed_processes = django_filters.CharFilter(
        method="filter_allowed_processes",
        label="Allowed Process",
    )

    class Meta:
        model = Hook
        fields = ["id", "name", "library_name", "is_standard"]

    def filter_allowed_processes(self, queryset, name, value):
        """Filter hooks that support a specific process."""
        if value:
            return queryset.filter(allowed_processes__contains=[value])
        return queryset

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(library_name__icontains=value) | Q(description__icontains=value)
        )


@register_filterset
class HookGroupFilterSet(NetBoxModelFilterSet):
    hooks = django_filters.ModelMultipleChoiceFilter(
        queryset=Hook.objects.all(),
        label="Hook",
    )
    servers = django_filters.ModelMultipleChoiceFilter(
        queryset=DHCPServer.objects.all(),
        label="DHCP Server",
    )

    class Meta:
        model = HookGroup
        fields = ["id", "name", "library_path"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class StorkServerFilterSet(NetBoxModelFilterSet):
    use_tls = django_filters.BooleanFilter(label="TLS Enabled")
    enable_metrics = django_filters.BooleanFilter(label="Metrics Enabled")

    class Meta:
        model = StorkServer
        fields = ["id", "name", "status", "use_tls", "enable_metrics", "db_ssl_mode", "endpoint_type", "endpoint_fqdn"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(description__icontains=value) | Q(stork_version__icontains=value)
        )


@register_filterset
class StorkAgentGroupFilterSet(NetBoxModelFilterSet):
    stork_server = django_filters.ModelChoiceFilter(
        queryset=StorkServer.objects.all(),
        label="Stork Server",
    )
    operating_mode = django_filters.ChoiceFilter(
        choices=StorkAgentGroup.OPERATING_MODE_CHOICES,
        label="Operating Mode",
    )
    server = django_filters.ModelChoiceFilter(
        field_name="servers",
        queryset=DHCPServer.objects.all(),
        label="DHCP Server",
    )

    class Meta:
        model = StorkAgentGroup
        fields = ["id", "name", "stork_server", "operating_mode", "server"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


# --- DDNS FilterSets ---


@register_filterset
class TSIGKeyFilterSet(NetBoxModelFilterSet):
    class Meta:
        model = TSIGKey
        fields = ["id", "name", "algorithm", "secret_backend"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class D2DaemonFilterSet(NetBoxModelFilterSet):
    class Meta:
        model = D2Daemon
        fields = [
            "id",
            "name",
            "ip_address",
            "port",
            "ncr_protocol",
            "ncr_format",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class DDNSDomainFilterSet(NetBoxModelFilterSet):
    dhcp_server = django_filters.ModelChoiceFilter(queryset=DHCPServer.objects.all(), label="DHCP Server")
    ha_relationship = django_filters.ModelChoiceFilter(
        queryset=DHCPHARelationship.objects.all(), label="HA Relationship"
    )
    scope = django_filters.ChoiceFilter(choices=DDNSDomain.SCOPE_CHOICES, method="filter_scope", label="Scope")
    tsig_key = django_filters.ModelChoiceFilter(queryset=TSIGKey.objects.all())

    class Meta:
        model = DDNSDomain
        fields = ["id", "dhcp_server", "ha_relationship", "always_include", "zone", "tsig_key"]

    def filter_scope(self, queryset, name, value):
        if value == DDNSDomain.SCOPE_SERVER:
            return queryset.filter(dhcp_server__isnull=False)
        if value == DDNSDomain.SCOPE_HA:
            return queryset.filter(ha_relationship__isnull=False)
        if value == DDNSDomain.SCOPE_GLOBAL:
            return queryset.filter(dhcp_server__isnull=True, ha_relationship__isnull=True)
        return queryset

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(zone__name__icontains=value)
            | Q(dhcp_server__name__icontains=value)
            | Q(ha_relationship__name__icontains=value)
        )


@register_filterset
class DDNSServerOverrideFilterSet(NetBoxModelFilterSet):
    class Meta:
        model = DDNSServerOverride
        fields = ["id", "ddns_domain", "nameserver", "port", "tsig_key"]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(nameserver__name__icontains=value) | Q(description__icontains=value))


@register_filterset
class DDNSPolicyFilterSet(NetBoxModelFilterSet):
    server = django_filters.ModelChoiceFilter(
        field_name="servers",
        queryset=DHCPServer.objects.all(),
        label="DHCP Server",
    )
    subnet = django_filters.ModelChoiceFilter(
        field_name="subnets",
        queryset=Subnet.objects.all(),
    )
    pool = django_filters.ModelChoiceFilter(
        field_name="pools",
        queryset=SubnetPool.objects.all(),
    )

    class Meta:
        model = DDNSPolicy
        fields = [
            "id",
            "name",
            "ddns_send_updates",
            "ddns_conflict_resolution_mode",
            "server",
            "subnet",
            "pool",
        ]

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))
