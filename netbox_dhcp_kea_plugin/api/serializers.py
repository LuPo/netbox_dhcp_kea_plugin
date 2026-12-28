from dcim.api.serializers_.devicetypes import DeviceTypeSerializer
from dcim.api.serializers_.manufacturers import ManufacturerSerializer
from dcim.api.serializers_.platforms import PlatformSerializer
from dcim.api.serializers_.roles import DeviceRoleSerializer
from dcim.api.serializers_.sites import SiteSerializer
from dcim.models import DeviceRole, DeviceType, MACAddress, Manufacturer, Platform, Site
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from extras.api.serializers_.tags import TagSerializer
from extras.models import Tag
from ipam.api.serializers import IPAddressSerializer, IPRangeSerializer, ServiceSerializer, ServiceTemplateSerializer
from ipam.models import IPAddress, Prefix
from netbox.api.fields import ContentTypeField, SerializedPKRelatedField
from netbox.api.serializers import NetBoxModelSerializer, WritableNestedSerializer
from netbox.plugins.utils import get_plugin_config
from rest_framework import serializers
from tenancy.api.serializers_.tenants import TenantSerializer
from tenancy.models import Tenant

from ..forms import (
    ip_source_family_errors,
    ip_source_limit,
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
    ReservationProfile,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    SubnetPool,
    TSIGKey,
    VendorOptionSpace,
)
from ..models.servers import PRIMARY_SETTINGS, RELATIONSHIP_SETTINGS
from ..permissions import secret_viewable_pks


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


class NestedReservationProfileSerializer(WritableNestedSerializer):
    class Meta:
        model = ReservationProfile
        fields = ["id", "url", "display", "name"]


class NestedStorkAgentGroupSerializer(WritableNestedSerializer):
    class Meta:
        model = StorkAgentGroup
        fields = ["id", "url", "display", "name", "operating_mode"]


class HookSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:hook-detail")
    # Set by the plugin for the hooks it ships. Hook.clean() keeps their other fields.
    is_standard = serializers.BooleanField(read_only=True)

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


# The objects an option data can take its addresses from.
IP_SOURCE_TYPES = Q(app_label="ipam", model="ipaddress") | Q(app_label="netbox_dns", model="record")
DNS_RECORD_SOURCE_TYPES = ("A", "AAAA", "CNAME")


class OptionDataIPSourceSerializer(serializers.ModelSerializer):
    """
    One object an option data takes an address from.

    Written as an object_type ('ipam.ipaddress' or 'netbox_dns.record') and an object_id, as
    NetBox writes its own generic relations. The position in the list sets the order.
    """

    object_type = ContentTypeField(source="content_type", queryset=ContentType.objects.filter(IP_SOURCE_TYPES))
    object_id = serializers.IntegerField(min_value=1)
    resolved_ip = serializers.SerializerMethodField()

    class Meta:
        model = OptionDataIPSource
        fields = (
            "id",
            "object_type",
            "object_id",
            "content_type",
            "ordinal",
            "resolved_ip",
        )
        # content_type is the numeric ID that was here before object_type; kept for readers.
        read_only_fields = ("id", "content_type", "ordinal")

    def validate(self, data):
        content_type = data["content_type"]
        is_dns_record = content_type.app_label == "netbox_dns"
        if is_dns_record and not get_plugin_config("netbox_dhcp_kea_plugin", "enable_netbox_dns"):
            raise serializers.ValidationError(
                {"object_type": "DNS records can be IP sources only when enable_netbox_dns is on."}
            )

        model = content_type.model_class()
        if model is None:
            raise serializers.ValidationError({"object_type": f"{content_type.app_label} is not installed."})
        queryset = model.objects.all()
        request = self.context.get("request")
        if request is not None and hasattr(queryset, "restrict"):
            queryset = queryset.restrict(request.user, "view")
        source = queryset.filter(pk=data["object_id"]).first()
        if source is None:
            raise serializers.ValidationError(
                {"object_id": f"No {model._meta.verbose_name} with ID {data['object_id']}."}
            )
        if is_dns_record and source.type not in DNS_RECORD_SOURCE_TYPES:
            raise serializers.ValidationError(
                {"object_id": f"DNS record {source} is of type {source.type}; use an A, AAAA or CNAME record."}
            )
        # Kept for the option data's checks, which need the object itself.
        data["ip_source"] = source
        return data

    def get_resolved_ip(self, obj):
        return OptionData._resolve_ip(obj.ip_source)


