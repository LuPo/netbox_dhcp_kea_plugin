from dcim.api.serializers_.manufacturers import ManufacturerSerializer
from dcim.models import MACAddress
from django.core.exceptions import ValidationError as DjangoValidationError
from ipam.api.serializers import IPAddressSerializer, IPRangeSerializer, ServiceSerializer, ServiceTemplateSerializer
from ipam.models import IPAddress, Prefix
from netbox.api.fields import SerializedPKRelatedField
from netbox.api.serializers import NetBoxModelSerializer, WritableNestedSerializer
from netbox.plugins.utils import get_plugin_config
from rest_framework import serializers

from ..forms import (
    redirect_servers_to_ha_primary,
    standard_option_using_code,
    validate_single_option43_space,
    validate_unique_option_data_space_code,
)
from ..models import (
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
    OptionDataIPSource,
    OptionDefinition,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    SubnetPool,
    TSIGKey,
    VendorOptionSpace,
)


def value_being_saved(serializer, data, field, default=None):
    """Return a field's value as it will be after this write: the one sent, else the stored one."""
    if field in data:
        return data[field]
    if serializer.instance is not None:
        return getattr(serializer.instance, field)
    return default


class NestedPrefixSerializer(WritableNestedSerializer):
    class Meta:
        model = Prefix
        fields = ["id", "url", "display", "prefix"]


class NestedDHCPServerSerializer(WritableNestedSerializer):
    class Meta:
        model = DHCPServer
        fields = ["id", "url", "display", "name"]


class NestedVendorOptionSpaceSerializer(WritableNestedSerializer):
    class Meta:
        model = VendorOptionSpace
        fields = ["id", "url", "display", "name", "enterprise_id"]


class NestedOptionDefinitionSerializer(WritableNestedSerializer):
    class Meta:
        model = OptionDefinition
        fields = ["id", "url", "display", "name", "code", "option_type"]


class NestedHookSerializer(WritableNestedSerializer):
    class Meta:
        model = Hook
        fields = ["id", "url", "display", "name", "library_name"]


class NestedHookGroupSerializer(WritableNestedSerializer):
    class Meta:
        model = HookGroup
        fields = ["id", "url", "display", "name"]


class NestedSubnetSerializer(WritableNestedSerializer):
    class Meta:
        model = Subnet
        fields = ["id", "url", "display"]


class NestedClientClassSerializer(WritableNestedSerializer):
    class Meta:
        model = ClientClass
        fields = ["id", "url", "display", "name"]


class NestedStorkAgentGroupSerializer(WritableNestedSerializer):
    class Meta:
        model = StorkAgentGroup
        fields = ["id", "url", "display", "name", "operating_mode"]


class HookSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:hook-detail")

    class Meta:
        model = Hook
        fields = (
            "id",
            "url",
            "display",
            "name",
            "library_name",
            "description",
            "is_standard",
            "allowed_processes",
            "parameters",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class HookGroupSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:hookgroup-detail")
    hooks = NestedHookSerializer(many=True, read_only=True)
    servers = NestedDHCPServerSerializer(many=True, read_only=True)
    d2_daemons = serializers.SerializerMethodField()

    class Meta:
        model = HookGroup
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "library_path",
            "hooks",
            "servers",
            "d2_daemons",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            self.fields.pop("d2_daemons", None)

    def get_d2_daemons(self, obj):
        return [{"id": daemon.id, "name": daemon.name} for daemon in obj.d2_daemons.all()]


class VendorOptionSpaceSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:vendoroptionspace-detail"
    )
    manufacturer = ManufacturerSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = VendorOptionSpace
        fields = (
            "id",
            "url",
            "display",
            "name",
            "enterprise_id",
            "manufacturer",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


STANDARD_DEFINITION_READ_ONLY = "Standard DHCP options cannot be modified."


class OptionDefinitionSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:optiondefinition-detail"
    )
    # Written as a vendor option space ID (or null for none), read back as a brief object.
    vendor_option_space = NestedVendorOptionSpaceSerializer(required=False, allow_null=True)
    # Set by the plugin for the RFC options it ships; those cannot be changed or deleted.
    is_standard = serializers.BooleanField(read_only=True)

    def validate(self, data):
        """Hold API writes to the rules of the form: a code is taken once per space."""
        if self.instance is not None and self.instance.is_standard:
            raise serializers.ValidationError(STANDARD_DEFINITION_READ_ONLY)
        code = value_being_saved(self, data, "code")
        vendor_option_space = value_being_saved(self, data, "vendor_option_space")
        own_pk = self.instance.pk if self.instance is not None else None

        if vendor_option_space is None:
            option_space = value_being_saved(self, data, "option_space", "dhcp4")
            existing = standard_option_using_code(code, option_space, exclude_pk=own_pk)
            if existing:
                raise serializers.ValidationError(
                    {
                        "code": f"Option code {code} in {option_space} space is already a standard "
                        f"DHCP option ({existing.name})."
                    }
                )
        else:
            # NetBox leaves unique_together to the serializer.
            existing = (
                OptionDefinition.objects.filter(vendor_option_space=vendor_option_space, code=code)
                .exclude(pk=own_pk)
                .first()
            )
            if existing:
                raise serializers.ValidationError(
                    {
                        "code": f"Vendor option space '{vendor_option_space.name}' already has a "
                        f"definition with code {code} ({existing.name})."
                    }
                )
        return super().validate(data)

    class Meta:
        model = OptionDefinition
        fields = (
            "id",
            "url",
            "display",
            "name",
            "code",
            "option_type",
            "option_space",
            "vendor_option_space",
            "is_standard",
            "is_array",
            "encapsulate",
            "record_types",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class OptionDataIPSourceSerializer(serializers.ModelSerializer):
    resolved_ip = serializers.SerializerMethodField()

    class Meta:
        model = OptionDataIPSource
        fields = (
            "id",
            "content_type",
            "object_id",
            "ordinal",
            "resolved_ip",
        )

    def get_resolved_ip(self, obj):
        return OptionData._resolve_ip(obj.ip_source)


def resolved_option_value(option_data):
    """Return an option data's value as it goes into the KEA configuration."""
    return option_data.to_kea_dict().get("data", option_data.data)


class OptionValueField(serializers.CharField):
    """
    An option data's value: written as stored, read back as it goes into the KEA configuration.

    The two differ only for option data with IP sources or record fields, whose value is
    assembled from those.
    """

    def get_attribute(self, instance):
        # The value to show depends on the whole object, not on the stored text alone.
        return instance

    def to_representation(self, value):
        return resolved_option_value(value)


class OptionDataSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:optiondata-detail")
    # Written as an option definition ID, read back as a brief object.
    definition = NestedOptionDefinitionSerializer()
    # Written as a vendor option space ID (or null); left out, it follows the definition.
    vendor_option_space = NestedVendorOptionSpaceSerializer(required=False, allow_null=True)
    ip_sources = OptionDataIPSourceSerializer(many=True, read_only=True)
    data = OptionValueField(required=False, allow_blank=True)

    def validate_data(self, value):
        """Refuse a value that would be ignored: IP sources and record fields take precedence."""
        option_data = self.instance
        if option_data is None or not (option_data.record_manual_fields or option_data.ip_sources.exists()):
            return value
        # A client sending back what it read changes nothing.
        if value in (option_data.data, resolved_option_value(option_data)):
            return option_data.data
        raise serializers.ValidationError(
            "This option data takes its value from IP sources or record fields, which are set in the UI."
        )

    def validate(self, data):
        """Keep the vendor option space in step with the definition, as the form's selector does."""
        if "definition" in data or "vendor_option_space" in data:
            definition = value_being_saved(self, data, "definition")
            if definition is not None:
                if "vendor_option_space" not in data:
                    data["vendor_option_space"] = definition.vendor_option_space
                elif data["vendor_option_space"] != definition.vendor_option_space:
                    if definition.vendor_option_space:
                        belongs_to = f"vendor option space '{definition.vendor_option_space.name}'"
                    else:
                        belongs_to = "no vendor option space"
                    raise serializers.ValidationError(
                        {"vendor_option_space": f"Option definition '{definition.name}' belongs to {belongs_to}."}
                    )
        return super().validate(data)

    class Meta:
        model = OptionData
        fields = (
            "id",
            "url",
            "display",
            "distinctive_name",
            "definition",
            "option_space",
            "vendor_option_space",
            "delivery_type",
            "data",
            "always_send",
            "csv_format",
            "ip_sources",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class DHCPServerSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail")
    ip_address = IPAddressSerializer(nested=True, read_only=True)
    service_template = ServiceTemplateSerializer(nested=True, read_only=True)
    service = ServiceSerializer(nested=True, read_only=True)
    option_data = OptionDataSerializer(many=True, read_only=True)
    ha_relationship = serializers.SerializerMethodField()
    ha_url = serializers.SerializerMethodField()
    ha_proxy = serializers.SerializerMethodField()
    # Inherited from the HA relationship, so read-only here.
    ha_proxy_enabled = serializers.BooleanField(read_only=True)
    stork_agent_group = NestedStorkAgentGroupSerializer(read_only=True)
    d2_daemon = serializers.SerializerMethodField()
    effective_d2_daemon = serializers.SerializerMethodField()
    ddns_policy = serializers.SerializerMethodField()

    class Meta:
        model = DHCPServer
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "ip_address",
            "status",
            "service_template",
            "service",
            "option_data",
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "ha_relationship",
            "ha_role",
            "ha_address",
            "ha_port",
            "ha_tls",
            "ha_url",
            "ha_auto_failover",
            "ha_proxy_enabled",
            "ha_egress_base_port",
            "ha_proxy",
            "pki_record_id",
            "pki_fqdn",
            "stork_agent_group",
            "d2_daemon",
            "effective_d2_daemon",
            "ddns_enable_updates",
            "ddns_sender_ip",
            "ddns_sender_port",
            "ddns_policy",
            "ddns_max_queue_size",
            "ddns_user_context",
            "ctrl_socket_type",
            "ctrl_socket_http_address",
            "ctrl_socket_http_port",
            "ctrl_socket_unix_path",
            "ctrl_socket_proxy_enabled",
            "stork_proxy_enabled",
            "valid_lifetime",
            "max_valid_lifetime",
            "renew_timer",
            "rebind_timer",
            "decline_probation_period",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            self.fields.pop("stork_agent_group", None)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for f in (
                "d2_daemon",
                "effective_d2_daemon",
                "ddns_enable_updates",
                "ddns_sender_ip",
                "ddns_sender_port",
                "ddns_policy",
            ):
                self.fields.pop(f, None)

    def _daemon_dict(self, daemon):
        if daemon is None:
            return None
        return {"id": daemon.id, "name": daemon.name}

    def get_d2_daemon(self, obj):
        return self._daemon_dict(obj.d2_daemon)

    def get_effective_d2_daemon(self, obj):
        daemon = obj.effective_d2_daemon
        if daemon is None:
            return None
        result = self._daemon_dict(daemon)
        result["inherited_from_ha_relationship"] = bool(
            obj.ha_relationship_id and obj.ha_relationship.d2_daemon_id == daemon.id
        )
        return result

    def get_ddns_policy(self, obj):
        if obj.ddns_policy is None:
            return None
        return {"id": obj.ddns_policy.id, "name": obj.ddns_policy.name}

    def get_ha_url(self, obj):
        return obj.ha_url

    def get_ha_proxy(self, obj):
        """Reverse-proxy plan: public/loopback endpoints and one egress port per peer.

        Consumed by the Ansible dynamic inventory to build the Envoy listeners.
        """
        return obj.ha_proxy

    def get_ha_relationship(self, obj):
        if obj.ha_relationship:
            return {
                "id": obj.ha_relationship.id,
                "name": obj.ha_relationship.name,
                "mode": obj.ha_relationship.mode,
            }
        return None


class ClientClassSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:clientclass-detail")
    # Written as a list of option data IDs, read back as the full objects.
    option_data = SerializedPKRelatedField(
        queryset=OptionData.objects.all(),
        serializer=OptionDataSerializer,
        required=False,
        many=True,
    )

    # Written as a list of DHCP server IDs, read back as brief server objects.
    servers = SerializedPKRelatedField(
        queryset=DHCPServer.objects.all(),
        serializer=NestedDHCPServerSerializer,
        required=False,
        many=True,
    )

    def validate_option_data(self, value):
        """Hold API writes to the same option data rules as the client class form."""
        try:
            validate_unique_option_data_space_code(value)
            validate_single_option43_space(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error
        return value

    def validate_servers(self, value):
        """Assign to the HA primary, as the form does: HA members take their classes from it."""
        servers, _redirected_names, _primary_names = redirect_servers_to_ha_primary(value)
        return servers

    class Meta:
        model = ClientClass
        fields = (
            "id",
            "url",
            "display",
            "name",
            "test_expression",
            "template_test",
            "valid_lifetime",
            "renew_timer",
            "rebind_timer",
            "user_context",
            "description",
            "servers",
            "option_data",
            "only_in_additional_list",
            "next_server",
            "server_hostname",
            "boot_file_name",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class UniqueOptionDataMixin:
    """Hold API writes of a subnet's or pool's option data to the form's rule."""

    def validate_option_data(self, value):
        try:
            validate_unique_option_data_space_code(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error
        return value


class SubnetSerializer(UniqueOptionDataMixin, NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:subnet-detail")
    prefix = NestedPrefixSerializer()
    server = NestedDHCPServerSerializer()
    # Written as a list of option data IDs, read back as the full objects.
    option_data = SerializedPKRelatedField(
        queryset=OptionData.objects.all(),
        serializer=OptionDataSerializer,
        required=False,
        many=True,
    )
    # Written as a client class ID (or null to clear), read back as a brief object.
    client_class = NestedClientClassSerializer(required=False, allow_null=True)
    # Written as a list of client class IDs, read back as brief objects.
    evaluate_additional_classes = SerializedPKRelatedField(
        queryset=ClientClass.objects.all(),
        serializer=NestedClientClassSerializer,
        required=False,
        many=True,
    )
    router_ip = serializers.SerializerMethodField()
    ddns_policy = serializers.SerializerMethodField()

    class Meta:
        model = Subnet
        fields = (
            "id",
            "url",
            "display",
            "prefix",
            "server",
            "valid_lifetime",
            "max_lifetime",
            "renew_timer",
            "rebind_timer",
            "user_context",
            "routers_option_offset",
            "router_ip",
            "option_data",
            "client_class",
            "evaluate_additional_classes",
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "reservations_only",
            "ddns_policy",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            self.fields.pop("ddns_policy", None)

    def validate_server(self, value):
        """Assign to the HA primary, as the form does: HA members serve the primary's subnets."""
        servers, _redirected_names, _primary_names = redirect_servers_to_ha_primary([value])
        return servers[0]

    def get_router_ip(self, obj):
        """Return the calculated router IP address."""
        return obj.get_router_ip()

    def get_ddns_policy(self, obj):
        if obj.ddns_policy is None:
            return None
        return {"id": obj.ddns_policy.id, "name": obj.ddns_policy.name}


class SubnetPoolSerializer(UniqueOptionDataMixin, NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:subnetpool-detail")
    subnet = NestedSubnetSerializer()
    ip_range = IPRangeSerializer(nested=True)
    # Written as a client class ID (or null to clear), read back as a brief object.
    client_class = NestedClientClassSerializer(required=False, allow_null=True)
    # Written as a list of client class IDs, read back as brief objects.
    evaluate_additional_classes = SerializedPKRelatedField(
        queryset=ClientClass.objects.all(),
        serializer=NestedClientClassSerializer,
        required=False,
        many=True,
    )
    # Written as a list of option data IDs, read back as the full objects.
    option_data = SerializedPKRelatedField(
        queryset=OptionData.objects.all(),
        serializer=OptionDataSerializer,
        required=False,
        many=True,
    )
    ddns_policy = serializers.SerializerMethodField()

    class Meta:
        model = SubnetPool
        fields = (
            "id",
            "url",
            "display",
            "subnet",
            "ip_range",
            "client_class",
            "evaluate_additional_classes",
            "option_data",
            "ddns_policy",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            self.fields.pop("ddns_policy", None)

    def validate_ip_range(self, value):
        """One pool per IP range. NetBox leaves uniqueness to the serializer."""
        taken = SubnetPool.objects.filter(ip_range=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError("This IP range already has a pool configuration.")
        return value

    def get_ddns_policy(self, obj):
        if obj.ddns_policy is None:
            return None
        return {"id": obj.ddns_policy.id, "name": obj.ddns_policy.name}


class NestedIPAddressSerializer(WritableNestedSerializer):
    class Meta:
        model = IPAddress
        fields = ["id", "url", "display", "address"]


class NestedMACAddressSerializer(WritableNestedSerializer):
    class Meta:
        model = MACAddress
        fields = ["id", "url", "display", "mac_address"]


class StaticReservationSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:staticreservation-detail"
    )
    subnet = NestedSubnetSerializer()
    ip_address = NestedIPAddressSerializer()
    mac_address = NestedMACAddressSerializer()

    class Meta:
        model = StaticReservation
        fields = (
            "id",
            "url",
            "display",
            "subnet",
            "ip_address",
            "mac_address",
            "hostname",
            "source",
            "external_id",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class StaticReservationProvisionSerializer(serializers.Serializer):
    """Input for the allocate-and-reserve provisioning endpoint
    (``POST /static-reservations/provision/``).

    The server allocates the next out-of-pool address in ``subnet`` and reserves
    it for ``mac_address``. Callers supply a MAC string (not a MACAddress id) —
    a standalone MAC record is created. Idempotent on ``external_id``.
    """

    subnet = serializers.PrimaryKeyRelatedField(queryset=Subnet.objects.all())
    mac_address = serializers.CharField(max_length=32, help_text="Client MAC address")
    hostname = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    dns_name = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default="",
        help_text="DNS name to set on the allocated IP address",
    )
    source = serializers.CharField(
        max_length=50, required=False, allow_blank=True, default="",
        help_text="Origin tag for the reservation (e.g. 'nac')",
    )
    external_id = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True, default=None,
        help_text="Identifier in the originating system; makes the call idempotent",
    )
    description = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )


class NestedDHCPHARelationshipSerializer(WritableNestedSerializer):
    class Meta:
        model = DHCPHARelationship
        fields = ["id", "url", "display", "name", "mode"]


class HAChangePrimarySerializer(serializers.Serializer):
    """Input of the HA relationship's change-primary action."""

    new_primary = serializers.PrimaryKeyRelatedField(
        queryset=DHCPServer.objects.all(),
        help_text="The member DHCP server that takes over as primary",
    )


class DHCPHARelationshipSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail"
    )
    servers = NestedDHCPServerSerializer(many=True, read_only=True)
    d2_daemon = serializers.SerializerMethodField()

    class Meta:
        model = DHCPHARelationship
        fields = (
            "id",
            "url",
            "display",
            "name",
            "mode",
            "heartbeat_delay",
            "max_response_delay",
            "max_ack_delay",
            "max_unacked_clients",
            "max_rejected_lease_updates",
            "enable_multi_threading",
            "http_dedicated_listener",
            "http_listener_threads",
            "http_client_threads",
            "ha_proxy_enabled",
            "ha_basic_auth_user",
            "ha_basic_auth_password",
            "ha_basic_auth_password_backend",
            "ha_basic_auth_password_ref",
            "description",
            "servers",
            "d2_daemon",
            "ddns_enable_updates",
            "ddns_policy",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for f in ("d2_daemon", "ddns_enable_updates", "ddns_policy"):
                self.fields.pop(f, None)
        # Like a TSIG key's secret: writable by anyone who may change the relationship,
        # readable only with the permission.
        request = self.context.get("request") if self.context else None
        if request is None or not request.user.has_perm("netbox_dhcp_kea_plugin.view_secret_dhcpharelationship"):
            if "ha_basic_auth_password" in self.fields:
                self.fields["ha_basic_auth_password"].write_only = True

    def get_d2_daemon(self, obj):
        if obj.d2_daemon is None:
            return None
        return {"id": obj.d2_daemon.id, "name": obj.d2_daemon.name}


class NestedStorkServerSerializer(WritableNestedSerializer):
    class Meta:
        model = StorkServer
        fields = ["id", "url", "display", "name"]


class StorkServerSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:storkserver-detail")
    ip_address = IPAddressSerializer(nested=True, read_only=True)
    agent_groups = serializers.SerializerMethodField()
    # The URL agents register against. Named endpoint_url because "url" is
    # already NetBox's hyperlink to this object in the API.
    endpoint_url = serializers.CharField(source="url", read_only=True)

    class Meta:
        model = StorkServer
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "ip_address",
            "status",
            "rest_port",
            "rest_base_url",
            "use_tls",
            "endpoint_type",
            "endpoint_record_id",
            "endpoint_fqdn",
            "endpoint_url",
            "db_host",
            "db_port",
            "db_name",
            "db_user",
            "db_ssl_mode",
            "enable_metrics",
            "grafana_url",
            "default_agent_registration",
            "stork_version",
            "log_level",
            "agent_groups",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def get_agent_groups(self, obj):
        return [{"id": g.id, "name": g.name, "operating_mode": g.operating_mode} for g in obj.agent_groups.all()]


class StorkAgentGroupSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:storkagentgroup-detail"
    )
    stork_server = NestedStorkServerSerializer(read_only=True)
    servers = serializers.SerializerMethodField()

    class Meta:
        model = StorkAgentGroup
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "stork_server",
            "operating_mode",
            "agent_port",
            "prometheus_exporter_address",
            "prometheus_exporter_port",
            "prometheus_per_subnet_stats",
            "skip_tls_cert_verification",
            "log_level",
            "servers",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def get_servers(self, obj):
        servers = obj.servers.all()
        return NestedDHCPServerSerializer(servers, many=True, context=self.context).data


# --- DDNS Serializers ---


class NestedTSIGKeySerializer(WritableNestedSerializer):
    class Meta:
        model = TSIGKey
        fields = ["id", "url", "display", "name", "algorithm"]


class NestedD2DaemonSerializer(WritableNestedSerializer):
    class Meta:
        model = D2Daemon
        fields = ["id", "url", "display", "name", "port"]


class NestedDDNSPolicySerializer(WritableNestedSerializer):
    class Meta:
        model = DDNSPolicy
        fields = ["id", "url", "display", "name"]


class TSIGKeySerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:tsigkey-detail")

    class Meta:
        model = TSIGKey
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "algorithm",
            "digest_bits",
            "secret_backend",
            "secret_plaintext",
            "secret_ref",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request") if self.context else None
        if request is None or not request.user.has_perm("netbox_dhcp_kea_plugin.view_secret_tsigkey"):
            self.fields.pop("secret_plaintext", None)


class D2DaemonSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:d2daemon-detail")
    # Writable: a remote-mode daemon cannot be created without it.
    ip_address = IPAddressSerializer(nested=True, required=False, allow_null=True)
    servers = serializers.SerializerMethodField()
    # Lets a deployment see that kea-config is a template before fetching it.
    # For a local daemon this covers every host's configuration.
    requires_secret_substitution = serializers.SerializerMethodField()

    class Meta:
        model = D2Daemon
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "listener_mode",
            "ip_address",
            "port",
            "control_socket_path",
            "ncr_protocol",
            "ncr_format",
            "dns_server_timeout",
            "servers",
            "requires_secret_substitution",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def get_servers(self, obj):
        """The DHCP servers using this daemon; their subnets decide its domains."""
        return [{"id": server.id, "name": server.name} for server in obj.servers_using()]

    def get_requires_secret_substitution(self, obj):
        return obj.requires_secret_substitution()


class DNSZoneField(serializers.PrimaryKeyRelatedField):
    """A netbox-dns Zone, written by ID (or {"id": ...}) and read as {"id", "name"}.

    The queryset is resolved per request so this module still imports when
    netbox-dns is not installed; DDNS is gated on it being present.
    """

    def get_queryset(self):
        from netbox_dns.models import Zone

        return Zone.objects.all()

    def use_pk_only_optimization(self):
        return False

    def to_internal_value(self, data):
        if isinstance(data, dict):
            data = data.get("id")
        return super().to_internal_value(data)

    def to_representation(self, value):
        return {"id": value.pk, "name": value.name}


class DDNSDomainSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:ddnsdomain-detail")
    dhcp_server = NestedDHCPServerSerializer(required=False, allow_null=True)
    ha_relationship = NestedDHCPHARelationshipSerializer(required=False, allow_null=True)
    tsig_key = NestedTSIGKeySerializer(required=False, allow_null=True)
    zone = DNSZoneField()
    is_reverse = serializers.BooleanField(read_only=True)
    scope = serializers.CharField(read_only=True)

    class Meta:
        model = DDNSDomain
        fields = (
            "id",
            "url",
            "display",
            "zone",
            "tsig_key",
            "scope",
            "dhcp_server",
            "ha_relationship",
            "always_include",
            "user_context",
            "is_reverse",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class NestedDDNSDomainSerializer(WritableNestedSerializer):
    class Meta:
        model = DDNSDomain
        fields = ["id", "url", "display"]


class DDNSServerOverrideSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:ddnsserveroverride-detail"
    )
    ddns_domain = NestedDDNSDomainSerializer()
    tsig_key = NestedTSIGKeySerializer(required=False, allow_null=True)

    class Meta:
        model = DDNSServerOverride
        fields = (
            "id",
            "url",
            "display",
            "ddns_domain",
            "nameserver",
            "port",
            "tsig_key",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


class DDNSPolicySerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:ddnspolicy-detail")

    class Meta:
        model = DDNSPolicy
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "ddns_send_updates",
            "ddns_override_no_update",
            "ddns_override_client_update",
            "ddns_replace_client_name",
            "ddns_generated_prefix",
            "ddns_qualifying_suffix",
            "hostname_char_set",
            "hostname_char_replacement",
            "ddns_update_on_renew",
            "ddns_conflict_resolution_mode",
            "ddns_ttl_percent",
            "ddns_ttl",
            "ddns_ttl_min",
            "ddns_ttl_max",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
