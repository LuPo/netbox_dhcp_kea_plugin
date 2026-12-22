from django.urls import path
from netbox.api.routers import NetBoxRouter
from netbox.plugins.utils import get_plugin_config

from . import views

app_name = "netbox_dhcp_kea_plugin"

router = NetBoxRouter()
router.register("hooks", views.HookViewSet)
router.register("hook-groups", views.HookGroupViewSet)
router.register("vendor-option-spaces", views.VendorOptionSpaceViewSet)
router.register("option-definitions", views.OptionDefinitionViewSet)
router.register("option-data", views.OptionDataViewSet)
router.register("dhcp-servers", views.DHCPServerViewSet)
router.register("client-classes", views.ClientClassViewSet)
router.register("subnets", views.SubnetViewSet)
router.register("subnet-pools", views.SubnetPoolViewSet)
router.register("static-reservations", views.StaticReservationViewSet)
router.register("reservation-profiles", views.ReservationProfileViewSet)
router.register("ha-relationships", views.DHCPHARelationshipViewSet)
if get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
    router.register("stork-servers", views.StorkServerViewSet)
    router.register("stork-agent-groups", views.StorkAgentGroupViewSet)
if get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
    router.register("tsig-keys", views.TSIGKeyViewSet)
    router.register("d2-daemons", views.D2DaemonViewSet)
    router.register("ddns-domains", views.DDNSDomainViewSet)
    router.register("ddns-server-overrides", views.DDNSServerOverrideViewSet)
    router.register("ddns-policies", views.DDNSPolicyViewSet)

urlpatterns = router.urls + [
    # Lookup DHCP relay config by prefix
    # GET /api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=10.0.0.0/24
    path("relay-config/", views.PrefixRelayConfigView.as_view(), name="relay-config"),
    # IP choices within a subnet's prefix (static-reservation IP picker)
    # GET /api/plugins/netbox_dhcp_kea_plugin/subnet-ip-choices/?subnet_id=<id>
    path("subnet-ip-choices/", views.SubnetIPChoicesView.as_view(), name="subnet-ip-choices"),
]
