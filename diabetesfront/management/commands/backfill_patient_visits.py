
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max

from diabetesfront.models import (
    Patient,
    PatientVisit,
    SymptomAssessment,
    PredictionRecord,
)


class Command(BaseCommand):

    help = (
        "Convert existing unassigned patient assessments "
        "and predictions into historical visits."
    )

    def add_arguments(self, parser):

        parser.add_argument(
            "--match-window-hours",
            type=int,
            default=6,
            help="Maximum hours between an assessment and prediction "
                 "to automatically pair them."
        )

    def handle(self, *args, **options):

        match_hours = options["match_window_hours"]

        if match_hours < 0:
            self.stderr.write(
                self.style.ERROR(
                    "Match window cannot be negative."
                )
            )
            return

        match_window = timedelta(hours=match_hours)

        total_visits = 0
        total_assessments = 0
        total_predictions = 0
        paired_predictions = 0
        standalone_predictions = 0

        self.stdout.write(
            self.style.NOTICE(
                "Starting historical patient visit backfill..."
            )
        )

        try:

            with transaction.atomic():

                patients = Patient.objects.all().order_by("pk")

                for patient in patients:

                    # Only process records not already assigned.
                    assessments = list(
                        SymptomAssessment.objects.filter(
                            patient=patient,
                            visit__isnull=True
                        ).order_by("created_at", "pk")
                    )

                    predictions = list(
                        PredictionRecord.objects.filter(
                            patient=patient,
                            visit__isnull=True
                        ).order_by("created_at", "pk")
                    )

                    if not assessments and not predictions:
                        continue

                    # Continue numbering after existing visits.
                    last_visit_number = (
                        PatientVisit.objects.filter(
                            patient=patient
                        ).aggregate(
                            maximum=Max("visit_number")
                        )["maximum"] or 0
                    )

                    # Create one historical visit per assessment.
                    patient_visits = []

                    for assessment in assessments:

                        last_visit_number += 1

                        visit = PatientVisit.objects.create(
                            patient=patient,
                            visit_number=last_visit_number
                        )

                        # Preserve the original assessment date.
                        PatientVisit.objects.filter(
                            pk=visit.pk
                        ).update(
                            created_at=assessment.created_at
                        )

                        visit.created_at = assessment.created_at

                        assessment.visit = visit
                        assessment.save(update_fields=["visit"])

                        patient_visits.append({
                            "visit": visit,
                            "has_prediction": False,
                        })

                        total_visits += 1
                        total_assessments += 1

                    # Match predictions to the closest earlier
                    # assessment visit within the time window.
                    for prediction in predictions:

                        possible_matches = [
                            item for item in patient_visits
                            if (
                                not item["has_prediction"]
                                and item["visit"].created_at
                                <= prediction.created_at
                                and prediction.created_at
                                - item["visit"].created_at
                                <= match_window
                            )
                        ]

                        if possible_matches:

                            # Choose the closest earlier assessment.
                            match = max(
                                possible_matches,
                                key=lambda item: item["visit"].created_at
                            )

                            visit = match["visit"]

                            prediction.visit = visit
                            prediction.save(
                                update_fields=["visit"]
                            )

                            match["has_prediction"] = True

                            paired_predictions += 1
                            total_predictions += 1

                        else:

                            # Preserve unmatched predictions in their
                            # own historical visit.
                            last_visit_number += 1

                            visit = PatientVisit.objects.create(
                                patient=patient,
                                visit_number=last_visit_number
                            )

                            # Preserve the original prediction date.
                            PatientVisit.objects.filter(
                                pk=visit.pk
                            ).update(
                                created_at=prediction.created_at
                            )

                            prediction.visit = visit
                            prediction.save(
                                update_fields=["visit"]
                            )

                            total_visits += 1
                            total_predictions += 1
                            standalone_predictions += 1

                    if assessments or predictions:

                        self.stdout.write(
                            f"Processed patient {patient.patient_id}: "
                            f"{len(assessments)} assessments, "
                            f"{len(predictions)} predictions."
                        )

        except Exception as exc:

            self.stderr.write(
                self.style.ERROR(
                    f"Backfill failed. Transaction rolled back: {exc}"
                )
            )
            raise

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                "HISTORICAL BACKFILL COMPLETED"
            )
        )

        self.stdout.write(
            f"Historical visits created: {total_visits}"
        )

        self.stdout.write(
            f"Assessments assigned: {total_assessments}"
        )

        self.stdout.write(
            f"Predictions assigned: {total_predictions}"
        )

        self.stdout.write(
            f"Predictions paired with assessments: {paired_predictions}"
        )

        self.stdout.write(
            f"Standalone prediction visits: {standalone_predictions}"
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Existing patient and clinical records were preserved."
            )
        )