def ip_sources_accepted(definition, option_data=None):
    """
    Return how many IP sources an option data of this definition takes (None for any), or why none.

    Follows the form, see ip_source_limit(). A record's other fields are set in the UI, so
    its IP sources can be written here only once those are there.
    """
    limit = ip_source_limit(definition)
    if limit == 0:
        return 0, f"Option definition '{definition.name}' ({definition.option_type}) takes no IP sources."
    if definition.option_type == "record" and (option_data is None or not option_data.record_manual_fields):
        return 0, (
            f"Option definition '{definition.name}' is a record: set its fields in the UI first, "
            "then its IP sources can be written here."
        )
    return limit, None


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
    # Written as a list of {"object_type", "object_id"} pairs, in order; replaces the stored list.
    ip_sources = OptionDataIPSourceSerializer(many=True, required=False)
    data = OptionValueField(required=False, allow_blank=True)

    def validate(self, data):
        """Hold API writes to the rules of the form."""
        self._validate_ip_sources(data)
        self._validate_value(data)
        self._follow_definition_space(data)
        return super().validate(data)

    def _validate_ip_sources(self, data):
        """The definition has to take IP sources, and a non-array option takes one."""
        if "ip_sources" in data:
            count = len(data["ip_sources"])
            pairs = [(source["content_type"].pk, source["object_id"]) for source in data["ip_sources"]]
            if len(set(pairs)) != len(pairs):
                raise serializers.ValidationError({"ip_sources": "An IP source is listed more than once."})
        elif self.instance is not None and "definition" in data:
            count = self.instance.ip_sources.count()
        else:
            return
        definition = value_being_saved(self, data, "definition")
        if not count or definition is None:
            return
        limit, refusal = ip_sources_accepted(definition, self.instance)
        if refusal:
            if "ip_sources" not in data:
                refusal += " Send an empty ip_sources list to drop the stored ones."
            raise serializers.ValidationError({"ip_sources": refusal})
        if limit is not None and count > limit:
            raise serializers.ValidationError(
                {"ip_sources": f"Option definition '{definition.name}' is not an array: it takes one IP source."}
            )
        if "ip_sources" in data:
            sources = [source["ip_source"] for source in data["ip_sources"]]
        else:
            sources = [source.ip_source for source in self.instance.ip_sources.all()]
        family_errors = ip_source_family_errors(definition, sources)
        if family_errors:
            raise serializers.ValidationError({"ip_sources": family_errors})

    def _validate_value(self, data):
        """Refuse a value that would be ignored: IP sources and record fields take precedence."""
        if "data" not in data:
            return
        option_data = self.instance
        if "ip_sources" in data:
            has_sources = bool(data["ip_sources"])
        else:
            has_sources = option_data is not None and option_data.ip_sources.exists()
        has_record_fields = option_data is not None and bool(option_data.record_manual_fields)
        if not (has_sources or has_record_fields):
            return
        # A client sending back what it read changes nothing.
        if option_data is not None and data["data"] in (option_data.data, resolved_option_value(option_data)):
            data["data"] = option_data.data
            return
        if not data["data"] and option_data is None:
            return
        raise serializers.ValidationError(
            {"data": "This option data takes its value from IP sources or record fields, not from data."}
        )

    def _follow_definition_space(self, data):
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

    def create(self, validated_data):
        ip_sources = validated_data.pop("ip_sources", None)
        instance = super().create(validated_data)
        if ip_sources is not None:
            self._save_ip_sources(instance, ip_sources)
        return instance

    def update(self, instance, validated_data):
        ip_sources = validated_data.pop("ip_sources", None)
        instance = super().update(instance, validated_data)
        if ip_sources is not None:
            self._save_ip_sources(instance, ip_sources)
        return instance

    @staticmethod
    def _save_ip_sources(instance, ip_sources):
        """Replace the stored IP sources, numbered in the order given, as the form does."""
        instance.ip_sources.all().delete()
        for ordinal, source in enumerate(ip_sources):
            OptionDataIPSource.objects.create(
                option_data=instance,
                content_type=source["content_type"],
                object_id=source["object_id"],
                ordinal=ordinal,
            )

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
            "record_manual_fields",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        # The fields of a record option are set on the edit form, which builds `data` from them
        read_only_fields = ("record_manual_fields",)


def _hide_secret(serializer, instance, data, field):
    """Take a stored secret out of `data` unless the user may read it for this object.

    A serializer's __init__ leaves the field out for a user without the
    permission at all. This covers a permission limited to some objects.
    """
    if field in data:
        request = serializer.context.get("request")
        if request is None or instance.pk not in secret_viewable_pks(request, type(instance)):
            data.pop(field)
    return data


