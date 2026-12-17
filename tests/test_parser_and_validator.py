"""Unit tests for PyCast strict parser and semantic validator."""

import pytest

from pycast.application.compiler import PyCastCompiler
from pycast.domain.errors import TypeCheckError, UnsupportedSyntaxError, ValidationError


def test_accepts_strictly_typed_fastapi_and_pydantic_module() -> None:
    """Valid FastAPI + Pydantic code with strict types passes check."""
    source = """
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()

class Item(BaseModel):
    id: int
    title: str = Field(..., min_length=1, max_length=100)
    price: float = Field(..., gt=0)
    tags: list[str]
    note: str | None = None

@app.post("/items", status_code=201)
async def create_item(item: Item) -> Item:
    if item.id <= 0:
        raise HTTPException(status_code=400, detail="Invalid id")
    return item
"""
    compiler = PyCastCompiler()
    module = compiler.check_source(source)

    assert len(module.models) == 1
    assert module.models[0].name == "Item"
    assert len(module.routes) == 1
    assert module.routes[0].status_code == 201


@pytest.mark.parametrize(
    ("source", "expected_error"),
    [
        (
            "def add(a, b: int) -> int:\n    return a + b\n",
            "Parameter 'a' in function 'add' is missing a type annotation",
        ),
        (
            "def add(a: int, b: int):\n    return a + b\n",
            "Function 'add' is missing a return type annotation",
        ),
        (
            "def compute(x: int) -> int:\n    y = x + 1\n    return y\n",
            "Variable 'y' must have an explicit type annotation",
        ),
        (
            "from typing import Any\ndef f(x: Any) -> int:\n    return 1\n",
            "Dynamic type 'Any' is forbidden",
        ),
        (
            "def f(items: list) -> int:\n    return len(items)\n",
            "Generic type 'list' must specify type parameters",
        ),
        (
            "class Plain:\n    x: int\n",
            "must inherit from Pydantic 'BaseModel'",
        ),
        (
            "from pydantic import BaseModel\nclass Bad(BaseModel):\n    x = 1\n",
            "contains an untyped attribute",
        ),
        (
            "def f(x: int | str) -> int:\n    return 1\n",
            "Union types are only supported as Optional",
        ),
    ],
)
def test_rejects_untyped_or_dynamic_type_annotations(source: str, expected_error: str) -> None:
    """Compiler fails with TypeCheckError when strict typing is violated."""
    compiler = PyCastCompiler()
    with pytest.raises(TypeCheckError, match=expected_error):
        compiler.check_source(source)


@pytest.mark.parametrize(
    ("source", "expected_error"),
    [
        (
            "def hack(code: str) -> int:\n    eval(code)\n    return 1\n",
            "Dynamic builtin 'eval\\(\\)' is forbidden",
        ),
        (
            "def dyn(x: str) -> str:\n    getattr(x, 'upper')\n    return x\n",
            "Dynamic builtin 'getattr\\(\\)' is forbidden",
        ),
        (
            "import pandas\ndef f() -> int:\n    return 1\n",
            "Unsupported import 'pandas'",
        ),
        (
            "def f(*args: int) -> int:\n    return 1\n",
            "cannot use \\*args",
        ),
        (
            "def broken( -> int:\n    return 1\n",
            "Python syntax error",
        ),
    ],
)
def test_rejects_dynamic_and_unsupported_syntax(source: str, expected_error: str) -> None:
    """Compiler fails with UnsupportedSyntaxError for dynamic Python constructs."""
    compiler = PyCastCompiler()
    with pytest.raises(UnsupportedSyntaxError, match=expected_error):
        compiler.check_source(source)


def test_rejects_unknown_model_reference() -> None:
    """Validator fails when a referenced custom type is not a defined BaseModel."""
    source = """
def get_user() -> MissingModel:
    return MissingModel()
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="Unknown type 'MissingModel'"):
        compiler.check_source(source)


def test_rejects_missing_path_param_in_route_handler() -> None:
    """Validator fails when route path placeholder is absent from handler signature."""
    source = """
from fastapi import FastAPI
app = FastAPI()

@app.get("/users/{user_id}")
async def get_user() -> str:
    return "ok"
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="Path parameter '\\{user_id\\}'"):
        compiler.check_source(source)


def test_rejects_body_model_on_get_route() -> None:
    """Validator enforces REST semantics by disallowing JSON bodies on GET."""
    source = """
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

class Payload(BaseModel):
    name: str

@app.get("/items")
async def list_items(payload: Payload) -> str:
    return payload.name
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="cannot accept a JSON body model"):
        compiler.check_source(source)


def test_rejects_rust_reserved_keyword_identifier() -> None:
    """Validator rejects Python identifiers that collide with Rust keywords."""
    source = """
from pydantic import BaseModel

class Payload(BaseModel):
    type: str
"""
    compiler = PyCastCompiler()
    with pytest.raises(ValidationError, match="reserved Rust keyword"):
        compiler.check_source(source)
