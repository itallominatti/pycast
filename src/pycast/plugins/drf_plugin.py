"""Comprehensive Django REST Framework (DRF) plugin for PyCast."""

import re

DRF_STATUS_CODES: dict[str, int] = {
    "HTTP_200_OK": 200,
    "HTTP_201_CREATED": 201,
    "HTTP_202_ACCEPTED": 202,
    "HTTP_204_NO_CONTENT": 204,
    "HTTP_400_BAD_REQUEST": 400,
    "HTTP_401_UNAUTHORIZED": 401,
    "HTTP_403_FORBIDDEN": 403,
    "HTTP_404_NOT_FOUND": 404,
    "HTTP_409_CONFLICT": 409,
    "HTTP_422_UNPROCESSABLE_ENTITY": 422,
    "HTTP_500_INTERNAL_SERVER_ERROR": 500,
}

DRF_EXCEPTION_STATUS: dict[str, int] = {
    "ValidationError": 400,
    "AuthenticationFailed": 401,
    "NotAuthenticated": 401,
    "PermissionDenied": 403,
    "NotFound": 404,
    "APIException": 500,
}

DRF_FIELD_TYPE_MAP: dict[str, str] = {
    "CharField": "str",
    "TextField": "str",
    "SlugField": "str",
    "URLField": "str",
    "IntegerField": "int",
    "BigIntegerField": "int",
    "PositiveIntegerField": "int",
    "AutoField": "int",
    "BigAutoField": "int",
    "ForeignKey": "int",
    "OneToOneField": "int",
    "FloatField": "float",
    "BooleanField": "bool",
    "EmailField": "EmailStr",
    "UUIDField": "UUID",
    "DateTimeField": "datetime",
    "DateField": "datetime",
    "DecimalField": "Decimal",
}

DJANGO_PATH_CONVERTER = re.compile(r"<(?:[a-zA-Z_]+:)?([a-zA-Z_][a-zA-Z0-9_]*)>")


def normalize_django_path(django_path: str) -> str:
    """Convert Django URL pattern ('users/<int:pk>/') to FastAPI/PyCast ('/users/{pk}')."""
    converted = DJANGO_PATH_CONVERTER.sub(r"{\1}", django_path)
    stripped = converted.strip("/")
    return f"/{stripped}" if stripped else "/"


class DrfPlugin:
    """Compiles Django REST Framework Serializers, Views, ViewSets, and urlpatterns to Rust."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "drf"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock django and rest_framework imports."""
        return frozenset({"django", "rest_framework"})

    def cargo_dependencies(self) -> dict[str, str]:
        """DRF routes reuse Axum, Tokio, Serde, and optional jsonwebtoken via core features."""
        return {}

    def rust_imports(self) -> tuple[str, ...]:
        """No extra Rust imports required beyond Axum/Serde."""
        return ()

    def rust_helpers(self) -> str:
        """No extra Rust helpers required beyond core JWT and AppError."""
        return ""

    def map_type(self, type_name: str) -> str | None:
        """DRF Serializers map through standard ModelIR structs."""
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate DRF Response(data, ...) into the inner payload expression."""
        if callee == "Response" and args:
            return args[0]
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No DRF-specific receiver method overrides required."""
        return None


DrfSubsetPlugin = DrfPlugin
