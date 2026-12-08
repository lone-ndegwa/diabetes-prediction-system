from django.db import models


# ============================================================
# PATIENT DETAILS
# ============================================================

class Patient(models.Model):

    class Gender(models.TextChoices):
        MALE = "male", "Male"
        FEMALE = "female", "Female"
        OTHER = "other", "Other"
        PREFER_NOT_TO_SAY = "prefer_not_to_say", "Prefer not to say"

    patient_id = models.CharField(max_length=20, unique=True)
    patient_name = models.CharField(max_length=150)

    # Blank is allowed so existing patient records remain valid until
    # their gender is collected during a future screening.
    gender = models.CharField(
        max_length=20,
        choices=Gender.choices,
        blank=True,
        default=""
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.patient_id} - {self.patient_name}"


# ============================================================
# PATIENT VISITS
# ============================================================

class PatientVisit(models.Model):
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name="visits"
    )
    visit_number = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-visit_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["patient", "visit_number"],
                name="unique_visit_number_per_patient"
            )
        ]

    def __str__(self):
        return f"{self.patient.patient_id} - Visit {self.visit_number}"


# ============================================================
# SYMPTOM ASSESSMENT
# ============================================================

class SymptomAssessment(models.Model):
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name="symptom_assessments"
    )
    # Nullable so existing historical assessments remain intact.
    visit = models.ForeignKey(
        PatientVisit,
        on_delete=models.PROTECT,
        related_name="symptom_assessments",
        null=True,
        blank=True
    )

    frequent_urination = models.BooleanField()
    excessive_thirst = models.BooleanField()
    increased_hunger = models.BooleanField()
    unexplained_weight_loss = models.BooleanField()
    unusual_fatigue = models.BooleanField()
    blurred_vision = models.BooleanField()
    slow_healing_wounds = models.BooleanField()
    frequent_infections = models.BooleanField()

    yes_count = models.PositiveSmallIntegerField()
    assessment_recommended = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return (
            f"Symptoms - {self.patient.patient_id} "
            f"({self.created_at:%Y-%m-%d})"
        )


# ============================================================
# DIABETES PREDICTION RECORD
# ============================================================

class PredictionRecord(models.Model):
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name="predictions"
    )
    # Nullable so existing historical predictions remain intact.
    visit = models.ForeignKey(
        PatientVisit,
        on_delete=models.PROTECT,
        related_name="predictions",
        null=True,
        blank=True
    )

    pregnancies = models.PositiveSmallIntegerField()
    glucose = models.FloatField()
    blood_pressure = models.FloatField()
    bmi = models.FloatField()
    age = models.PositiveSmallIntegerField()
    prediction_result = models.CharField(max_length=30)
    probability = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return (
            f"Prediction - {self.patient.patient_id} "
            f"({self.created_at:%Y-%m-%d})"
        )


# ============================================================
# APPOINTMENT AND FOLLOW-UP MANAGEMENT
# ============================================================

class Appointment(models.Model):

    class AppointmentType(models.TextChoices):
        ROUTINE_FOLLOW_UP = "routine_follow_up", "Routine follow-up"
        REPEAT_SCREENING = "repeat_screening", "Repeat diabetes screening"
        RESULTS_REVIEW = "results_review", "Review of previous results"
        GENERAL_CONSULTATION = "general_consultation", "General consultation"

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        COMPLETED = "completed", "Completed"
        MISSED = "missed", "Missed"
        CANCELLED = "cancelled", "Cancelled"

    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        related_name="appointments"
    )

    scheduled_at = models.DateTimeField()

    appointment_type = models.CharField(
        max_length=30,
        choices=AppointmentType.choices,
        default=AppointmentType.ROUTINE_FOLLOW_UP
    )

    notes = models.TextField(
        blank=True
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.SCHEDULED
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ["scheduled_at", "pk"]

    def __str__(self):
        return (
            f"{self.patient.patient_id} - "
            f"{self.get_appointment_type_display()} - "
            f"{self.scheduled_at:%Y-%m-%d %H:%M}"
        )
