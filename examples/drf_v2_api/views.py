"""DRF v2 showcase: DefaultRouter, @action, Throttling (429), request.*, SerializerMethodField."""

from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import action, api_view, throttle_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.routers import DefaultRouter
from rest_framework.throttling import UserRateThrottle
from rest_framework.viewsets import ModelViewSet, ViewSet


class StandardPagination(PageNumberPagination):
    """DRF pagination config."""

    page_size = 10


class BurstThrottle(UserRateThrottle):
    """Strict 2 requests/minute rate limit compiled to Rust."""

    rate = "2/min"


class DoctorSerializer(serializers.Serializer):
    """DRF Serializer with SerializerMethodField."""

    id = serializers.IntegerField(min_value=1)
    name = serializers.CharField(min_length=2, max_length=80)
    label = serializers.SerializerMethodField()

    def get_label(self) -> str:
        """Compute formatted display label."""
        return f"Dr. {self.name}"


class PatientRowSerializer(serializers.Serializer):
    """SQLx-backed serializer for ModelViewSet auto-CRUD."""

    id = serializers.IntegerField()
    name = serializers.CharField()


@api_view(["GET"])
@throttle_classes([BurstThrottle])
def inspect_request(request) -> str:
    """Inspect request.user, request.query_params, and request.META."""
    who: str = request.user
    query: str = request.query_params.get("q", "none")
    tenant: str = request.META.get("HTTP_X_TENANT", "default")
    return Response(f"{who}|{query}|{tenant}")


class DoctorViewSet(ViewSet):
    """DRF ViewSet with custom detail and collection @action endpoints."""

    def list(self, request) -> list[DoctorSerializer]:
        """List doctors."""
        doc: DoctorSerializer = DoctorSerializer(id=1, name="House")
        items: list[DoctorSerializer] = [doc]
        return Response(items)

    @action(detail=True, methods=["post"], url_path="archive")
    def archive_doctor(self, request, pk: int) -> str:
        """Custom detail action mounted at /doctors/:pk/archive."""
        return Response(f"archived-{pk}")

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request) -> str:
        """Custom collection action mounted at /doctors/summary."""
        return Response("doctors-summary")


class PatientModelViewSet(ModelViewSet):
    """Auto-synthesizes SQLx list/retrieve/destroy routes from serializer_class."""

    serializer_class = PatientRowSerializer
    table_name = "patients"
    pagination_class = StandardPagination


router = DefaultRouter()
router.register("doctors", DoctorViewSet)
router.register("patients", PatientModelViewSet)

urlpatterns = [
    path("api/inspect/", inspect_request),
] + router.urls
