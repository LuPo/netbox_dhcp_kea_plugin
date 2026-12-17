from ipam.models import Prefix
from netbox.plugins import PluginTemplateExtension

from .models import Subnet


class PrefixDHCPInfo(PluginTemplateExtension):
    """
    Inject DHCP configuration information into the Prefix detail view
    """

    model = "ipam.prefix"

    def right_page(self):
        """
        Display DHCP configuration in the right column of the Prefix detail page
        """
        obj = self.context.get("object")

        # Ensure we're working with a Prefix instance
        if not isinstance(obj, Prefix):
            return ""

        request = self.context.get("request")
        if request is None:
            return ""

        # Viewing the prefix is not enough: the panel shows the subnet's server,
        # classes and options.
        dhcp_config = (
            Subnet.objects.restrict(request.user, "view")
            .select_related("server", "client_class")
            .prefetch_related("option_data", "evaluate_additional_classes")
            .filter(prefix=obj)
            .first()
        )
        if dhcp_config is None:
            return ""

        return self.render(
            "netbox_dhcp_kea_plugin/inc/prefix_dhcp_panel.html",
            extra_context={
                "dhcp_config": dhcp_config,
            },
        )


template_extensions = [PrefixDHCPInfo]
