# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path("jump/", views.jump, name="kvm-jump"),
    path("diagnose/", views.diagnose, name="kvm-diagnose"),
]
