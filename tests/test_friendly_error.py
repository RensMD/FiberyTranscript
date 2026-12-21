"""Tests for _friendly_error's handling of Gemini API errors."""

from google.genai.errors import ClientError, ServerError

from app import _friendly_error


def _gemini_error(cls, code, message, status):
    return cls(code, {"error": {"code": code, "message": message, "status": status}})


def test_credits_depleted_shows_googles_message():
    e = _gemini_error(
        ClientError, 402,
        "Your prepayment credits are depleted. Please go to AI Studio at "
        "https://ai.studio/projects to manage your project and billing.",
        "RESOURCE_EXHAUSTED",
    )
    assert _friendly_error(e) == (
        "Gemini (402): Your prepayment credits are depleted. Please go to AI Studio at "
        "https://ai.studio/projects to manage your project and billing."
    )


def test_message_mentioning_generate_content_is_not_reported_as_rate_limit():
    e = _gemini_error(
        ClientError, 404,
        "models/gemini-x is not found for API version v1beta, "
        "or is not supported for generateContent.",
        "NOT_FOUND",
    )
    assert _friendly_error(e).startswith("Gemini (404): models/gemini-x is not found")


def test_gemini_server_error_is_temporary():
    e = _gemini_error(ServerError, 503, "The model is overloaded.", "UNAVAILABLE")
    assert _friendly_error(e) == "Gemini temporarily unavailable. Try again later."


def test_non_gemini_errors_unchanged():
    assert _friendly_error(ConnectionError("boom")) == (
        "Could not connect to the server. Check your internet connection."
    )


def _http_error(status, url):
    import requests

    response = requests.Response()
    response.status_code = status
    response.url = url
    response.reason = "Internal Server Error"
    return requests.HTTPError(
        f"{status} Server Error: Internal Server Error for url: {url}", response=response
    )


def test_fibery_500_is_not_blamed_on_gemini():
    e = _http_error(500, "https://example.fibery.io/api/documents/commands?format=html")
    assert _friendly_error(e) == "Fibery server error (HTTP 500). Try again later."


def test_fibery_404_keeps_meeting_not_found_wording():
    e = _http_error(404, "https://example.fibery.io/api/commands")
    assert "not found" in _friendly_error(e)


def test_unknown_host_500_names_no_service():
    e = _http_error(502, "https://example.com/x")
    assert _friendly_error(e) == "Server error (HTTP 502). Try again later."