def _viewable_record_id(serializer, field, record_id):
    """`record_id` if the user may bind that DNS record; a validation error otherwise.

    The forms' pickers offer a user only the records they may view. Over the API
    the ID is typed, and deleting the object deletes the record it is bound to.
    An ID the object already holds is let through, so sending an object back
    as it was read needs no permission on DNS records.
    """
    request = serializer.context.get("request")
    if record_id is None or request is None:
        return record_id
    if serializer.instance is not None and getattr(serializer.instance, field) == record_id:
        return record_id
    try:
        from netbox_dns.models import Record as DNSRecord
    except ImportError:
        return record_id
    if not DNSRecord.objects.restrict(request.user, "view").filter(pk=record_id).exists():
        raise serializers.ValidationError(f"There is no DNS record with ID {record_id}.")
    return record_id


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
    # kea_version as stored (blank follows the setting); this is what the server runs.
    effective_kea_version = serializers.CharField(read_only=True)
    # Written as an IP address ID (or null to clear), read back as a brief object.
    next_server_address = IPAddressSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = DHCPServer
        fields = (
            "id",
            "url",
            "display",
            "name",
            "description",
            "kea_version",
            "effective_kea_version",
            "ip_address",
            "status",
            "service_template",
            "service",
            "option_data",
            "next_server_address",
            "next_server",
            "server_hostname",
            "boot_file_name",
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
            "ddns_policy",
            "ddns_max_queue_size",
            "ddns_user_context",
            "ctrl_socket_type",
            "ctrl_socket_http_address",
            "ctrl_socket_http_port",
            "ctrl_socket_unix_path",
            "ctrl_socket_auth_user",
            "ctrl_socket_auth_password",
            "ctrl_socket_auth_password_backend",
            "ctrl_socket_auth_password_ref",
            "ctrl_socket_proxy_enabled",
            "ctrl_socket_proxy_path",
            "valid_lifetime",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
            "max_valid_lifetime",
            "min_valid_lifetime",
            "allocator",
            "adaptive_lease_time_threshold",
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
        # Like the HA password: writable by anyone who may change the server,
        # readable only with the permission.
        request = self.context.get("request") if self.context else None
        if request is None or not request.user.has_perm("netbox_dhcp_kea_plugin.view_secret_dhcpserver"):
            if "ctrl_socket_auth_password" in self.fields:
                self.fields["ctrl_socket_auth_password"].write_only = True
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            self.fields.pop("stork_agent_group", None)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for f in (
                "d2_daemon",
                "effective_d2_daemon",
                "ddns_enable_updates",
                "ddns_policy",
            ):
                self.fields.pop(f, None)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # A member of an HA relationship reads as the values in effect: what its primary and
        # its relationship set for it. The D2 daemon and the DDNS policy do through their methods.
        # A brief answer has none of them, and then nobody is asked who sets what.
        shared = [
            name
            for name in (*PRIMARY_SETTINGS, *RELATIONSHIP_SETTINGS)
            if name in data and not isinstance(self.fields[name], serializers.SerializerMethodField)
        ]
        if shared:
            elsewhere = instance.settings_set_elsewhere()
            for name in shared:
                if name in elsewhere:
                    value = getattr(elsewhere[name], name)
                    data[name] = None if value is None else self.fields[name].to_representation(value)
        return _hide_secret(self, instance, data, "ctrl_socket_auth_password")

    def validate(self, data):
        # What is read is the value in effect, so sending it back is no change: it is left out
        # and the row keeps what it has stored. Any other value is refused, the one the row has
        # stored too: the answer would show the value in effect, not the one sent.
        instance = self.instance
        if instance is not None and instance.pk:
            # The role decides who sets what, and may change in this request
            if "ha_role" in data:
                instance.ha_role = data["ha_role"]
            errors = {}
            for name, owner in instance.settings_set_elsewhere().items():
                if name not in data:
                    continue
                if data[name] == getattr(owner, name):
                    data.pop(name)
                else:
                    errors[name] = instance.set_elsewhere_message(name, owner)
            if errors:
                raise serializers.ValidationError(errors)
        return super().validate(data)

    def validate_pki_record_id(self, value):
        return _viewable_record_id(self, "pki_record_id", value)

    def _daemon_dict(self, daemon):
        if daemon is None:
            return None
        return {"id": daemon.id, "name": daemon.name}

    def get_d2_daemon(self, obj):
        return self._daemon_dict(obj.effective_d2_daemon)

    def get_effective_d2_daemon(self, obj):
        """As d2_daemon, with where it comes from. Kept for what reads it."""
        daemon = obj.effective_d2_daemon
        if daemon is None:
            return None
        result = self._daemon_dict(daemon)
        result["inherited_from_ha_relationship"] = bool(obj.ha_relationship_id)
        return result

    def get_ddns_policy(self, obj):
        policy = obj.effective_ddns_policy
        if policy is None:
            return None
        return {"id": policy.id, "name": policy.name}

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
    # Written as an IP address ID (or null to clear), read back as a brief object.
    next_server_address = IPAddressSerializer(nested=True, required=False, allow_null=True)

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
            "user_context",
            "description",
            "servers",
            "option_data",
            "only_in_additional_list",
            "next_server_address",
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
    # Written as an IP address ID (or null to clear), read back as a brief object.
    next_server_address = IPAddressSerializer(nested=True, required=False, allow_null=True)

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
            "min_valid_lifetime",
            "allocator",
            "adaptive_lease_time_threshold",
            "renew_timer",
            "rebind_timer",
            "user_context",
            "routers_option_offset",
            "router_ip",
            "option_data",
            "client_class",
            "evaluate_additional_classes",
            "next_server_address",
            "next_server",
            "server_hostname",
            "boot_file_name",
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "reservations_only",
            "auto_reservations",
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
    # Written as a list of reservation profile IDs, read back as brief objects.
    profiles = SerializedPKRelatedField(
        queryset=ReservationProfile.objects.all(),
        serializer=NestedReservationProfileSerializer,
        required=False,
        many=True,
    )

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
            "profiles",
            "source",
            "external_id",
            "last_synced",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )


