from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from diabetesfront.models import Appointment


class Command(BaseCommand):
    help = (
        "Mark scheduled appointments as missed after the configured "
        "grace period has elapsed."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--grace-hours",
            type=int,
            default=24,
            help=(
                "Number of hours after the appointment time before it "
                "is marked missed. Default: 24."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which appointments would be marked missed without changing them.",
        )

    def handle(self, *args, **options):
        grace_hours = options["grace_hours"]
        dry_run = options["dry_run"]

        if grace_hours < 0:
            raise CommandError("--grace-hours must be zero or greater.")

        now = timezone.now()
        cutoff = now - timedelta(hours=grace_hours)

        overdue = Appointment.objects.filter(
            status=Appointment.Status.SCHEDULED,
            scheduled_at__lte=cutoff,
        ).select_related("patient").order_by("scheduled_at", "pk")

        count = overdue.count()

        if count == 0:
            self.stdout.write(
                self.style.SUCCESS(
                    "No scheduled appointments have passed the "
                    f"{grace_hours}-hour grace period."
                )
            )
            return

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"DRY RUN: {count} appointment(s) would be marked missed."
                )
            )
            for appointment in overdue:
                self.stdout.write(
                    f"- {appointment.patient.patient_id} | "
                    f"{appointment.patient.patient_name} | "
                    f"{appointment.scheduled_at:%Y-%m-%d %H:%M}"
                )
            return

        with transaction.atomic():
            updated = overdue.update(
                status=Appointment.Status.MISSED,
                updated_at=now,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Successfully marked {updated} appointment(s) as missed. "
                f"Grace period: {grace_hours} hour(s)."
            )
        )
