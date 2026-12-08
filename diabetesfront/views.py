
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.urls import reverse
from urllib.parse import urlencode
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Q, Max
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.contrib.auth import login as auth_login, logout as auth_logout
from django.contrib.auth.forms import AuthenticationForm
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from datetime import datetime

from .models import (
    Patient,
    PatientVisit,
    SymptomAssessment,
    PredictionRecord,
    Appointment,
)

import pickle
import os
import math
import logging
import re


# ============================================================
# CONFIGURATION
# ============================================================

logger = logging.getLogger(__name__)

PATIENT_SESSION_KEY = "current_patient_pk"
VISIT_SESSION_KEY = "current_visit_pk"

SYMPTOM_FIELDS = [
    "frequent_urination",
    "excessive_thirst",
    "increased_hunger",
    "unexplained_weight_loss",
    "unusual_fatigue",
    "blurred_vision",
    "slow_healing_wounds",
    "frequent_infections",
]


# ============================================================
# LOAD MACHINE LEARNING MODEL ONCE
# ============================================================

model_path = os.path.join(
    os.path.dirname(__file__),
    "models",
    "diabetes_model1.pkl"
)

with open(model_path, "rb") as model_file:
    model = pickle.load(model_file)




def create_patient_visit(patient):
    """Create the next numbered visit for an existing patient."""
    latest_number = PatientVisit.objects.filter(
        patient=patient
    ).aggregate(max_number=Max("visit_number"))["max_number"] or 0

    return PatientVisit.objects.create(
        patient=patient,
        visit_number=latest_number + 1
    )


# ============================================================
# HOME PAGE
# ============================================================

def home(request):
    # Staff members who visit the public home page are taken to the dashboard.
    if request.user.is_authenticated and request.user.is_staff:
        return redirect("admin_dashboard")

    return render(request, "index.html")


# ============================================================
# ADMINISTRATOR AUTHENTICATION
# ============================================================

