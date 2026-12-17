"""Pure Django REST Framework API compiled natively to Rust (Axum + Serde) via PyCast."""

from django.urls import path
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ViewSet


class PatientSerializer(serializers.Serializer):
    """DRF Serializer with declarative CharField, IntegerField, and EmailField constraints."""

    name = serializers.CharField(min_length=2, max_length=80)
    age = serializers.IntegerField(min_value=0, max_value=130)
    email = serializers.EmailField()
    notes = serializers.CharField(required=False)


class NoteSerializer(serializers.Serializer):
    """DRF Serializer for clinical notes."""

    id = serializers.IntegerField(min_value=1)
    text = serializers.CharField(min_length=1, max_length=200)


@api_view(["GET"])
def health_view(request) -> str:
    """Public DRF health endpoint."""
    return Response("drf-ok")


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def protected_ping(request) -> str:
    """JWT-protected DRF endpoint enforcing IsAuthenticated."""
    return Response("authenticated")


class PatientAPIView(APIView):
    """DRF class-based APIView handling GET and POST on the same path."""

    def get(self, request) -> list[str]:
        """List sample patient names."""
        names: list[str] = ["Ada Lovelace", "Grace Hopper"]
        return Response(names)

    def post(self, request, payload: PatientSerializer) -> PatientSerializer:
        """Validate and create a patient with HTTP 201."""
        if payload.age == 0:
            raise ValidationError("Age must be greater than zero")
        return Response(payload, status=status.HTTP_201_CREATED)


class NoteViewSet(ViewSet):
    """DRF ViewSet automatically expanded into RESTful Axum routes."""

    def list(self, request) -> list[NoteSerializer]:
        """List sample clinical notes."""
        items: list[NoteSerializer] = [NoteSerializer(id=1, text="Initial checkup")]
        return Response(items)

    def retrieve(self, request, pk: int) -> NoteSerializer:
        """Retrieve a note by numeric primary key."""
        if pk <= 0:
            raise NotFound("Note not found")
        return Response(NoteSerializer(id=pk, text=f"Note #{pk}"))


urlpatterns = [
    path("api/health/", health_view),
    path("api/protected/", protected_ping),
    path("api/patients/", PatientAPIView.as_view()),
    path("api/notes/", NoteViewSet.as_view()),
]
