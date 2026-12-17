"""Remove stored secrets from change log entries written before they were left out.

A change to a TSIG key, an HA relationship or a DHCP server used to record the
secret NetBox stores for it in the change log. This takes those fields out of
the entries and leaves the rest of each entry as it is. Safe to run repeatedly.
"""

from core.models import ObjectChange, ObjectType
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db.models import Q


class Command(BaseCommand):
    help = "Remove stored secrets from the change log entries of TSIG keys, HA relationships and DHCP servers."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without writing anything.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        prefix = "[dry-run] " if dry_run else ""
        total = 0

        for model in apps.get_app_config("netbox_dhcp_kea_plugin").get_models():
            fields = getattr(model, "secret_fields", ())
            if not fields:
                continue

            holds_a_secret = Q()
            for field in fields:
                holds_a_secret |= Q(prechange_data__has_key=field) | Q(postchange_data__has_key=field)
            changes = ObjectChange.objects.filter(
                holds_a_secret, changed_object_type=ObjectType.objects.get_for_model(model)
            )

            count = 0
            for change in changes.iterator():
                count += 1
                if dry_run:
                    continue
                # update() rather than save(): only the two snapshots change.
                ObjectChange.objects.filter(pk=change.pk).update(
                    prechange_data=self._without(change.prechange_data, fields),
                    postchange_data=self._without(change.postchange_data, fields),
                )

            self.stdout.write(f"{prefix}{model._meta.verbose_name}: {count} change log entries.")
            total += count

        verb = "would be cleaned" if dry_run else "cleaned"
        self.stdout.write(self.style.SUCCESS(f"{prefix}Done. {total} change log entries {verb}."))

    @staticmethod
    def _without(data, fields):
        if not data:
            return data
        return {key: value for key, value in data.items() if key not in fields}