def admin_login(request):
    """Authenticate staff users and send them to the administrator dashboard."""

    if request.user.is_authenticated and request.user.is_staff:
        return redirect("admin_dashboard")

    redirect_to = request.GET.get("next", "")

    if request.method == "POST":
        form = AuthenticationForm(request, data=request.POST)
        redirect_to = request.POST.get("next", "")

        if form.is_valid():
            user = form.get_user()

            if user.is_active and user.is_staff:
                auth_login(request, user)

                if not url_has_allowed_host_and_scheme(
                    url=redirect_to,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    redirect_to = ""

                return redirect(redirect_to or "admin_dashboard")

            form.add_error(
                None,
                "This account does not have administrator access."
            )
    else:
        form = AuthenticationForm(request)

    return render(request, "admin_login.html", {
        "form": form,
        "next": redirect_to,
    })


@require_POST
def admin_logout(request):
    """End the current administrator session."""
    auth_logout(request)
    return redirect("admin_login")


# ============================================================
# ADMINISTRATOR DASHBOARD
# ============================================================

@staff_member_required(login_url="admin_login")
def admin_dashboard(request):
    """Display system-wide statistics and administrator shortcuts."""

    now = timezone.now()
    today = timezone.localdate()

    upcoming_appointments = (
        Appointment.objects
        .filter(
            status=Appointment.Status.SCHEDULED,
            scheduled_at__gte=now,
        )
        .select_related("patient")
        .order_by("scheduled_at", "pk")[:5]
    )

    today_appointments = Appointment.objects.filter(
        scheduled_at__date=today
    ).exclude(
        status=Appointment.Status.CANCELLED
    ).count()

    positive_predictions = PredictionRecord.objects.filter(
        prediction_result="Higher Predicted Risk"
    ).count()

    negative_predictions = PredictionRecord.objects.filter(
        prediction_result="Lower Predicted Risk"
    ).count()

    # Reuse the cumulative-positive logic already used on the records page.
    prediction_results = (
        PredictionRecord.objects
        .order_by("created_at", "pk")
        .values_list("prediction_result", flat=True)
    )

    chart_labels = []
    cumulative_positive_cases = []
    positive_count = 0

    for evaluation_number, result_value in enumerate(
        prediction_results, start=1
    ):
        if result_value == "Higher Predicted Risk":
            positive_count += 1

        chart_labels.append(evaluation_number)
        cumulative_positive_cases.append(positive_count)

    context = {
        "total_patients": Patient.objects.count(),
        "total_visits": PatientVisit.objects.count(),
        "total_assessments": SymptomAssessment.objects.count(),
        "total_predictions": PredictionRecord.objects.count(),
        "total_appointments": Appointment.objects.count(),
        "today_appointments": today_appointments,
        "upcoming_appointments": upcoming_appointments,
        "positive_predictions": positive_predictions,
        "negative_predictions": negative_predictions,
        "chart_labels": chart_labels,
        "cumulative_positive_cases": cumulative_positive_cases,
        "today": today,
    }

    return render(request, "admin_dashboard.html", context)


# ============================================================
# SYMPTOM SCREENING PAGE
# ============================================================

def symptoms(request):

    # GET: display a fresh symptom screening page.
    if request.method == "GET":

        # Preserve a patient/visit selected from Patient Management.
        patient_pk = request.session.get(PATIENT_SESSION_KEY)
        visit_pk = request.session.get(VISIT_SESSION_KEY)

        active_patient = Patient.objects.filter(pk=patient_pk).first() if patient_pk else None
        active_visit = PatientVisit.objects.filter(
            pk=visit_pk, patient=active_patient
        ).first() if active_patient and visit_pk else None

        if active_patient and active_visit:
            return render(request, "symptoms.html", {
                "patient_id": active_patient.patient_id,
                "patient_name": active_patient.patient_name,
                "gender": active_patient.gender,
                "gender_locked": bool(active_patient.gender),
                "gender_choices": Patient.Gender.choices,
                "visit_number": active_visit.visit_number,
                "returning_patient": True,
            })

        # A normal new-screening visit starts with a clean session.
        request.session.pop(PATIENT_SESSION_KEY, None)
        request.session.pop(VISIT_SESSION_KEY, None)
        return render(request, "symptoms.html", {
            "gender_choices": Patient.Gender.choices,
            "gender": "",
            "gender_locked": False,
        })

    # Only GET and POST are supported.
    if request.method != "POST":
        return render(
            request,
            "symptoms.html",
            {"error": "Unsupported request method."},
            status=405
        )

    # --------------------------------------------------------
    # Get manually entered patient details
    # --------------------------------------------------------

    patient_id = request.POST.get(
        "patient_id", ""
    ).strip()

    patient_name = request.POST.get(
        "patient_name", ""
    ).strip()

    gender = request.POST.get("gender", "").strip().lower()

    session_patient_pk = request.session.get(PATIENT_SESSION_KEY)
    session_patient = (
        Patient.objects.filter(pk=session_patient_pk).first()
        if session_patient_pk else None
    )
    gender_locked = bool(session_patient and session_patient.gender)

    # Preserve submitted values if validation fails.
    context = {
        "patient_id": patient_id,
        "patient_name": patient_name,
        "gender": gender,
        "gender_locked": gender_locked,
        "gender_choices": Patient.Gender.choices,
    }

    for index in range(1, 9):
        context[f"symptom{index}"] = request.POST.get(
            f"symptom{index}", ""
        )

    # --------------------------------------------------------
    # Validate gender
    # --------------------------------------------------------

    valid_genders = set(Patient.Gender.values)

    if gender not in valid_genders:
        context["error"] = "Please select the patient's gender."
        return render(request, "symptoms.html", context)

    # If this is a returning patient whose gender is already recorded,
    # do not allow the submitted form to change it.
    if gender_locked and session_patient.gender != gender:
        context["gender"] = session_patient.gender
        context["error"] = (
            "The recorded gender for this patient cannot be changed "
            "during a screening. Please contact an administrator if "
            "the patient record needs correction."
        )
        return render(request, "symptoms.html", context)

    # --------------------------------------------------------
    # Validate patient details
    # --------------------------------------------------------

    if not re.fullmatch(r"[A-Za-z0-9-]{3,20}", patient_id):

        context["error"] = (
            "Patient ID must contain 3 to 20 characters, "
            "using letters, numbers or hyphens."
        )

        return render(
            request,
            "symptoms.html",
            context
        )

    if not patient_name or len(patient_name) > 150:

        context["error"] = (
            "Patient name is required and must not "
            "exceed 150 characters."
        )

        return render(
            request,
            "symptoms.html",
            context
        )

    # --------------------------------------------------------
    # Validate all eight symptom responses
    # --------------------------------------------------------

    symptom_values = []

    for index in range(1, 9):

        answer = request.POST.get(
            f"symptom{index}", ""
        ).strip().lower()

        if answer not in ("yes", "no"):

            context["error"] = (
                "Please answer all eight symptom questions."
            )

            return render(
                request,
                "symptoms.html",
                context
            )

        symptom_values.append(answer == "yes")

    yes_count = sum(symptom_values)

    assessment_recommended = yes_count >= 1

    # --------------------------------------------------------
    # Register or retrieve patient
    # Save symptom assessment
    # --------------------------------------------------------

    with transaction.atomic():

        # If Patient Management selected an existing patient, do not allow
        # the submitted form to switch to a different patient mid-visit.
        active_patient_pk = request.session.get(PATIENT_SESSION_KEY)
        active_visit_pk = request.session.get(VISIT_SESSION_KEY)
        if active_patient_pk and active_visit_pk:
            selected_patient = Patient.objects.filter(
                pk=active_patient_pk
            ).first()
            if (
                selected_patient is None
                or selected_patient.patient_id.casefold() != patient_id.casefold()
            ):
                context["error"] = (
                    "The patient details do not match the selected visit. "
                    "Please return to the patient profile and start again."
                )
                return render(request, "symptoms.html", context)

        patient, created = Patient.objects.get_or_create(
            patient_id=patient_id,
            defaults={
                "patient_name": patient_name,
                "gender": gender,
            }
        )

        # Prevent using an existing ID for another name.
        if (
            not created
            and patient.patient_name.strip().casefold()
            != patient_name.casefold()
        ):

            context["error"] = (
                "This Patient ID is already registered "
                "under a different name. Please verify "
                "the patient details."
            )

            return render(
                request,
                "symptoms.html",
                context
            )

        if patient.gender:
            if patient.gender != gender:
                context["gender"] = patient.gender
                context["gender_locked"] = True
                context["error"] = (
                    "The selected gender does not match the gender "
                    "already recorded for this Patient ID."
                )
                return render(request, "symptoms.html", context)
        else:
            patient.gender = gender
            patient.save(update_fields=["gender"])

        # Reuse the visit selected by Patient Management, if present.
        active_visit_pk = request.session.get(VISIT_SESSION_KEY)
        active_visit = None

        if active_visit_pk:
            active_visit = PatientVisit.objects.filter(
                pk=active_visit_pk,
                patient=patient
            ).first()

            if active_visit is None:
                context["error"] = (
                    "The selected visit could not be verified. "
                    "Please return to Patient Management and start again."
                )
                return render(request, "symptoms.html", context)

        # For a first-time or direct repeat screening, create the next visit.
        if active_visit is None:
            active_visit = create_patient_visit(patient)

        symptom_data = dict(
            zip(SYMPTOM_FIELDS, symptom_values)
        )

        SymptomAssessment.objects.create(
            patient=patient,
            visit=active_visit,
            **symptom_data,
            yes_count=yes_count,
            assessment_recommended=assessment_recommended
        )

    # Keep both patient and visit active for the prediction step.
    request.session[PATIENT_SESSION_KEY] = patient.pk
    request.session[VISIT_SESSION_KEY] = active_visit.pk

    # --------------------------------------------------------
    # Show the saved screening result
    # --------------------------------------------------------

    context.update({
        "saved": True,
        "yes_count": yes_count,
        "assessment_recommended": assessment_recommended,
        "result_heading": (
            "Further Diabetes Risk Assessment Recommended"
            if assessment_recommended
            else "No Symptom-Based Indication"
        ),
        "visit_number": active_visit.visit_number,
        "returning_patient": not created,
        "gender": patient.gender,
        "gender_locked": True,
        "gender_choices": Patient.Gender.choices,
    })

    return render(
        request,
        "symptoms.html",
        context
    )


# ============================================================
# PREDICTION INPUT PAGE
# ============================================================

def predict(request):

    patient_pk = request.session.get(
        PATIENT_SESSION_KEY
    )

    if not patient_pk:
        return redirect("symptoms")

    patient = Patient.objects.filter(pk=patient_pk).first()

    if patient is None:
        request.session.pop(PATIENT_SESSION_KEY, None)
        request.session.pop(VISIT_SESSION_KEY, None)
        return redirect("symptoms")

    visit_pk = request.session.get(VISIT_SESSION_KEY)
    visit = PatientVisit.objects.filter(
        pk=visit_pk, patient=patient
    ).first() if visit_pk else None

    if visit is None:
        visit = create_patient_visit(patient)
        request.session[VISIT_SESSION_KEY] = visit.pk

    return render(
        request,
        "predict.html",
        {
            "patient_id": patient.patient_id,
            "patient_name": patient.patient_name,
            "visit_number": visit.visit_number,
            "is_male": patient.gender == Patient.Gender.MALE,
            "n1": 0 if patient.gender == Patient.Gender.MALE else "",
        }
    )


# ============================================================
# RECOMMENDATIONS PAGE
# ============================================================

def recommendations(request):
    return render(
        request,
        "recommendations.html"
    )


# ============================================================
# PREDICTION RESULT AND INPUT VALIDATION
# ============================================================

@require_POST
def result(request):

    # --------------------------------------------------------
    # Retrieve the patient from the session
    # --------------------------------------------------------

    patient_pk = request.session.get(
        PATIENT_SESSION_KEY
    )

    if not patient_pk:
        return redirect("symptoms")

    patient = Patient.objects.filter(
        pk=patient_pk
    ).first()

    if patient is None:
        request.session.pop(PATIENT_SESSION_KEY, None)
        return redirect("symptoms")

    patient_id = patient.patient_id
    patient_name = patient.patient_name

    visit_pk = request.session.get(VISIT_SESSION_KEY)
    visit = PatientVisit.objects.filter(
        pk=visit_pk, patient=patient
    ).first() if visit_pk else None

    if visit is None:
        logger.error("No active visit found for patient %s", patient.patient_id)
        return redirect("symptoms")

    # --------------------------------------------------------
    # Define permitted input ranges
    # --------------------------------------------------------

    ranges = {
        "n1": {
            "name": "Pregnancies",
            "min": 0,
            "max": 20,
        },
        "n2": {
            "name": "Glucose",
            "min": 40,
            "max": 300,
        },
        "n3": {
            "name": "Blood Pressure",
            "min": 30,
            "max": 140,
        },
        "n4": {
            "name": "BMI",
            "min": 10,
            "max": 70,
        },
        "n5": {
            "name": "Age",
            "min": 0,
            "max": 120,
        },
    }

    # --------------------------------------------------------
    # Collect submitted values
    # --------------------------------------------------------

    values = {
        field: request.POST.get(field, "").strip()
        for field in ranges
    }

    is_male = patient.gender == Patient.Gender.MALE

    # Enforce this on the server, not only in the browser.
    # A male patient's pregnancy count is always stored as zero.
    if is_male:
        values["n1"] = "0"

    # --------------------------------------------------------
    # Shared context for validation errors
    # --------------------------------------------------------

    def form_context(error):
        return {
            "error": error,
            "patient_id": patient_id,
            "patient_name": patient_name,
            "is_male": is_male,
            **values,
        }

    # --------------------------------------------------------
    # Check for missing values
    # --------------------------------------------------------

    for field, rules in ranges.items():

        if values[field] == "":

            return render(
                request,
                "predict.html",
                form_context(
                    f"{rules['name']} is required."
                )
            )

    # --------------------------------------------------------
    # Convert values to numbers
    # --------------------------------------------------------

    numeric_values = {}

    for field, rules in ranges.items():

        try:

            if field in ("n1", "n5"):

                numeric_values[field] = int(
                    values[field]
                )

                if str(numeric_values[field]) != values[field]:
                    raise ValueError

            else:

                numeric_values[field] = float(
                    values[field]
                )

        except ValueError:

            message = (
                f"{rules['name']} must be a whole number."
                if field in ("n1", "n5")
                else f"{rules['name']} must be a valid number."
            )

            return render(
                request,
                "predict.html",
                form_context(message)
            )

    # --------------------------------------------------------
    # Reject invalid numbers and out-of-range values
    # --------------------------------------------------------

    for field, rules in ranges.items():

        value = numeric_values[field]

        if not math.isfinite(value):

            return render(
                request,
                "predict.html",
                form_context(
                    f"{rules['name']} must be a valid number."
                )
            )

        if (
            value < rules["min"]
            or value > rules["max"]
        ):

            return render(
                request,
                "predict.html",
                form_context(
                    f"{rules['name']} must be between "
                    f"{rules['min']} and {rules['max']}."
                )
            )

    # --------------------------------------------------------
    # Prepare model features
    # Pregnancies, Glucose, Blood Pressure, BMI, Age
    # --------------------------------------------------------

    features = [[
        numeric_values["n1"],
        numeric_values["n2"],
        numeric_values["n3"],
        numeric_values["n4"],
        numeric_values["n5"],
    ]]

    # --------------------------------------------------------
    # Generate prediction and probability
    # --------------------------------------------------------

    try:

        prediction = model.predict(features)[0]

        probabilities = model.predict_proba(
            features
        )[0]

        class_one_index = list(
            model.classes_
        ).index(1)

        risk = round(
            float(probabilities[class_one_index]) * 100,
            2
        )

    except (ValueError, AttributeError, IndexError):

        logger.exception(
            "Diabetes prediction failed"
        )

        return render(
            request,
            "predict.html",
            form_context(
                "The prediction could not be completed. "
                "Please check the values and try again."
            )
        )

    # --------------------------------------------------------
    # Determine result
    # --------------------------------------------------------

    if prediction == 1:
        result_label = "Higher Predicted Risk"
    else:
        result_label = "Lower Predicted Risk"

    # --------------------------------------------------------
    # Save prediction in the database
    # probability stores class 1 probability (percentage)
    # --------------------------------------------------------

    PredictionRecord.objects.create(
        patient=patient,
        visit=visit,
        pregnancies=numeric_values["n1"],
        glucose=numeric_values["n2"],
        blood_pressure=numeric_values["n3"],
        bmi=numeric_values["n4"],
        age=numeric_values["n5"],
        prediction_result=result_label,
        probability=risk
    )

    # --------------------------------------------------------
    # Display prediction result
    # --------------------------------------------------------

    context = {
        "patient_id": patient_id,
        "patient_name": patient_name,
        "visit_number": visit.visit_number,

        "result2": result_label,
        "probability": risk,

        "show_recommendations": prediction == 1,

        **values,
    }

    return render(
        request,
        "predict.html",
        context
    )


# ============================================================
# PATIENT MANAGEMENT
# ============================================================

@staff_member_required(login_url="admin_login")
def patient_management(request):
    """Search and browse registered patients."""
    search_query = request.GET.get("q", "").strip()
    patients = Patient.objects.all().order_by("patient_id")

    if search_query:
        patients = patients.filter(
            Q(patient_id__icontains=search_query) |
            Q(patient_name__icontains=search_query)
        )

    patient_page = Paginator(patients, 15).get_page(
        request.GET.get("page")
    )

    return render(request, "patient_management.html", {
        "patients": patient_page,
        "search_query": search_query,
        "total_patients": Patient.objects.count(),
    })


@staff_member_required(login_url="admin_login")
@require_POST
def update_patient_gender(request, patient_pk):
    """Update one patient's gender from their individual profile."""

    patient = get_object_or_404(Patient, pk=patient_pk)
    selected_gender = request.POST.get("gender", "").strip()
    valid_genders = {value for value, label in Patient.Gender.choices}

    if selected_gender not in valid_genders and selected_gender != "":
        profile_url = reverse(
            "patient_profile",
            kwargs={"patient_pk": patient.pk}
        )
        return redirect(f"{profile_url}?gender_error=1")

    patient.gender = selected_gender
    patient.save(update_fields=["gender"])

    profile_url = reverse(
        "patient_profile",
        kwargs={"patient_pk": patient.pk}
    )
    return redirect(f"{profile_url}?gender_updated=1")


@staff_member_required(login_url="admin_login")
def patient_gender_management(request):
    """Search, filter and bulk-update gender for existing patients."""

    search_query = request.GET.get("q", "").strip()
    gender_filter = request.GET.get("gender", "").strip()
    page_number = request.GET.get("page", "1")

    patients = Patient.objects.all().order_by("patient_id")

    if search_query:
        patients = patients.filter(
            Q(patient_id__icontains=search_query) |
            Q(patient_name__icontains=search_query)
        )

    valid_genders = {value for value, label in Patient.Gender.choices}

    if gender_filter == "unassigned":
        patients = patients.filter(gender="")
    elif gender_filter in valid_genders:
        patients = patients.filter(gender=gender_filter)
    else:
        gender_filter = ""

    if request.method == "POST":
        submitted_patient_ids = request.POST.getlist("patient_ids")
        patients_to_update = Patient.objects.filter(
            pk__in=submitted_patient_ids
        )

        updated_patients = []
        invalid_values = 0

        for patient in patients_to_update:
            submitted_gender = request.POST.get(
                f"gender_{patient.pk}", ""
            ).strip()

            if submitted_gender not in valid_genders and submitted_gender != "":
                invalid_values += 1
                continue

            if patient.gender != submitted_gender:
                patient.gender = submitted_gender
                updated_patients.append(patient)

        if updated_patients:
            Patient.objects.bulk_update(updated_patients, ["gender"])

        query = urlencode({
            "q": search_query,
            "gender": gender_filter,
            "page": page_number,
            "updated": len(updated_patients),
            "invalid": invalid_values,
        })
        return redirect(
            f"{reverse('patient_gender_management')}?{query}"
        )

    patient_page = Paginator(patients, 25).get_page(page_number)

    context = {
        "patients": patient_page,
        "search_query": search_query,
        "gender_filter": gender_filter,
        "gender_choices": Patient.Gender.choices,
        "total_patients": Patient.objects.count(),
        "unassigned_gender_count": Patient.objects.filter(gender="").count(),
        "male_count": Patient.objects.filter(
            gender=Patient.Gender.MALE
        ).count(),
        "female_count": Patient.objects.filter(
            gender=Patient.Gender.FEMALE
        ).count(),
        "updated_count": request.GET.get("updated", ""),
        "invalid_count": request.GET.get("invalid", ""),
    }

    return render(request, "patient_gender_management.html", context)




# ============================================================
# PDF PATIENT REPORTS
# ============================================================

def _pdf_paragraph(text, style):
    """Create a ReportLab paragraph with safely escaped dynamic text."""
    from xml.sax.saxutils import escape
    from reportlab.platypus import Paragraph

    safe_text = escape(str(text)) if text is not None else ""
    return Paragraph(safe_text or "—", style)


def _build_patient_risk_chart(visits):
    """Build a ReportLab chart of the positive-class probability per visit."""
    from reportlab.graphics.shapes import (
        Drawing, Line, String, Circle, PolyLine
    )
    from reportlab.lib import colors

    drawing = Drawing(480, 245)

    left = 52
    right = 455
    bottom = 45
    top = 205
    plot_width = right - left
    plot_height = top - bottom

    # Chart title and axis labels.
    drawing.add(String(
        left, 230, "Positive-class probability by patient visit",
        fontName="Helvetica-Bold", fontSize=10,
        fillColor=colors.HexColor("#126e82")
    ))

    # Horizontal grid lines and percentage labels.
    for percentage in range(0, 101, 20):
        y = bottom + (percentage / 100.0) * plot_height
        drawing.add(Line(
            left, y, right, y,
            strokeColor=colors.HexColor("#dce8ec"),
            strokeWidth=0.6
        ))
        drawing.add(String(
            left - 10, y - 3, f"{percentage}%",
            fontName="Helvetica", fontSize=7,
            textAnchor="end", fillColor=colors.HexColor("#52636a")
        ))

    drawing.add(Line(
        left, bottom, left, top,
        strokeColor=colors.HexColor("#52636a"), strokeWidth=0.8
    ))
    drawing.add(Line(
        left, bottom, right, bottom,
        strokeColor=colors.HexColor("#52636a"), strokeWidth=0.8
    ))

    drawing.add(String(
        12, 112, "Probability (%)",
        fontName="Helvetica", fontSize=8,
        fillColor=colors.HexColor("#52636a"),
        angle=90
    ))
    drawing.add(String(
        (left + right) / 2, 8, "Number of visits",
        fontName="Helvetica", fontSize=8,
        textAnchor="middle", fillColor=colors.HexColor("#52636a")
    ))

    visit_values = []
    for visit in visits:
        predictions = list(
            visit.predictions.all().order_by("created_at", "pk")
        )
        if predictions:
            visit_values.append(float(predictions[-1].probability))
        else:
            visit_values.append(None)

    count = len(visit_values)
    if count == 0:
        drawing.add(String(
            (left + right) / 2, (bottom + top) / 2,
            "No numbered visits available",
            fontName="Helvetica", fontSize=10,
            textAnchor="middle", fillColor=colors.HexColor("#777777")
        ))
        return drawing

    def point_for(index, value):
        if count == 1:
            x = (left + right) / 2
        else:
            x = left + (index / (count - 1)) * plot_width
        y = bottom + (max(0, min(100, value)) / 100.0) * plot_height
        return x, y

    # Draw separate line segments so visits without predictions remain gaps.
    current_segment = []
    plotted_points = []

    for index, value in enumerate(visit_values):
        if value is None:
            if len(current_segment) >= 2:
                drawing.add(PolyLine(
                    current_segment,
                    strokeColor=colors.HexColor("#1597bb"),
                    strokeWidth=2
                ))
            current_segment = []
            continue

        point = point_for(index, value)
        current_segment.extend(point)
        plotted_points.append((point, index, value))

    if len(current_segment) >= 4:
        drawing.add(PolyLine(
            current_segment,
            strokeColor=colors.HexColor("#1597bb"),
            strokeWidth=2
        ))

    for (x, y), index, value in plotted_points:
        drawing.add(Circle(
            x, y, 3.5,
            fillColor=colors.HexColor("#126e82"),
            strokeColor=colors.white,
            strokeWidth=0.8
        ))
        drawing.add(String(
            x, bottom - 13, str(index + 1),
            fontName="Helvetica", fontSize=7,
            textAnchor="middle", fillColor=colors.HexColor("#52636a")
        ))

    if not plotted_points:
        drawing.add(String(
            (left + right) / 2, (bottom + top) / 2,
            "No predictions recorded for these visits",
            fontName="Helvetica", fontSize=9,
            textAnchor="middle", fillColor=colors.HexColor("#777777")
        ))

    return drawing


def _generate_patient_pdf(patient, selected_visit=None):
    """Generate a complete patient PDF or a report for one selected visit."""
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
        PageBreak, KeepTogether
    )

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Patient Screening Report - {patient.patient_id}",
        author="Diabetes Prediction System",
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="ReportTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=23,
        textColor=colors.HexColor("#126e82"),
        alignment=TA_LEFT,
        spaceAfter=4,
    ))
    styles.add(ParagraphStyle(
        name="SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#126e82"),
        spaceBefore=12,
        spaceAfter=6,
    ))
    styles.add(ParagraphStyle(
        name="SmallBody",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#344054"),
    ))
    styles.add(ParagraphStyle(
        name="SmallMuted",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#66757c"),
    ))
    styles.add(ParagraphStyle(
        name="Disclaimer",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#6b5a20"),
    ))

    story = []
    generated_at = timezone.localtime(timezone.now())

    story.append(Paragraph(
        "DIABETES PREDICTION SYSTEM",
        ParagraphStyle(
            "BrandLine", parent=styles["Normal"],
            fontName="Helvetica-Bold", fontSize=9,
            textColor=colors.HexColor("#1597bb"),
            spaceAfter=5
        )
    ))

    if selected_visit:
        report_title = f"Individual Visit Report - Visit {selected_visit.visit_number}"
    else:
        report_title = "Complete Patient Screening Report"

    story.append(Paragraph(report_title, styles["ReportTitle"]))
    story.append(Paragraph(
        f"Generated: {generated_at.strftime('%d %b %Y, %H:%M')}",
        styles["SmallMuted"]
    ))
    story.append(Spacer(1, 8))

    story.append(Paragraph("Patient Information", styles["SectionHeading"]))
    gender_display = patient.get_gender_display() if patient.gender else "Not recorded"
    patient_rows = [
        ["Patient ID", patient.patient_id, "Patient name", patient.patient_name],
        ["Gender", gender_display, "Registered", timezone.localtime(
            patient.created_at
        ).strftime("%d %b %Y")],
    ]
    patient_table = Table(
        patient_rows,
        colWidths=[25 * mm, 55 * mm, 25 * mm, 65 * mm]
    )
    patient_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5fbfd")),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#126e82")),
        ("TEXTCOLOR", (2, 0), (2, -1), colors.HexColor("#126e82")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#dce8ec")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(patient_table)

    if selected_visit:
        visits = [selected_visit]
    else:
        visits = list(
            patient.visits.prefetch_related(
                "symptom_assessments", "predictions"
            ).order_by("visit_number")
        )

    if not selected_visit:
        story.append(Paragraph(
            "Individual Risk Progression",
            styles["SectionHeading"]
        ))
        story.append(Paragraph(
            "The graph plots the latest recorded positive-class probability "
            "for each numbered visit. A visit without a prediction is left "
            "as a gap; no values are estimated or invented.",
            styles["SmallBody"]
        ))
        story.append(Spacer(1, 5))
        story.append(_build_patient_risk_chart(visits))
        story.append(Spacer(1, 5))

    story.append(Paragraph(
        "Visit and Screening History",
        styles["SectionHeading"]
    ))

    symptom_labels = {
        "frequent_urination": "Frequent urination",
        "excessive_thirst": "Excessive thirst",
        "increased_hunger": "Increased hunger",
        "unexplained_weight_loss": "Unexplained weight loss",
        "unusual_fatigue": "Unusual fatigue",
        "blurred_vision": "Blurred vision",
        "slow_healing_wounds": "Slow-healing wounds",
        "frequent_infections": "Frequent infections",
    }

    if not visits:
        story.append(Paragraph(
            "No numbered patient visits have been recorded.",
            styles["SmallBody"]
        ))

    for visit in visits:
        visit_heading = Paragraph(
            f"Visit {visit.visit_number} - "
            f"{timezone.localtime(visit.created_at).strftime('%d %b %Y, %H:%M')}",
            styles["Heading3"]
        )
        story.append(KeepTogether([visit_heading]))

        assessments = list(
            visit.symptom_assessments.all().order_by("created_at", "pk")
        )
        if assessments:
            for assessment_number, assessment in enumerate(assessments, start=1):
                story.append(Paragraph(
                    f"Symptom assessment {assessment_number}: "
                    f"{assessment.yes_count}/8 positive symptoms. "
                    f"{'Further assessment recommended' if assessment.assessment_recommended else 'Further assessment not recommended'}.",
                    styles["SmallBody"]
                ))

                symptom_rows = [["Symptom", "Response"]]
                for field, label in symptom_labels.items():
                    response = "Yes" if getattr(assessment, field) else "No"
                    symptom_rows.append([label, response])

                symptom_table = Table(
                    symptom_rows,
                    colWidths=[100 * mm, 35 * mm],
                    repeatRows=1
                )
                symptom_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f8ff")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#126e82")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dce8ec")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(symptom_table)
                story.append(Spacer(1, 5))
        else:
            story.append(Paragraph(
                "No symptom assessment linked to this visit.",
                styles["SmallMuted"]
            ))

        predictions = list(
            visit.predictions.all().order_by("created_at", "pk")
        )
        if predictions:
            prediction_rows = [[
                "Date", "Result", "Positive-class probability",
                "Pregnancies", "Glucose", "BP", "BMI", "Age"
            ]]
            for prediction in predictions:
                prediction_rows.append([
                    timezone.localtime(prediction.created_at).strftime("%d %b %Y"),
                    prediction.prediction_result,
                    f"{prediction.probability:.2f}%",
                    str(prediction.pregnancies),
                    f"{prediction.glucose:g}",
                    f"{prediction.blood_pressure:g}",
                    f"{prediction.bmi:g}",
                    str(prediction.age),
                ])

            prediction_table = Table(
                prediction_rows,
                colWidths=[23 * mm, 30 * mm, 31 * mm, 18 * mm,
                           17 * mm, 15 * mm, 15 * mm, 12 * mm],
                repeatRows=1
            )
            prediction_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f8ff")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#126e82")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.7),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dce8ec")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.append(prediction_table)
        else:
            story.append(Paragraph(
                "No ML prediction linked to this visit.",
                styles["SmallMuted"]
            ))

        story.append(Spacer(1, 10))

    # Include older records that predate numbered visit tracking in the
    # complete report. A single-visit report intentionally excludes them.
    if not selected_visit:
        legacy_assessments = list(
            patient.symptom_assessments.filter(
                visit__isnull=True
            ).order_by("created_at", "pk")
        )
        legacy_predictions = list(
            patient.predictions.filter(
                visit__isnull=True
            ).order_by("created_at", "pk")
        )

        if legacy_assessments or legacy_predictions:
            story.append(Paragraph(
                "Earlier Historical Records (Not Assigned to a Visit)",
                styles["SectionHeading"]
            ))
            for item in legacy_assessments:
                recommendation = (
                    "Further assessment recommended"
                    if item.assessment_recommended
                    else "Further assessment not recommended"
                )
                story.append(Paragraph(
                    f"Symptom assessment - "
                    f"{timezone.localtime(item.created_at).strftime('%d %b %Y, %H:%M')}: "
                    f"{item.yes_count}/8 positive symptoms; {recommendation}.",
                    styles["SmallBody"]
                ))

            if legacy_predictions:
                legacy_rows = [[
                    "Date", "Result", "Positive-class probability",
                    "Pregnancies", "Glucose", "BP", "BMI", "Age"
                ]]
                for item in legacy_predictions:
                    legacy_rows.append([
                        timezone.localtime(item.created_at).strftime("%d %b %Y"),
                        item.prediction_result,
                        f"{item.probability:.2f}%",
                        str(item.pregnancies),
                        f"{item.glucose:g}",
                        f"{item.blood_pressure:g}",
                        f"{item.bmi:g}",
                        str(item.age),
                    ])
                legacy_table = Table(
                    legacy_rows,
                    colWidths=[23 * mm, 30 * mm, 31 * mm, 18 * mm,
                               17 * mm, 15 * mm, 15 * mm, 12 * mm],
                    repeatRows=1
                )
                legacy_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f8ff")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#126e82")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 6.7),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dce8ec")),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]))
                story.append(legacy_table)

        appointments = list(
            patient.appointments.all().order_by("-scheduled_at")
        )
        if appointments:
            story.append(Paragraph(
                "Appointment and Follow-up History",
                styles["SectionHeading"]
            ))
            appointment_rows = [[
                "Date and time", "Appointment type", "Status"
            ]]
            for appointment in appointments:
                appointment_rows.append([
                    timezone.localtime(appointment.scheduled_at).strftime("%d %b %Y, %H:%M"),
                    appointment.get_appointment_type_display(),
                    appointment.get_status_display(),
                ])
            appointment_table = Table(
                appointment_rows,
                colWidths=[48 * mm, 75 * mm, 40 * mm],
                repeatRows=1
            )
            appointment_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f8ff")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#126e82")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dce8ec")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.append(appointment_table)

    story.append(Spacer(1, 12))
    story.append(Paragraph(
        "<b>Important medical disclaimer:</b> This document contains "
        "screening information and machine-learning estimates. A prediction "
        "is not a diagnosis and must not replace assessment, diagnostic "
        "testing, or treatment by a qualified healthcare professional.",
        styles["Disclaimer"]
    ))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "CONFIDENTIAL - Handle this patient information securely and share "
        "only with authorised recipients.",
        styles["SmallMuted"]
    ))

    def add_page_footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#dce8ec"))
        canvas.line(18 * mm, 14 * mm, A4[0] - 18 * mm, 14 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#66757c"))
        canvas.drawString(18 * mm, 9 * mm, "Diabetes Prediction System - Confidential")
        canvas.drawRightString(
            A4[0] - 18 * mm, 9 * mm, f"Page {doc.page}"
        )
        canvas.restoreState()

    document.build(
        story,
        onFirstPage=add_page_footer,
        onLaterPages=add_page_footer
    )

    buffer.seek(0)
    return buffer


@staff_member_required(login_url="admin_login")
def download_patient_report(request, patient_pk):
    """Download the complete patient history and risk progression PDF."""

    patient = get_object_or_404(Patient, pk=patient_pk)
    pdf_buffer = _generate_patient_pdf(patient)

    safe_patient_id = re.sub(
        r"[^A-Za-z0-9_-]", "_", patient.patient_id
    )
    response = HttpResponse(
        pdf_buffer.getvalue(),
        content_type="application/pdf"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="patient_report_{safe_patient_id}.pdf"'
    )
    return response


@staff_member_required(login_url="admin_login")
def download_visit_report(request, patient_pk, visit_pk):
    """Download a PDF containing one patient's selected visit only."""

    patient = get_object_or_404(Patient, pk=patient_pk)
    visit = get_object_or_404(
        PatientVisit,
        pk=visit_pk,
        patient=patient
    )
    pdf_buffer = _generate_patient_pdf(
        patient,
        selected_visit=visit
    )

    safe_patient_id = re.sub(
        r"[^A-Za-z0-9_-]", "_", patient.patient_id
    )
    filename = (
        f"patient_{safe_patient_id}_visit_{visit.visit_number}.pdf"
    )
    response = HttpResponse(
        pdf_buffer.getvalue(),
        content_type="application/pdf"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return response



@staff_member_required(login_url="admin_login")
def patient_profile(request, patient_pk):
    """Show one patient's visit timeline and historical records."""
    patient = Patient.objects.get(pk=patient_pk)
    visits = patient.visits.prefetch_related(
        "symptom_assessments", "predictions"
    ).order_by("visit_number")

    # Records created before visit tracking was introduced remain visible.
    legacy_assessments = patient.symptom_assessments.filter(
        visit__isnull=True
    ).order_by("created_at")
    legacy_predictions = patient.predictions.filter(
        visit__isnull=True
    ).order_by("created_at")

    # Build one graph position for every numbered visit.
    # The X-axis therefore represents the patient's visit number.
    # A visit without a prediction is kept as a gap (None), not removed.
    # probability stores the model's class-1 probability as a percentage.
    risk_chart_labels = []
    risk_chart_values = []

    for visit in visits:
        risk_chart_labels.append(f"Visit {visit.visit_number}")

        visit_predictions = list(
            visit.predictions.all().order_by("created_at", "pk")
        )

        if visit_predictions:
            # Normally there is one prediction per visit. If multiple
            # predictions exist, plot the latest one for that visit.
            latest_prediction = visit_predictions[-1]
            risk_chart_values.append(
                round(float(latest_prediction.probability), 2)
            )
        else:
            # Chart.js renders None as a gap, preserving visit numbering.
            risk_chart_values.append(None)

    return render(request, "patient_profile.html", {
        "patient": patient,
        "visits": visits,
        "legacy_assessments": legacy_assessments,
        "legacy_predictions": legacy_predictions,
        "total_visits": visits.count(),
        "risk_chart_labels": risk_chart_labels,
        "risk_chart_values": risk_chart_values,
        "appointments": patient.appointments.all().order_by("-scheduled_at"),
        "gender_choices": Patient.Gender.choices,
    })


@staff_member_required(login_url="admin_login")
@require_POST
def start_patient_visit(request, patient_pk):
    """Start a new screening visit for an existing patient."""
    patient = Patient.objects.get(pk=patient_pk)

    with transaction.atomic():
        visit = create_patient_visit(patient)

    request.session[PATIENT_SESSION_KEY] = patient.pk
    request.session[VISIT_SESSION_KEY] = visit.pk

    return redirect("symptoms")




# ============================================================
# APPOINTMENT AND FOLLOW-UP MANAGEMENT
# ============================================================

@staff_member_required(login_url="admin_login")
def appointment_list(request):
    """Show appointments and mark scheduled appointments overdue by 24 hours as missed."""

    # This check runs whenever an authorised administrator opens or reloads
    # the appointment dashboard. It does not require a paid scheduled task.
    now = timezone.now()
    overdue_cutoff = now - timezone.timedelta(hours=24)

    Appointment.objects.filter(
        status=Appointment.Status.SCHEDULED,
        scheduled_at__lte=overdue_cutoff,
    ).update(
        status=Appointment.Status.MISSED,
        updated_at=now,
    )

    search_query = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "").strip()

    appointments = Appointment.objects.select_related(
        "patient"
    ).order_by("scheduled_at", "pk")

    if search_query:
        appointments = appointments.filter(
            Q(patient__patient_id__icontains=search_query) |
            Q(patient__patient_name__icontains=search_query)
        )

    valid_statuses = {choice[0] for choice in Appointment.Status.choices}
    if status_filter in valid_statuses:
        appointments = appointments.filter(status=status_filter)
    else:
        status_filter = ""

    appointment_page = Paginator(appointments, 15).get_page(
        request.GET.get("page")
    )

    context = {
        "appointments": appointment_page,
        "search_query": search_query,
        "status_filter": status_filter,
        "status_choices": Appointment.Status.choices,
        "total_appointments": Appointment.objects.count(),
        "scheduled_count": Appointment.objects.filter(
            status=Appointment.Status.SCHEDULED
        ).count(),
        "completed_count": Appointment.objects.filter(
            status=Appointment.Status.COMPLETED
        ).count(),
        "missed_count": Appointment.objects.filter(
            status=Appointment.Status.MISSED
        ).count(),
    }

    return render(request, "appointment_list.html", context)


@staff_member_required(login_url="admin_login")
def schedule_appointment(request):
    """Schedule an appointment for an already registered patient."""

    patients = Patient.objects.all().order_by("patient_name")

    if request.method == "POST":
        patient_id = request.POST.get("patient_id", "").strip()
        scheduled_value = request.POST.get("scheduled_at", "").strip()
        appointment_type = request.POST.get("appointment_type", "").strip()
        notes = request.POST.get("notes", "").strip()

        context = {
            "patients": patients,
            "selected_patient_id": patient_id,
            "scheduled_at": scheduled_value,
            "appointment_type": appointment_type,
            "notes": notes,
            "appointment_types": Appointment.AppointmentType.choices,
        }

        # Match the entered patient ID against an existing patient.
        # Never create a new patient from the appointment form.
        patient = Patient.objects.filter(
            patient_id__iexact=patient_id
        ).first()

        if patient is None:
            context["error"] = (
                "No registered patient was found with that Patient ID. "
                "Please check the ID or register the patient first."
            )
            return render(request, "appointment_form.html", context)

        try:
            scheduled_at = datetime.strptime(
                scheduled_value, "%Y-%m-%dT%H:%M"
            )
            if timezone.is_aware(timezone.now()):
                scheduled_at = timezone.make_aware(
                    scheduled_at, timezone.get_current_timezone()
                )
        except (TypeError, ValueError):
            context["error"] = "Please enter a valid appointment date and time."
            return render(request, "appointment_form.html", context)

        valid_types = {
            choice[0] for choice in Appointment.AppointmentType.choices
        }
        if appointment_type not in valid_types:
            context["error"] = "Please select a valid appointment type."
            return render(request, "appointment_form.html", context)

        if scheduled_at <= timezone.now():
            context["error"] = "The appointment must be scheduled for a future date and time."
            return render(request, "appointment_form.html", context)

        if len(notes) > 2000:
            context["error"] = "Notes must not exceed 2,000 characters."
            return render(request, "appointment_form.html", context)

        appointment = Appointment.objects.create(
            patient=patient,
            scheduled_at=scheduled_at,
            appointment_type=appointment_type,
            notes=notes,
        )

        return redirect("appointment_detail", appointment_pk=appointment.pk)

    # The patient profile passes its database primary key in the query
    # string. Convert it to the human-readable Patient ID for the form.
    selected_patient_id = ""
    selected_patient_pk = request.GET.get("patient", "").strip()

    if selected_patient_pk:
        selected_patient = Patient.objects.filter(
            pk=selected_patient_pk
        ).first()
        if selected_patient:
            selected_patient_id = selected_patient.patient_id

    return render(request, "appointment_form.html", {
        "patients": patients,
        "appointment_types": Appointment.AppointmentType.choices,
        "selected_patient_id": selected_patient_id,
    })


@staff_member_required(login_url="admin_login")
def appointment_detail(request, appointment_pk):
    """Display an appointment and allow an administrator to update its status."""

    appointment = Appointment.objects.select_related("patient").filter(
        pk=appointment_pk
    ).first()

    if appointment is None:
        from django.http import Http404
        raise Http404("Appointment not found.")

    if request.method == "POST":
        new_status = request.POST.get("status", "").strip()
        valid_statuses = {
            choice[0] for choice in Appointment.Status.choices
        }

        if new_status not in valid_statuses:
            return render(request, "appointment_detail.html", {
                "appointment": appointment,
                "error": "Please select a valid appointment status.",
                "status_choices": Appointment.Status.choices,
            })

        appointment.status = new_status
        appointment.save(update_fields=["status", "updated_at"])

        return redirect("appointment_detail", appointment_pk=appointment.pk)

    return render(request, "appointment_detail.html", {
        "appointment": appointment,
        "status_choices": Appointment.Status.choices,
    })


# ============================================================
# ADMINISTRATOR PATIENT RECORDS DASHBOARD
# ============================================================

@staff_member_required(login_url="admin_login")
def patient_records(request):

    # --------------------------------------------------------
    # SEARCH AND FILTER
    # --------------------------------------------------------

    search_query = request.GET.get("q", "").strip()
    result_filter = request.GET.get("result", "").strip()

    # --------------------------------------------------------
    # PATIENT RECORDS
    # --------------------------------------------------------

    patients = Patient.objects.all().order_by("-created_at")

    if search_query:
        patients = patients.filter(
            Q(patient_id__icontains=search_query) |
            Q(patient_name__icontains=search_query)
        )

    # --------------------------------------------------------
    # PREDICTION RECORDS
    # --------------------------------------------------------

    predictions = PredictionRecord.objects.select_related(
        "patient"
    ).order_by("-created_at")

    if search_query:
        predictions = predictions.filter(
            Q(patient__patient_id__icontains=search_query) |
            Q(patient__patient_name__icontains=search_query)
        )

    if result_filter:
        predictions = predictions.filter(
            prediction_result=result_filter
        )

    # --------------------------------------------------------
    # SYMPTOM ASSESSMENTS
    # --------------------------------------------------------

    assessments = SymptomAssessment.objects.select_related(
        "patient"
    ).order_by("-created_at")

    if search_query:
        assessments = assessments.filter(
            Q(patient__patient_id__icontains=search_query) |
            Q(patient__patient_name__icontains=search_query)
        )

    # --------------------------------------------------------
    # PAGINATION
    # --------------------------------------------------------

    patient_page = Paginator(patients, 10).get_page(
        request.GET.get("patients_page")
    )

    prediction_page = Paginator(predictions, 10).get_page(
        request.GET.get("predictions_page")
    )

    assessment_page = Paginator(assessments, 10).get_page(
        request.GET.get("assessments_page")
    )

    # --------------------------------------------------------
    # FORMAT PREDICTION RESULTS
    # --------------------------------------------------------

    for record in prediction_page:

        if record.prediction_result == "Higher Predicted Risk":

            record.display_result = "Positive"

            # Stored probability is the probability of class 1.
            record.display_probability = record.probability

        elif record.prediction_result == "Lower Predicted Risk":

            record.display_result = "Negative"

            # For a negative prediction, display class 0 probability.
            record.display_probability = round(
                100 - record.probability, 2
            )

        else:

            record.display_result = "N/A"
            record.display_probability = None

    # --------------------------------------------------------
    # FORMAT SYMPTOM ASSESSMENTS
    # --------------------------------------------------------

    for assessment in assessment_page:

        assessment.symptom_percentage = round(
            (assessment.yes_count / 8) * 100, 1
        )

    # --------------------------------------------------------
    # CUMULATIVE POSITIVE PREDICTION GRAPH
    # Uses all prediction records, independent of table filters
    # and pagination. Records are counted chronologically.
    # --------------------------------------------------------

    all_prediction_results = (
        PredictionRecord.objects
        .order_by("created_at", "pk")
        .values_list("prediction_result", flat=True)
    )

    chart_labels = []
    cumulative_positive_cases = []
    positive_count = 0

    for evaluation_number, prediction_result in enumerate(
        all_prediction_results, start=1
    ):
        if prediction_result == "Higher Predicted Risk":
            positive_count += 1

        chart_labels.append(evaluation_number)
        cumulative_positive_cases.append(positive_count)

    # --------------------------------------------------------
    # DASHBOARD STATISTICS
    # --------------------------------------------------------

    context = {
        "total_patients": Patient.objects.count(),
        "total_predictions": PredictionRecord.objects.count(),
        "total_assessments": SymptomAssessment.objects.count(),

        "chart_labels": chart_labels,
        "cumulative_positive_cases": cumulative_positive_cases,

        "patients": patient_page,
        "predictions": prediction_page,
        "assessments": assessment_page,

        "search_query": search_query,
        "result_filter": result_filter,
    }

    return render(
        request,
        "records.html",
        context
    )
