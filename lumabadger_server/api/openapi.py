"""Runtime OpenAPI metadata for the public API."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})

_BEARER_AUTH: dict[str, Any] = {
    "type": "http",
    "scheme": "bearer",
    "bearerFormat": "opaque device token",
    "description": (
        "Send `Authorization: Bearer <client_token>`. Missing, malformed, or\n"
        "unknown tokens return 401 with `WWW-Authenticate: Bearer`.\n"
    ),
}

_ERROR_SCHEMAS: dict[str, Any] = {
    "ErrorResponse": {
        "type": "object",
        "required": ["error"],
        "additionalProperties": False,
        "properties": {
            "error": {"$ref": "#/components/schemas/ErrorDetail"},
        },
    },
    "ErrorDetail": {
        "type": "object",
        "required": ["code", "message", "details"],
        "additionalProperties": False,
        "properties": {
            "code": {
                "type": "string",
                "description": (
                    "Stable machine-readable error code. HTTP failures use lowercase\n"
                    "status-derived values; download failures preserve uppercase "
                    "domain\n"
                    "codes; request validation uses `validation_error`.\n"
                ),
            },
            "message": {"type": "string"},
            "details": {
                "description": (
                    "Always present. `null` when there is no additional detail; "
                    "an array\n"
                    "of validation errors for `validation_error`.\n"
                ),
                "oneOf": [
                    {"type": "null"},
                    {
                        "type": "array",
                        "items": {"$ref": "#/components/schemas/ValidationError"},
                    },
                ],
            },
        },
    },
    "ValidationError": {
        "type": "object",
        "required": ["loc", "msg", "type"],
        "properties": {
            "loc": {
                "type": "array",
                "items": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
            },
            "msg": {"type": "string"},
            "type": {"type": "string"},
            "input": {},
            "ctx": {"type": "object", "additionalProperties": True},
        },
    },
}


def _json_response(
    description: str,
    *,
    headers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "description": description,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorResponse"}
            }
        },
    }
    if headers is not None:
        response["headers"] = headers
    return response


_RETRY_AFTER = {"Retry-After": {"schema": {"type": "string"}}}

_COMPONENT_RESPONSES: dict[str, Any] = {
    "Unauthorized": {
        **_json_response("Missing, malformed, or unknown bearer token"),
        "headers": {"WWW-Authenticate": {"schema": {"type": "string"}}},
    },
    "Forbidden": _json_response(
        "Loopback-only, remote-access, or path-sandbox violation, or an\n"
        "operating-system privacy denial. On macOS, a launchd-started server\n"
        "cannot raise a consent prompt for `~/Desktop`, `~/Documents`,\n"
        "`~/Downloads`, or the Photos library; the response names the server\n"
        "binary that needs Full Disk Access.\n"
    ),
    "NotFound": _json_response("Requested resource was not found"),
    "ValidationError": _json_response("FastAPI request validation failure"),
    "RangeNotSatisfiable": {
        **_json_response("Requested byte range is not satisfiable"),
        "headers": {"Content-Range": {"schema": {"type": "string"}}},
    },
    "ServiceUnavailable": {
        **_json_response("Required media tooling or transcoding is unavailable"),
        "headers": _RETRY_AFTER,
    },
}

_ERROR_RESPONSES: dict[str, Any] = {
    "401_error": {"$ref": "#/components/responses/Unauthorized"},
    "401_invalid_or_expired_pairing_pin": _json_response(
        "Invalid or expired pairing PIN"
    ),
    "403_error": {"$ref": "#/components/responses/Forbidden"},
    "403_request_did_not_originate_from_the_server_host": _json_response(
        "Request did not originate from the server host"
    ),
    "404_error": {"$ref": "#/components/responses/NotFound"},
    "404_device_not_found": _json_response("Device not found"),
    "404_playback_session_not_found": _json_response("Playback session not found"),
    "404_hls_segment_or_session_not_found": _json_response(
        "HLS segment or session not found"
    ),
    "404_history_entry_not_found": _json_response("History entry not found"),
    "404_download_job_not_found": _json_response("Download job not found"),
    "409_artifact_is_not_ready_error_code_is_the_download_error_code": {
        **_json_response(
            "Artifact is not ready; `error.code` is the download error code"
        ),
        "headers": _RETRY_AFTER,
    },
    "409_job_is_not_ready_to_acknowledge": _json_response(
        "Job is not ready to acknowledge"
    ),
    "410_download_has_expired": _json_response("Download has expired"),
    "410_download_or_artifact_has_expired": _json_response(
        "Download or artifact has expired"
    ),
    "415_direct_play_is_not_supported_for_this_file_type": _json_response(
        "Direct play is not supported for this file type"
    ),
    "415_thumbnails_are_not_available_for_this_file_type": _json_response(
        "Thumbnails are not available for this file type"
    ),
    "415_playback_is_not_supported_for_this_file": _json_response(
        "Playback is not supported for this file"
    ),
    "415_media_cannot_be_converted": _json_response("Media cannot be converted"),
    "416_error": {"$ref": "#/components/responses/RangeNotSatisfiable"},
    "422_error": {"$ref": "#/components/responses/ValidationError"},
    "422_validation_error_or_unprocessable_conversion_request": _json_response(
        "Validation error or unprocessable conversion request"
    ),
    "429_too_many_failed_pairing_attempts": {
        **_json_response("Too many failed pairing attempts"),
        "headers": _RETRY_AFTER,
    },
    "429_too_many_simultaneous_playback_sessions": {
        **_json_response("Too many simultaneous playback sessions"),
        "headers": _RETRY_AFTER,
    },
    "429_queue_or_per_device_conversion_limit_reached": {
        **_json_response("Queue or per-device conversion limit reached"),
        "headers": _RETRY_AFTER,
    },
    "502_hls_transcoding_failed": _json_response("HLS transcoding failed"),
    "503_error": {"$ref": "#/components/responses/ServiceUnavailable"},
}

_PUBLIC_OPERATIONS = {
    ("get", "/api/v1/server/info"),
    ("post", "/api/v1/auth/pin"),
    ("post", "/api/v1/auth/pair"),
}

_OPERATION_ERRORS: dict[tuple[str, str], dict[str, str]] = {
    ("get", "/api/v1/server/endpoints"): {"401": "401_error"},
    ("post", "/api/v1/auth/pin"): {
        "403": "403_request_did_not_originate_from_the_server_host"
    },
    ("post", "/api/v1/auth/pair"): {
        "401": "401_invalid_or_expired_pairing_pin",
        "422": "422_error",
        "429": "429_too_many_failed_pairing_attempts",
    },
    ("get", "/api/v1/auth/devices"): {"401": "401_error"},
    ("delete", "/api/v1/auth/devices/{device_id}"): {
        "401": "401_error",
        "404": "404_device_not_found",
    },
    ("get", "/api/v1/sources"): {"401": "401_error"},
    ("get", "/api/v1/sources/{source_id}/browse"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
    },
    ("get", "/api/v1/browse"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
    },
    ("get", "/api/v1/browse/{directory_id}"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
    },
    ("get", "/api/v1/media/{media_id}"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
        "503": "503_error",
    },
    ("get", "/api/v1/media/{media_id}/stream"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "415": "415_direct_play_is_not_supported_for_this_file_type",
        "416": "416_error",
    },
    ("get", "/api/v1/media/{media_id}/download"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
    },
    ("get", "/api/v1/download/{media_id}"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
    },
    ("get", "/api/v1/thumbnails/{media_id}.jpg"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "415": "415_thumbnails_are_not_available_for_this_file_type",
        "422": "422_error",
        "503": "503_error",
    },
    ("get", "/api/v1/thumbnails/{media_id}"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "415": "415_thumbnails_are_not_available_for_this_file_type",
        "422": "422_error",
        "503": "503_error",
    },
    ("post", "/api/v1/playback/session"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "415": "415_playback_is_not_supported_for_this_file",
        "422": "422_error",
        "429": "429_too_many_simultaneous_playback_sessions",
        "503": "503_error",
    },
    ("delete", "/api/v1/playback/{session_id}"): {
        "401": "401_error",
        "404": "404_playback_session_not_found",
    },
    ("get", "/api/v1/playback/{session_id}"): {
        "401": "401_error",
        "404": "404_playback_session_not_found",
        "502": "502_hls_transcoding_failed",
    },
    ("get", "/api/v1/playback/{session_id}/master.m3u8"): {
        "401": "401_error",
        "404": "404_playback_session_not_found",
        "502": "502_hls_transcoding_failed",
        "503": "503_error",
    },
    ("get", "/api/v1/playback/{session_id}/stream.m3u8"): {
        "401": "401_error",
        "404": "404_playback_session_not_found",
        "502": "502_hls_transcoding_failed",
        "503": "503_error",
    },
    ("get", "/api/v1/playback/{session_id}/{segment_name}"): {
        "401": "401_error",
        "404": "404_hls_segment_or_session_not_found",
        "502": "502_hls_transcoding_failed",
        "503": "503_error",
    },
    ("get", "/api/v1/subtitles/{media_id}/sidecar/{track_index}.vtt"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
        "503": "503_error",
    },
    ("get", "/api/v1/subtitles/{media_id}/{track_id}.vtt"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
        "503": "503_error",
    },
    ("put", "/api/v1/history/{media_id}"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "422": "422_error",
    },
    ("delete", "/api/v1/history/{media_id}"): {
        "401": "401_error",
        "404": "404_history_entry_not_found",
    },
    ("get", "/api/v1/history"): {"401": "401_error"},
    ("delete", "/api/v1/history"): {"401": "401_error"},
    ("post", "/api/v1/downloads"): {
        "401": "401_error",
        "403": "403_error",
        "404": "404_error",
        "415": "415_media_cannot_be_converted",
        "422": "422_validation_error_or_unprocessable_conversion_request",
        "429": "429_queue_or_per_device_conversion_limit_reached",
        "503": "503_error",
    },
    ("get", "/api/v1/downloads"): {"401": "401_error"},
    ("get", "/api/v1/downloads/{job_id}"): {
        "401": "401_error",
        "404": "404_download_job_not_found",
        "410": "410_download_has_expired",
    },
    ("delete", "/api/v1/downloads/{job_id}"): {
        "401": "401_error",
        "404": "404_download_job_not_found",
    },
    ("get", "/api/v1/downloads/{job_id}/file"): {
        "401": "401_error",
        "404": "404_download_job_not_found",
        "409": "409_artifact_is_not_ready_error_code_is_the_download_error_code",
        "410": "410_download_or_artifact_has_expired",
        "416": "416_error",
    },
    ("post", "/api/v1/downloads/{job_id}/acknowledge"): {
        "401": "401_error",
        "404": "404_download_job_not_found",
        "409": "409_job_is_not_ready_to_acknowledge",
        "410": "410_download_has_expired",
    },
}


def install_openapi(app: FastAPI) -> None:
    """Install an OpenAPI generator that includes auth and error responses."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {})["bearerAuth"] = _BEARER_AUTH
        components.setdefault("responses", {}).update(_COMPONENT_RESPONSES)
        schemas = components.setdefault("schemas", {})
        schemas.update(_ERROR_SCHEMAS)
        schemas.pop("HTTPValidationError", None)

        for path, path_item in schema.get("paths", {}).items():
            for method, operation in path_item.items():
                if method not in _HTTP_METHODS:
                    continue
                operation["security"] = (
                    [] if (method, path) in _PUBLIC_OPERATIONS else [{"bearerAuth": []}]
                )
                parameters = operation.get("parameters")
                if parameters:
                    operation["parameters"] = [
                        parameter
                        for parameter in parameters
                        if not (
                            parameter.get("in") == "header"
                            and parameter.get("name", "").casefold() == "authorization"
                        )
                    ]
                responses = operation.setdefault("responses", {})
                for status in list(responses):
                    if not str(status).startswith("2"):
                        del responses[status]
                for status, key in _OPERATION_ERRORS.get((method, path), {}).items():
                    responses[status] = _ERROR_RESPONSES[key]

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
