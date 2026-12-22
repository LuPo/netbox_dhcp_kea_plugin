from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import router, transaction
from django.db.models import Prefetch
from ipam.api.serializers import IPAddressSerializer
from ipam.filtersets import IPAddressFilterSet
from ipam.models import IPAddress, Prefix
from netbox.api.viewsets import NetBoxModelViewSet
from netbox.plugins.utils import get_plugin_config
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import ListAPIView
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response
from rest_framework.views import APIView
from utilities.exceptions import AbortRequest

from .. import filtersets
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
from ..permissions import outside_permission
from .serializers import (
    ClientClassSerializer,
    D2DaemonSerializer,
    DDNSDomainSerializer,
    DDNSPolicySerializer,
    DDNSServerOverrideSerializer,
    DHCPHARelationshipSerializer,
    DHCPServerSerializer,
    HAChangePrimarySerializer,
    HookGroupSerializer,
    HookSerializer,
    OptionDataSerializer,
    OptionDefinitionSerializer,
    ReservationProfileSerializer,
    StaticReservationProvisionSerializer,
    StaticReservationSerializer,
    StorkAgentGroupSerializer,
    StorkServerSerializer,
    SubnetPoolSerializer,
    SubnetSerializer,
    TSIGKeySerializer,
    VendorOptionSpaceSerializer,
)


def _secret_files_response(request, list_files):
    """A secret-files body, or 403 when the user may not read every value in it."""
    from netbox_dhcp_kea_plugin import secret_files

    try:
        files = list_files()
    except secret_files.SecretFileError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
    missing = secret_files.missing_permissions(request.user, files)
    if missing:
        names = ", ".join(permission.split(".", 1)[1] for permission in missing)
        raise PermissionDenied(f"These secret files hold values NetBox stores. Reading them requires: {names}.")
    return Response(secret_files.response(files))


class PlainTextRenderer(BaseRenderer):
    media_type = "text/plain"
    format = "text"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if isinstance(data, str):
            return data.encode(self.charset or "utf-8")
        return data


class HookViewSet(NetBoxModelViewSet):
    queryset = Hook.objects.all()
    serializer_class = HookSerializer
    filterset_class = filtersets.HookFilterSet


class HookGroupViewSet(NetBoxModelViewSet):
    queryset = HookGroup.objects.prefetch_related("hooks", "servers")
    serializer_class = HookGroupSerializer
    filterset_class = filtersets.HookGroupFilterSet


class VendorOptionSpaceViewSet(NetBoxModelViewSet):
    queryset = VendorOptionSpace.objects.all()
    serializer_class = VendorOptionSpaceSerializer
    filterset_class = filtersets.VendorOptionSpaceFilterSet


class OptionDefinitionViewSet(NetBoxModelViewSet):
    queryset = OptionDefinition.objects.select_related("vendor_option_space")
    serializer_class = OptionDefinitionSerializer
    filterset_class = filtersets.OptionDefinitionFilterSet

    def get_queryset(self):
        queryset = super().get_queryset()
        # If vendor_option_space_id is not in the request params at all,
        # default to showing only non-vendor (standard/custom) definitions
        # This enables proper filtering for DynamicModelChoiceField when no vendor space is selected
        # Only the list is narrowed: a definition in a vendor space is still read, changed
        # and deleted by its ID.
        if (
            self.action == "list"
            and "vendor_option_space_id" not in self.request.query_params
            and "vendor_option_space" not in self.request.query_params
        ):
            queryset = queryset.filter(vendor_option_space__isnull=True)
        return queryset

    def perform_destroy(self, instance):
        # As in the UI. Bulk deletes come through here too, and NetBox answers 400.
        if instance.is_standard:
            raise AbortRequest("Standard DHCP options cannot be deleted.")
        super().perform_destroy(instance)


class OptionDataViewSet(NetBoxModelViewSet):
    queryset = OptionData.for_lists()
    serializer_class = OptionDataSerializer
    filterset_class = filtersets.OptionDataFilterSet


