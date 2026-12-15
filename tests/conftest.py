import importlib.util
import os
import pathlib

import boto3
import pytest
from moto import mock_aws

ROOT = pathlib.Path(__file__).resolve().parents[1]
API_KEY_PARAMETER = "/url-shortener/api-key"
API_KEY = "test-key-" + "x" * 40

os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["TABLE_NAME"] = "links-test"
os.environ["DEFAULT_TTL_DAYS"] = "30"
os.environ["API_KEY_PARAMETER"] = API_KEY_PARAMETER


def load_module(name: str):
    """Every handler is called app.py, so load each from its own path."""
    path = ROOT / "src" / name / "app.py"
    spec = importlib.util.spec_from_file_location(f"{name}_app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def aws():
    with mock_aws():
        yield


@pytest.fixture
def table(aws):
    return boto3.resource("dynamodb").create_table(
        TableName="links-test",
        KeySchema=[{"AttributeName": "code", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "code", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture
def api_key(aws):
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value=API_KEY, Type="SecureString")
    return API_KEY


@pytest.fixture
def create_app(table):
    return load_module("create")


@pytest.fixture
def redirect_app(table):
    return load_module("redirect")


@pytest.fixture
def authorizer_app(aws):
    return load_module("authorizer")
