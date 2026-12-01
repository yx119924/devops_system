# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path("sso-token/", views.sso_token, name="lobster-sso-token"),
    path("jump/", views.jump, name="lobster-jump"),
    path("diagnose/", views.sso_diagnose, name="lobster-diagnose"),
]