class DHCPServerViewSet(NetBoxModelViewSet):
    # NetBox loads what the serializer's nested fields name. Its method fields read
    # more: the HA relationship with its members, for the proxy plan, the D2 daemon
    # and DDNS policy of the server and of its relationship, and each global
    # option's definition and IP sources.
    queryset = DHCPServer.objects.select_related(
        "stork_agent_group",
        "d2_daemon",
        "ddns_policy",
        "ha_relationship__d2_daemon",
        "ha_relationship__ddns_policy",
        "next_server_address",
    ).prefetch_related(
        Prefetch("option_data", queryset=OptionData.for_lists()),
        "ha_relationship__servers",
    )
    serializer_class = DHCPServerSerializer
    filterset_class = filtersets.DHCPServerFilterSet

    @action(detail=True, methods=["get"], url_path="kea-config")
    def kea_config(self, request, pk=None):
        """
        Return the complete KEA DHCP configuration for this server.

        This endpoint generates a full Dhcp4 configuration dictionary
        including all option definitions, client classes, and subnets
        associated with this DHCP server.

        When DDNS is enabled and the server uses a local D2 daemon, the host's
        own kea-dhcp-ddns configuration is returned beside it as ``DhcpDdns``,
        with only the domains and keys this server needs.

        It carries no secret: Kea reads them from the files ``secret-files``
        lists. A name saved before the plugin checked it may give no file name,
        and the answer is then 409, as it is for secret-files.
        """
        from netbox_dhcp_kea_plugin import secret_files

        server = self.get_object()
        try:
            config = server.to_kea_dict()
            if get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns") and server.runs_local_d2():
                config.update(server.d2_kea_dict())
        except secret_files.SecretFileError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(config)

    @action(detail=True, methods=["get"], url_path="config-problems")
    def config_problems(self, request, pk=None):
        """
        Return what Kea would refuse in this server's configuration, or not do as set.

        Each problem has a ``severity``: ``error`` when Kea refuses the configuration,
        ``warning`` when it runs it otherwise than set. A reservation whose MAC
        address another one in its list has is left out of kea-config, and listed
        here as a warning. ``object`` is what the problem is on, or null.
        """
        server = self.get_object()
        return Response([problem.as_dict() for problem in server.config_problems()])

    @action(detail=True, methods=["get"], url_path="secret-files")
    def secret_files(self, request, pk=None):
        """
        Return the secret files this host's configurations name, and their contents.

        Each file has a ``reference`` to OpenBao for the deployment to resolve,
        or the ``value`` NetBox stores. Reading a value takes the permission
        for its kind (view_secret_tsigkey, view_secret_dhcpharelationship or
        view_secret_dhcpserver); without it the whole list is refused, since a
        partial list would have the deployment delete files it still needs.
        """
        return _secret_files_response(request, self.get_object().secret_files)


class ClientClassViewSet(NetBoxModelViewSet):
    queryset = ClientClass.objects.select_related("next_server_address").prefetch_related("option_data")
    serializer_class = ClientClassSerializer
    filterset_class = filtersets.ClientClassFilterSet


class SubnetViewSet(NetBoxModelViewSet):
    queryset = Subnet.objects.select_related(
        "prefix", "server", "client_class", "next_server_address"
    ).prefetch_related("option_data", "evaluate_additional_classes")
    serializer_class = SubnetSerializer
    filterset_class = filtersets.SubnetFilterSet

    @action(detail=True, methods=["get"], url_path="pools")
    def pools(self, request, pk=None):
        """
        Return all SubnetPool configurations for this subnet.
        """
        subnet = self.get_object()
        pool_configs = (
            SubnetPool.objects.restrict(request.user, "view")
            .filter(subnet=subnet)
            .select_related("ip_range", "client_class")
            .prefetch_related("evaluate_additional_classes", "option_data")
        )
        serializer = SubnetPoolSerializer(pool_configs, many=True, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=["get"], url_path="relay-config")
    def relay_config(self, request, pk=None):
        """
        Return DHCP relay configuration for this prefix.

        Returns server info and relay target IPs (ip helper-address values)
        for configuring DHCP relay on Layer 3 devices.
        """
        config = self.get_object()
        return Response(config.get_relay_config())


class SubnetPoolViewSet(NetBoxModelViewSet):
    queryset = SubnetPool.objects.select_related("subnet__prefix", "ip_range", "client_class").prefetch_related(
        "evaluate_additional_classes", "option_data"
    )
    serializer_class = SubnetPoolSerializer
    filterset_class = filtersets.SubnetPoolFilterSet


