"""Creates the demo reservation profiles."""

from netbox_dhcp_kea_plugin.models import ClientClass, ReservationProfile

from .common import DEMO_PROVISIONING_SERVER_IP

# A class without a test: the reservations of the profile's hosts assign it
PROVISIONED_CLASS = "Demo-Provisioned-Hosts"


class ReservationProfilesMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and helpers."""

    def create_reservation_profiles(
        self, reservations, option_data_list, manufacturer, demo_tag, with_class=True, dry_run=False
    ):
        """Create two reservation profiles, when there are static reservations to show them on.

        One is attached to the first demo subnet's static reservations: it gives them a next
        server, a boot file named after the MAC address, and a client class. The other picks
        its hosts, the devices of the demo manufacturer, and so needs no reservation to name it.
        """
        self.stdout.write("\nCreating ReservationProfile objects...")
        if dry_run:
            self.stdout.write("  [DRY-RUN] Would create reservation profiles for the first demo subnet's reservations")
            return []
        if not reservations:
            self.stdout.write("  No static reservations to attach a profile to")
            return []

        provisioned = self._demo_profile(
            "Demo provisioned hosts",
            demo_tag,
            weight=1000,
            description="Attached to static reservations: a next server, a boot file by MAC address and a class",
            next_server=DEMO_PROVISIONING_SERVER_IP,
            boot_file_name="cfg/{{ mac.format() }}.cfg",
        )
        picking = self._demo_profile(
            "Demo manufacturer devices",
            demo_tag,
            weight=500,
            description="Matches the devices of a manufacturer: a boot file named after the device",
            boot_file_name="{{ device.name }}.cfg",
        )
        profiles = [profile for profile in (provisioned, picking) if profile is not None]

        if provisioned is not None:
            if with_class:
                assigned = self._provisioned_class(option_data_list, demo_tag)
                if assigned is not None:
                    provisioned.client_classes.add(assigned)
            first_subnet = reservations[0].subnet_id
            for reservation in reservations:
                if reservation.subnet_id == first_subnet:
                    reservation.profiles.add(provisioned)
        if picking is not None:
            picking.manufacturers.add(manufacturer)
        return profiles

    def _demo_profile(self, name, demo_tag, **fields):
        profile = ReservationProfile.objects.filter(name=name).first()
        if profile is not None:
            self.stdout.write(f"  Already exists: {name}")
            return profile
        profile = ReservationProfile(name=name, **fields)
        if not self.save_validated(profile, name):
            return None
        self.tag_object(profile, demo_tag)
        self.stdout.write(f"  Created: {name}")
        return profile

    def _provisioned_class(self, option_data_list, demo_tag):
        client_class = ClientClass.objects.filter(name=PROVISIONED_CLASS).first()
        if client_class is not None:
            return client_class
        client_class = ClientClass(
            name=PROVISIONED_CLASS,
            test_expression="",
            description=(
                "No test: a reservation profile's reservations name the class, so its options reach those hosts only"
            ),
        )
        if not self.save_validated(client_class, PROVISIONED_CLASS):
            return None
        self.tag_object(client_class, demo_tag)
        options = [option for option in option_data_list if option.distinctive_name == "demo-tftp-server-name"]
        if options:
            client_class.option_data.set(options)
        self.stdout.write(f"  Created: {PROVISIONED_CLASS}")
        return client_class
