"""Minimal single-file Django + DRF benchmark app equivalent to fastapi_app."""

import os

import django
from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.urls import path

if not settings.configured:
    settings.configure(
        DEBUG=False,
        SECRET_KEY=os.environ.get("SECRET_KEY", "benchmark-secret-key"),
        ROOT_URLCONF=__name__,
        ALLOWED_HOSTS=["*"],
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "rest_framework"],
        REST_FRAMEWORK={
            "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
            "DEFAULT_AUTHENTICATION_CLASSES": [],
            "DEFAULT_PERMISSION_CLASSES": [],
        },
    )
    django.setup()


def _create_compute_view() -> object:
    """Build DRF compute endpoint after Django settings initialization."""
    from rest_framework import serializers
    from rest_framework.decorators import api_view
    from rest_framework.response import Response

    class ComputeSerializer(serializers.Serializer):
        """DRF benchmark input serializer."""

        n = serializers.IntegerField(min_value=1, max_value=5000)
        label = serializers.CharField(min_length=1, max_length=64)

    @api_view(["POST"])
    def compute(request: object) -> Response:
        """Compute the same deterministic CPU sum under DRF."""
        ser = ComputeSerializer(data=getattr(request, "data", {}))
        ser.is_valid(raise_exception=True)
        n: int = ser.validated_data["n"]
        label: str = ser.validated_data["label"]
        total = 0
        for i in range(n):
            total += i * 3
        return Response({"label": label.upper(), "checksum": total})

    return compute


urlpatterns = [path("compute", _create_compute_view())]
application = get_wsgi_application()