class StaticReservationViewSet(NetBoxModelViewSet):
    queryset = StaticReservation.objects.select_related("subnet__prefix", "ip_address", "mac_address").prefetch_related(
        "profiles"
    )
    serializer_class = StaticReservationSerializer
    filterset_class = filtersets.StaticReservationFilterSet

    @action(detail=False, methods=["post"], url_path="provision")
    def provision(self, request):
        """Allocate the next out-of-pool address in a subnet and reserve it for a
        MAC, atomically.

        POST body: ``subnet`` (id), ``mac_address`` (string), and optional
        ``hostname`` / ``dns_name`` / ``source`` / ``external_id`` /
        ``description``. The address is chosen under a per-prefix lock so
        concurrent callers never collide. Pass ``external_id`` to make the call
        idempotent (a retry returns the existing reservation with ``200`` rather
        than allocating again).

        Returns the created reservation (``201``), or the existing one when
        ``external_id`` already exists (``200``).

        Besides ``add_staticreservation`` it takes ``ipam.add_ipaddress`` and
        ``dcim.add_macaddress``, for the two objects it creates with the
        reservation, and ``view_subnet`` for the subnet.
        """
        user = request.user
        missing = [perm for perm in ("ipam.add_ipaddress", "dcim.add_macaddress") if not user.has_perm(perm)]
        if missing:
            raise PermissionDenied(
                f"Provisioning creates an IP address and a MAC address as well: {', '.join(missing)} required."
            )

        in_serializer = StaticReservationProvisionSerializer(data=request.data, context={"request": request})
        in_serializer.is_valid(raise_exception=True)
        data = in_serializer.validated_data

        try:
            # In one transaction, so that what an add permission does not cover is not kept
            with transaction.atomic(using=router.db_for_write(StaticReservation)):
                reservation, created = data["subnet"].allocate_reservation(
                    data["mac_address"],
                    hostname=data.get("hostname", ""),
                    dns_name=data.get("dns_name", ""),
                    source=data.get("source", ""),
                    external_id=data.get("external_id") or None,
                    description=data.get("description", ""),
                )
                if created:
                    refused = outside_permission(
                        user, "add", (reservation, reservation.ip_address, reservation.mac_address)
                    )
                    if refused:
                        kinds = ", ".join(str(obj._meta.verbose_name) for obj in refused)
                        raise PermissionDenied(f"Your add permission does not cover this: {kinds}.")
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
            return Response({"errors": detail}, status=status.HTTP_400_BAD_REQUEST)

        if not created and outside_permission(user, "view", (reservation,)):
            raise PermissionDenied("A reservation with this external ID exists, and you may not view it.")

        out = StaticReservationSerializer(reservation, context={"request": request})
        return Response(
            out.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ReservationProfileViewSet(NetBoxModelViewSet):
    queryset = ReservationProfile.objects.select_related("next_server_address").prefetch_related(
        "manufacturers",
        "device_types",
        "roles",
        "platforms",
        "sites",
        "tenants",
        "host_tags",
        "client_classes",
    )
    serializer_class = ReservationProfileSerializer
    filterset_class = filtersets.ReservationProfileFilterSet


class SubnetIPChoicesView(ListAPIView):
    """IP addresses contained in a Kea subnet's prefix, for the static-reservation
    IP picker. Filter with ``?subnet_id=<id>``; standard search (``q``) and
    pagination are honoured via the native IPAddress filterset.
    """

    # NetBox TokenPermissions inspects .queryset to resolve the model.
    queryset = IPAddress.objects.none()
    serializer_class = IPAddressSerializer

    def get_serializer(self, *args, **kwargs):
        kwargs.setdefault("nested", True)  # brief form for the picker
        return super().get_serializer(*args, **kwargs)

    def get_queryset(self):
        subnet_id = self.request.query_params.get("subnet_id")
        if not subnet_id:
            return IPAddress.objects.none()
        user = self.request.user
        subnet = Subnet.objects.restrict(user, "view").select_related("prefix").filter(pk=subnet_id).first()
        if subnet is None:
            return IPAddress.objects.none()
        base = IPAddress.objects.restrict(user, "view").filter(
            address__net_host_contained=str(subnet.prefix.prefix),
            vrf=subnet.prefix.vrf,
        )
        return IPAddressFilterSet(self.request.GET, queryset=base).qs


class PrefixRelayConfigView(APIView):
    """
    Lookup DHCP relay configuration by prefix.

    GET /api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=10.0.0.0/24
    GET /api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=10.0.0.0/24&vrf=CustomerA

    Query Parameters:
        prefix (required): The prefix in CIDR notation (e.g., 10.0.0.0/24)
        vrf (optional): VRF name. If omitted, searches in global routing table.

    Returns relay target IPs for configuring DHCP relay (ip helper-address).
    """

    # NetBox applies TokenPermissions to every API view and inspects
    # ``.queryset`` to resolve the model for permission checks. Without it,
    # token-authenticated requests raise AssertionError before reaching get().
    queryset = Prefix.objects.all()

    def get(self, request):
        prefix_str = request.query_params.get("prefix")
        vrf_name = request.query_params.get("vrf")

        # The relay targets are a subnet's data, so viewing prefixes is not
        # enough. Refused rather than answered with no DHCP config: a client
        # that read an empty answer would take the relay off its routers.
        if not request.user.has_perm("netbox_dhcp_kea_plugin.view_subnet"):
            raise PermissionDenied("Reading a prefix's relay configuration requires view_subnet.")

        if not prefix_str:
            return Response(
                {"error": "prefix query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Build query filters
        filters = {"prefix": prefix_str}
        if vrf_name:
            filters["vrf__name"] = vrf_name
        else:
            filters["vrf__isnull"] = True  # Global VRF

        # Find the prefix, among those the user may view
        try:
            prefix = Prefix.objects.restrict(request.user, "view").get(**filters)
        except Prefix.DoesNotExist:
            vrf_display = vrf_name or "global"
            return Response(
                {"error": f"Prefix {prefix_str} not found in VRF {vrf_display}"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Prefix.MultipleObjectsReturned:
            return Response(
                {"error": f"Multiple prefixes found for {prefix_str}. Please specify vrf parameter."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check if DHCP config exists, and is the user's to view
        dhcp_config = Subnet.objects.restrict(request.user, "view").filter(prefix=prefix).first()
        if dhcp_config is None:
            return Response(
                {
                    "prefix": prefix_str,
                    "dhcp_config": None,
                }
            )

        return Response(
            {
                "prefix": prefix_str,
                "dhcp_config": dhcp_config.get_relay_config(),
            }
        )


class DHCPHARelationshipViewSet(NetBoxModelViewSet):
    queryset = DHCPHARelationship.objects.prefetch_related("servers")
    serializer_class = DHCPHARelationshipSerializer
    filterset_class = filtersets.DHCPHARelationshipFilterSet

    @action(detail=True, methods=["patch"], url_path="change-primary")
    def change_primary(self, request, pk=None):
        """Make another member the primary of this relationship, in one step.

        PATCH body: ``new_primary`` (DHCP server id). The current primary's subnets,
        client classes and global option data move to it, and the two servers swap
        roles. Nothing changes if any part of it is refused.

        PATCH rather than POST, so that it takes the ``change`` permission on the
        relationship; ``change`` on DHCP servers is required as well.

        Returns the relationship and, as ``moved``, how many objects of each kind moved.
        """
        if not request.user.has_perm("netbox_dhcp_kea_plugin.change_dhcpserver"):
            raise PermissionDenied("Changing the primary changes two servers' roles: change_dhcpserver is required.")

        relationship = self.get_object()
        in_serializer = HAChangePrimarySerializer(data=request.data)
        in_serializer.is_valid(raise_exception=True)
        new_primary = in_serializer.validated_data["new_primary"]

        # Both servers change, so both have to be the user's to change
        current_primary = relationship.get_primary_server()
        swapped = [server for server in (current_primary, new_primary) if server is not None]
        if outside_permission(request.user, "change", swapped):
            raise PermissionDenied(
                "Changing the primary changes both servers: your change_dhcpserver permission has to cover each."
            )

        try:
            moved = relationship.change_primary(new_primary)
        except DjangoValidationError as exc:
            return Response({"errors": exc.messages}, status=status.HTTP_400_BAD_REQUEST)

        # Read again: the prefetched members still carry their old roles
        relationship = DHCPHARelationship.objects.prefetch_related("servers").get(pk=relationship.pk)
        out = DHCPHARelationshipSerializer(relationship, context={"request": request})
        return Response({"moved": moved, "relationship": out.data})


class StorkServerViewSet(NetBoxModelViewSet):
    queryset = StorkServer.objects.prefetch_related("agent_groups")
    serializer_class = StorkServerSerializer
    filterset_class = filtersets.StorkServerFilterSet

    @action(detail=True, methods=["get"], url_path="config", renderer_classes=[PlainTextRenderer])
    def config(self, request, pk=None):
        """
        Return the Stork Server environment file.

        Returns plain-text content suitable for /etc/stork/server.env.
        """
        server = self.get_object()
        return Response(server.to_env_content())


class StorkAgentGroupViewSet(NetBoxModelViewSet):
    queryset = StorkAgentGroup.objects.select_related("stork_server").prefetch_related("servers")
    serializer_class = StorkAgentGroupSerializer
    filterset_class = filtersets.StorkAgentGroupFilterSet

    @action(detail=True, methods=["get"], url_path="config", renderer_classes=[PlainTextRenderer])
    def config(self, request, pk=None):
        """
        Return the Stork Agent environment file for this agent group.

        By default returns a generic template with a placeholder for
        STORK_AGENT_HOST.  Pass ``?server=<id>`` to generate an env file
        with the concrete IP address of a specific DHCP server.

        Returns plain-text content suitable for /etc/stork/agent.env.
        """
        agent_group = self.get_object()
        server = None
        server_id = request.query_params.get("server")
        if server_id:
            try:
                server = agent_group.servers.get(pk=int(server_id))
            except (ValueError, DHCPServer.DoesNotExist):
                return Response(
                    f"Server {server_id} is not assigned to this agent group.",
                    status=status.HTTP_404_NOT_FOUND,
                )

        env_content = agent_group.to_env_content(server=server)
        return Response(env_content)


# ----- DDNS ViewSets -----


class TSIGKeyViewSet(NetBoxModelViewSet):
    queryset = TSIGKey.objects.all()
    serializer_class = TSIGKeySerializer
    filterset_class = filtersets.TSIGKeyFilterSet


class D2DaemonViewSet(NetBoxModelViewSet):
    queryset = D2Daemon.objects.select_related("ip_address")
    serializer_class = D2DaemonSerializer
    filterset_class = filtersets.D2DaemonFilterSet

    @action(detail=True, methods=["get"], url_path="kea-config")
    def kea_config(self, request, pk=None):
        """
        Return the shared kea-dhcp-ddns configuration of a remote D2 daemon.

        A local daemon has one configuration per DHCP host, served with that
        server's kea-config, so it answers 409 here.

        TSIG secrets are files: see ``secret-files``. A key name that gives no
        file name answers 409 too.
        """
        from netbox_dhcp_kea_plugin import secret_files

        daemon = self.get_object()
        if daemon.is_local:
            return Response({"detail": daemon.local_config_message()}, status=status.HTTP_409_CONFLICT)
        try:
            return Response(daemon.to_kea_dict())
        except secret_files.SecretFileError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

    @action(detail=True, methods=["get"], url_path="secret-files")
    def secret_files(self, request, pk=None):
        """
        Return the TSIG key files a remote D2 daemon's configuration names.

        A local daemon's files come with each DHCP server's secret-files, so it
        answers 409 here, as kea-config does.
        """
        daemon = self.get_object()
        if daemon.is_local:
            return Response({"detail": daemon.local_config_message()}, status=status.HTTP_409_CONFLICT)
        return _secret_files_response(request, daemon.secret_files)


class DDNSDomainViewSet(NetBoxModelViewSet):
    queryset = DDNSDomain.objects.select_related("dhcp_server", "ha_relationship", "tsig_key", "zone")
    serializer_class = DDNSDomainSerializer
    filterset_class = filtersets.DDNSDomainFilterSet


class DDNSServerOverrideViewSet(NetBoxModelViewSet):
    queryset = DDNSServerOverride.objects.select_related("ddns_domain", "tsig_key")
    serializer_class = DDNSServerOverrideSerializer
    filterset_class = filtersets.DDNSServerOverrideFilterSet


class DDNSPolicyViewSet(NetBoxModelViewSet):
    queryset = DDNSPolicy.objects.prefetch_related("servers", "subnets", "pools")
    serializer_class = DDNSPolicySerializer
    filterset_class = filtersets.DDNSPolicyFilterSet