def _picker(model, serializer):
    """A profile's picker: written as a list of IDs, read back as brief objects."""
    return SerializedPKRelatedField(
        queryset=model.objects.all(), serializer=serializer, nested=True, required=False, many=True
    )


class ReservationProfileSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(
        view_name="plugins-api:netbox_dhcp_kea_plugin-api:reservationprofile-detail"
    )
    manufacturers = _picker(Manufacturer, ManufacturerSerializer)
    device_types = _picker(DeviceType, DeviceTypeSerializer)
    roles = _picker(DeviceRole, DeviceRoleSerializer)
    platforms = _picker(Platform, PlatformSerializer)
    sites = _picker(Site, SiteSerializer)
    tenants = _picker(Tenant, TenantSerializer)
    host_tags = _picker(Tag, TagSerializer)
    # Written as an IP address ID (or null to clear), read back as a brief object.
    next_server_address = IPAddressSerializer(nested=True, required=False, allow_null=True)
    # Written as a list of client class IDs, read back as brief objects.
    client_classes = SerializedPKRelatedField(
        queryset=ClientClass.objects.all(),
        serializer=NestedClientClassSerializer,
        required=False,
        many=True,
    )

    class Meta:
        model = ReservationProfile
        fields = (
            "id",
            "url",
            "display",
            "name",
            "weight",
            "description",
            "manufacturers",
            "device_types",
            "roles",
            "platforms",
            "sites",
            "tenants",
            "host_tags",
            "next_server_address",
            "next_server",
            "server_hostname",
            "boot_file_name",
            "client_classes",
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
    hostname = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    dns_name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        default="",
        help_text="DNS name to set on the allocated IP address",
    )
    source = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        default="",
        help_text="Origin tag for the reservation (e.g. 'nac')",
    )
    external_id = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        allow_null=True,
        default=None,
        help_text="Identifier in the originating system; makes the call idempotent",
    )
    description = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None:
            # A subnet the user may not view is not theirs to allocate in
            self.fields["subnet"].queryset = Subnet.objects.restrict(request.user, "view")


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
    effective_kea_version = serializers.CharField(read_only=True)

    class Meta:
        model = DHCPHARelationship
        fields = (
            "id",
            "url",
            "display",
            "name",
            "mode",
            "kea_version",
            "effective_kea_version",
            "heartbeat_delay",
            "max_response_delay",
            "max_ack_delay",
            "max_unacked_clients",
            "max_rejected_lease_updates",
            "enable_multi_threading",
            "http_dedicated_listener",
            "restrict_commands",
            "http_listener_threads",
            "http_client_threads",
            "ha_proxy_enabled",
            "proxy_path_port",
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

    def to_representation(self, instance):
        return _hide_secret(self, instance, super().to_representation(instance), "ha_basic_auth_password")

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

    def validate_endpoint_record_id(self, value):
        return _viewable_record_id(self, "endpoint_record_id", value)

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
            "prometheus_exporter_proxy_enabled",
            "prometheus_exporter_proxy_path",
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

    def to_representation(self, instance):
        return _hide_secret(self, instance, super().to_representation(instance), "secret_plaintext")


class D2DaemonSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_dhcp_kea_plugin-api:d2daemon-detail")
    # Writable: a remote-mode daemon cannot be created without it.
    ip_address = IPAddressSerializer(nested=True, required=False, allow_null=True)
    servers = serializers.SerializerMethodField()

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
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )

    def get_servers(self, obj):
        """The DHCP servers using this daemon; their subnets decide its domains."""
        return [{"id": server.id, "name": server.name} for server in obj.servers_using()]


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
