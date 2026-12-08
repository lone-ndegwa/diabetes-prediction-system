"""
URL configuration for diabetesfront project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path
from . import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path("", views.home, name="home"),
    path("login/", views.admin_login, name="admin_login"),
    path("logout/", views.admin_logout, name="admin_logout"),
    path("dashboard/", views.admin_dashboard, name="admin_dashboard"),
    path("predict/", views.predict, name="predict"),
    path("predict/result", views.result),
    path('result/', views.result, name='result'),
    path("symptoms/", views.symptoms, name="symptoms"),
    path("recommendations/", views.recommendations, name="recommendations"),
    path("records/", views.patient_records, name="patient_records"),
    path("patients/", views.patient_management, name="patient_management"),
    path("patients/gender-management/", views.patient_gender_management, name="patient_gender_management"),
    path("patients/<int:patient_pk>/gender/", views.update_patient_gender, name="update_patient_gender"),
    path("patients/<int:patient_pk>/report/", views.download_patient_report, name="download_patient_report"),
    path("patients/<int:patient_pk>/visits/<int:visit_pk>/report/", views.download_visit_report, name="download_visit_report"),
    path("patients/<int:patient_pk>/", views.patient_profile, name="patient_profile"),
    path("patients/<int:patient_pk>/start-visit/", views.start_patient_visit, name="start_patient_visit"),
    path("appointments/", views.appointment_list, name="appointment_list"),
    path("appointments/schedule/", views.schedule_appointment, name="schedule_appointment"),
    path("appointments/<int:appointment_pk>/", views.appointment_detail, name="appointment_detail"),
]
