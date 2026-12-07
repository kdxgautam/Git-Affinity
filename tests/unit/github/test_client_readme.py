"""README fetching: raw media type, base64 JSON fallback, 404 and size cap."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from git_affinity.errors import MalformedResponseError, NotFoundError
from git_affinity.schemas.domain import ReadmeStatus
from tests.fixtures.factories import SAMPLE_README_MD
from tests.unit.github.support import BuildClient, ChunkedStream, json_response, sequence

RAW_TYPE = {"content-type": "application/vnd.github.raw; charset=utf-8"}
MAX = 1024  # smallest README_MAX_BYTES Settings allows


def _payload(size: int) -> bytes:
    return bytes((i * 7 + 3) % 256 for i in range(size))


def _envelope(data: bytes) -> dict[str, str | int]:
    # GitHub wraps base64 content with newlines (here every 76 chars).
    return {
        "name": "README.md",
        "path": "README.md",
        "size": len(data),
        "encoding": "base64",
        "content": base64.encodebytes(data).decode("ascii"),
    }


async def test_raw_readme_present(build_client: BuildClient) -> None:
    body = SAMPLE_README_MD.encode()
    client, recorder, _ = build_client(
        sequence(httpx.Response(200, content=body, headers=RAW_TYPE))
    )
    result = await client.get_readme("acme-labs", "widget")
    request = recorder.requests[0]
    assert request.url.path == "/repos/acme-labs/widget/readme"
    assert request.headers["Accept"] == "application/vnd.github.raw+json"
    assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert result.status is ReadmeStatus.PRESENT
    assert result.content == body
    assert result.encoding == "raw"
    assert result.downloaded_bytes == len(body)


async def test_base64_json_readme_decoded(build_client: BuildClient) -> None:
    body = SAMPLE_README_MD.encode()
    client, _, _ = build_client(sequence(json_response(200, _envelope(body))))
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.PRESENT
    assert result.content == body
    assert result.encoding == "base64"
    assert result.downloaded_bytes > len(body)


async def test_readme_404_is_missing(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(sequence(json_response(404, {"message": "Not Found"})))
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.MISSING
    assert result.content is None
    assert recorder.calls == 1
    assert fake.sleeps == []
    assert client.stats.failed_requests == 0


async def test_readme_410_still_raises(build_client: BuildClient) -> None:
    client, _, _ = build_client(sequence(json_response(410, {"message": "Gone"})))
    with pytest.raises(NotFoundError):
        await client.get_readme("acme-labs", "widget")


async def test_readme_5xx_retried(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(
        sequence(httpx.Response(502), httpx.Response(200, content=b"# hi", headers=RAW_TYPE))
    )
    result = await client.get_readme("acme-labs", "widget")
    assert result.content == b"# hi"
    assert recorder.calls == 2


async def test_oversized_raw_readme_truncated_and_download_stopped(
    build_client: BuildClient,
) -> None:
    data = _payload(20_000)
    stream = ChunkedStream(data, chunk_size=256)
    client, _, _ = build_client(
        sequence(httpx.Response(200, headers=RAW_TYPE, stream=stream)), readme_max_bytes=MAX
    )
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.TRUNCATED
    assert result.content == data[:MAX]
    assert result.encoding == "raw"
    assert stream.yielded < len(data)  # reading stopped early
    assert MAX < result.downloaded_bytes <= MAX + 256


async def test_readme_exactly_at_limit_is_present(build_client: BuildClient) -> None:
    data = _payload(MAX)
    client, _, _ = build_client(
        sequence(httpx.Response(200, headers=RAW_TYPE, stream=ChunkedStream(data, 100))),
        readme_max_bytes=MAX,
    )
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.PRESENT
    assert result.content == data


async def test_oversized_base64_readme_truncated(build_client: BuildClient) -> None:
    data = _payload(5_000)  # envelope fits the JSON read limit; decoded is too big
    client, _, _ = build_client(sequence(json_response(200, _envelope(data))), readme_max_bytes=MAX)
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.TRUNCATED
    assert result.content == data[:MAX]
    assert result.encoding == "base64"


async def test_huge_base64_envelope_decodes_prefix(build_client: BuildClient) -> None:
    data = _payload(200_000)  # envelope (~270 KB) exceeds the JSON read limit (~66 KB)
    body = json.dumps(_envelope(data)).encode()
    stream = ChunkedStream(body, chunk_size=4096)
    client, _, _ = build_client(
        sequence(httpx.Response(200, headers={"content-type": "application/json"}, stream=stream)),
        readme_max_bytes=MAX,
    )
    result = await client.get_readme("acme-labs", "widget")
    assert result.status is ReadmeStatus.TRUNCATED
    assert result.content == data[:MAX]
    assert result.encoding == "base64"
    assert stream.yielded < len(body)
    assert result.downloaded_bytes == stream.yielded


@pytest.mark.parametrize(
    "payload",
    [
        {"encoding": "none", "content": ""},
        {"encoding": "base64"},
        {"encoding": "base64", "content": "!!!not base64!!!"},
        ["not", "an", "object"],
    ],
)
async def test_bad_json_readme_is_malformed(build_client: BuildClient, payload: object) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, payload)))
    with pytest.raises(MalformedResponseError):
        await client.get_readme("acme-labs", "widget")
    assert recorder.calls == 1
