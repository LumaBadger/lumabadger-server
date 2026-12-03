"""Tests for the generated OpenAPI document."""

from pathlib import Path
from typing import Any

import yaml

from openvideo_server.config import AppConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"


def _app(tmp_path: Path):
    source_path = tmp_path / "media"
    source_path.mkdir()
    return create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )


def _resolved_response(
    document: dict[str, Any], response: dict[str, Any]
) -> dict[str, Any]:
    if "$ref" in response:
        name = response["$ref"].rsplit("/", 1)[-1]
        return document["components"]["responses"][name]
    return response


def test_generated_openapi_matches_contract_security_and_errors(
    tmp_path: Path,
) -> None:
    spec = _app(tmp_path).openapi()
    contract = yaml.safe_load(_CONTRACT_PATH.read_text())

    assert (
        spec["components"]["securitySchemes"]["bearerAuth"]
        == contract["components"]["securitySchemes"]["bearerAuth"]
    )
    assert spec["components"]["responses"] == contract["components"]["responses"]
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    for name in ("ErrorResponse", "ErrorDetail", "ValidationError"):
        assert (
            spec["components"]["schemas"][name]
            == contract["components"]["schemas"][name]
        )

    for path, path_item in contract["paths"].items():
        if path not in spec["paths"]:
            continue
        for method, contract_operation in path_item.items():
            if method not in _HTTP_METHODS:
                continue
            operation = spec["paths"][path][method]
            expected_security = contract_operation.get(
                "security", contract.get("security", [])
            )
            assert operation["security"] == expected_security
            assert all(
                not (
                    parameter.get("in") == "header"
                    and parameter.get("name", "").casefold() == "authorization"
                )
                for parameter in operation.get("parameters", [])
            )

            expected_errors = {
                status
                for status in contract_operation["responses"]
                if not str(status).startswith("2")
            }
            actual_errors = {
                status
                for status in operation["responses"]
                if not str(status).startswith("2")
            }
            assert actual_errors == expected_errors
            for status in expected_errors:
                assert _resolved_response(
                    spec, operation["responses"][status]
                ) == _resolved_response(
                    contract, contract_operation["responses"][status]
                )


def test_download_status_enum_matches_contract(tmp_path: Path) -> None:
    spec = _app(tmp_path).openapi()
    contract = yaml.safe_load(_CONTRACT_PATH.read_text())
    expected = ["queued", "converting", "ready", "failed", "canceled", "expired"]

    generated = spec["components"]["schemas"]["DownloadJobResponse"]["properties"][
        "status"
    ]
    documented = contract["components"]["schemas"]["DownloadJobResponse"]["properties"][
        "status"
    ]

    assert generated["type"] == documented["type"] == "string"
    assert generated["enum"] == documented["enum"] == expected
