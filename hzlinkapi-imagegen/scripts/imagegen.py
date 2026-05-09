#!/usr/bin/env python3
"""Generate or edit images through hzLinkAPI gpt-image-2."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any


MODEL = "gpt-image-2"
DEFAULT_BASE_URL = "https://api.hzlinkapi.com"
DEFAULT_SIZE = "1024x1024"
DEFAULT_FORMAT = "png"
DEFAULT_USER_AGENT = "curl/8.7.1"
SUPPORTED_FORMATS = {"png", "jpg", "jpeg", "webp"}
OUTPUT_SUBDIR = Path("outputs") / "hzlinkapi-imagegen"


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = run(args)
    except ImagegenError as exc:
        result = {"ok": False, "error_type": exc.error_type, "message": exc.message}
    except Exception as exc:  # noqa: BLE001 - last-resort CLI boundary
        result = {
            "ok": False,
            "error_type": "unexpected_error",
            "message": f"图片生成脚本出现未预期错误：{exc}",
        }

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate or edit images through hzLinkAPI gpt-image-2."
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--prompt", required=True, help="Image prompt or edit instruction.")
    common.add_argument("--cwd", help="Current Codex workspace folder.")
    common.add_argument("--output-dir", help="Explicit output folder.")
    common.add_argument("--format", default=DEFAULT_FORMAT, help="png, jpg, jpeg, or webp.")
    common.add_argument("--size", default=DEFAULT_SIZE, help="Image size, e.g. 1024x1024.")
    common.add_argument("--n", type=int, default=1, help="Number of images to request.")
    common.add_argument("--api-key", help="API key override. Prefer environment variables.")
    common.add_argument("--base-url", help="hzLinkAPI base URL override.")
    common.add_argument("--quality", default="standard", help="Generation quality.")
    common.add_argument(
        "--mock-b64",
        help="Offline test hook: use this Base64 image instead of calling the API.",
    )

    subparsers = parser.add_subparsers(dest="mode", required=True)
    subparsers.add_parser("generate", parents=[common], help="Text-to-image generation.")
    edit_parser = subparsers.add_parser(
        "edit",
        parents=[common],
        help="Image-to-image or whole-image edit.",
    )
    edit_parser.add_argument("--image", required=True, help="Input image path.")
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    validate_common_args(args)
    if args.mock_b64:
        api_key = ""
        credential_source = "mock_b64"
    else:
        api_key, credential_source = resolve_api_key(args)
    output_dir = resolve_output_dir(args)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.mock_b64:
        data = [{"b64_json": args.mock_b64}]
    elif args.mode == "generate":
        data = request_generation(args, api_key)
    elif args.mode == "edit":
        data = request_edit(args, api_key)
    else:
        raise ImagegenError("invalid_mode", f"不支持的模式：{args.mode}")

    paths: list[str] = []
    markdown: list[str] = []
    folder_paths: list[str] = []
    folder_markdown: list[str] = []
    saved_markdown: list[str] = []
    warnings: list[str] = []
    for index, item in enumerate(data):
        b64_json = item.get("b64_json")
        if not b64_json:
            raise ImagegenError("missing_b64_json", "接口响应中没有找到 b64_json 图片数据，无法保存图片。")
        image_bytes = decode_image(b64_json)
        path, item_warnings = save_image(
            image_bytes=image_bytes,
            output_dir=output_dir,
            prompt=args.prompt,
            mode=args.mode,
            index=index,
            requested_format=normalize_format(args.format),
        )
        display_path = to_display_path(path)
        paths.append(display_path)
        markdown.append(to_markdown_image(display_path))
        folder_path = to_display_path(path.parent)
        folder_paths.append(folder_path)
        folder_markdown.append(to_markdown_link("打开文件夹", folder_path))
        saved_markdown.append(f"已保存到：{to_markdown_link(display_path, display_path)}")
        warnings.extend(item_warnings)

    result: dict[str, Any] = {
        "ok": True,
        "mode": args.mode,
        "model": MODEL,
        "credential_source": credential_source,
        "paths": paths,
        "markdown": markdown,
        "folder_paths": folder_paths,
        "folder_markdown": folder_markdown,
        "saved_markdown": saved_markdown,
    }
    if warnings:
        result["warnings"] = warnings
    return result


def validate_common_args(args: argparse.Namespace) -> None:
    if args.n < 1:
        raise ImagegenError("invalid_n", "生成数量必须大于等于 1。")
    if args.n > 4:
        raise ImagegenError("invalid_n", "第一版建议一次最多生成 4 张图片。")
    if normalize_format(args.format) not in SUPPORTED_FORMATS:
        raise ImagegenError("invalid_format", "输出格式仅支持 png、jpg、jpeg、webp。")
    if not re.fullmatch(r"\d+x\d+", args.size):
        raise ImagegenError("invalid_size", "图片尺寸应使用 1024x1024 这样的格式。")
    if args.mode == "edit":
        image = Path(args.image).expanduser()
        if not image.is_file():
            raise ImagegenError("image_not_found", "无法读取你添加的图片，请确认图片文件存在且格式受支持。")


def resolve_api_key(args: argparse.Namespace) -> tuple[str, str]:
    candidates = [
        ("--api-key", args.api_key),
        ("OPENAI_API_KEY", os.getenv("OPENAI_API_KEY")),
        ("HZLINKAPI_API_KEY", os.getenv("HZLINKAPI_API_KEY")),
    ]
    for source, value in candidates:
        if value:
            return value, source

    auth_key = read_codex_auth_json_key()
    if auth_key:
        return auth_key, "codex_auth_json"

    raise ImagegenError(
        "missing_api_key",
        "当前环境没有可用的 API Key。请确认 Codex 已通过 API Key 登录，或设置 OPENAI_API_KEY / HZLINKAPI_API_KEY。",
    )


def read_codex_auth_json_key() -> str | None:
    paths: list[Path] = []
    codex_home = os.getenv("CODEX_HOME")
    if codex_home:
        paths.append(Path(codex_home).expanduser() / "auth.json")
    paths.append(Path.home() / ".codex" / "auth.json")

    for path in paths:
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        value = data.get("OPENAI_API_KEY")
        if isinstance(value, str) and value:
            return value
    return None


def resolve_base_url(args: argparse.Namespace) -> str:
    base_url = args.base_url or os.getenv("HZLINKAPI_BASE_URL") or DEFAULT_BASE_URL
    return base_url.rstrip("/")


def resolve_output_dir(args: argparse.Namespace) -> Path:
    if args.output_dir:
        return Path(args.output_dir).expanduser()
    env_dir = os.getenv("HZLINKAPI_IMAGE_OUTPUT_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    cwd = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    return cwd / OUTPUT_SUBDIR


def request_generation(args: argparse.Namespace, api_key: str) -> list[dict[str, Any]]:
    url = f"{resolve_base_url(args)}/v1/images/generations"
    payload = {
        "model": MODEL,
        "prompt": args.prompt,
        "n": args.n,
        "size": args.size,
        "response_format": "b64_json",
        "quality": args.quality,
    }
    response = http_json("POST", url, api_key, payload)
    return extract_data(response)


def request_edit(args: argparse.Namespace, api_key: str) -> list[dict[str, Any]]:
    url = f"{resolve_base_url(args)}/v1/images/edits"
    fields = {
        "model": MODEL,
        "prompt": args.prompt,
        "n": str(args.n),
        "size": args.size,
        "response_format": "b64_json",
    }
    response = http_multipart("POST", url, api_key, fields, "image", Path(args.image).expanduser())
    return extract_data(response)


def http_json(method: str, url: str, api_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    if method.upper() == "POST":
        curl_response = send_json_with_curl(url, api_key, body)
        if curl_response is not None:
            return curl_response

    request = urllib.request.Request(
        url=url,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        },
    )
    return send_request(request)


def http_multipart(
    method: str,
    url: str,
    api_key: str,
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
) -> dict[str, Any]:
    boundary = f"----hzlinkapi-imagegen-{uuid.uuid4().hex}"
    body = build_multipart_body(boundary, fields, file_field, file_path)
    if method.upper() == "POST":
        curl_response = send_multipart_with_curl(url, api_key, fields, file_field, file_path)
        if curl_response is not None:
            return curl_response

    request = urllib.request.Request(
        url=url,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        },
    )
    return send_request(request)


def send_json_with_curl(url: str, api_key: str, body: bytes) -> dict[str, Any] | None:
    curl = find_curl()
    if not curl:
        return None
    with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
        tmp.write(body)
        tmp_path = tmp.name
    try:
        command = [
            curl,
            "-sS",
            "-X",
            "POST",
            url,
            "-H",
            f"Authorization: Bearer {api_key}",
            "-H",
            "Content-Type: application/json",
            "-H",
            "Accept: application/json",
            "-A",
            DEFAULT_USER_AGENT,
            "--data-binary",
            f"@{tmp_path}",
        ]
        return send_curl_request(command)
    finally:
        try:
            Path(tmp_path).unlink()
        except OSError:
            pass


def send_multipart_with_curl(
    url: str,
    api_key: str,
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
) -> dict[str, Any] | None:
    curl = find_curl()
    if not curl:
        return None
    command = [
        curl,
        "-sS",
        "-X",
        "POST",
        url,
        "-H",
        f"Authorization: Bearer {api_key}",
        "-H",
        "Accept: application/json",
        "-A",
        DEFAULT_USER_AGENT,
    ]
    for name, value in fields.items():
        command.extend(["-F", f"{name}={value}"])
    command.extend(["-F", f"{file_field}=@{file_path}"])
    return send_curl_request(command)


def find_curl() -> str | None:
    return shutil.which("curl.exe") or shutil.which("curl")


def send_curl_request(command: list[str]) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    raw = completed.stdout.strip()
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        detail = stderr or raw or f"curl exited with code {completed.returncode}"
        raise ImagegenError("network_error", f"连接 hzLinkAPI 失败：{detail}")
    if not raw:
        stderr = completed.stderr.strip()
        raise ImagegenError("invalid_response", f"接口返回为空。{stderr}")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ImagegenError("invalid_json", f"接口返回的内容不是有效 JSON：{raw[:500]}") from exc
    if not isinstance(parsed, dict):
        raise ImagegenError("invalid_response", "接口返回格式异常。")
    if "error" in parsed:
        raise api_error_from_response(400, raw)
    return parsed


def build_multipart_body(
    boundary: str,
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
) -> bytes:
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.extend(
            [
                f"--{boundary}\r\n".encode("utf-8"),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"),
                str(value).encode("utf-8"),
                b"\r\n",
            ]
        )

    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    parts.extend(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            (
                f'Content-Disposition: form-data; name="{file_field}"; '
                f'filename="{file_path.name}"\r\n'
            ).encode("utf-8"),
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
            file_path.read_bytes(),
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    return b"".join(parts)


def send_request(request: urllib.request.Request) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise api_error_from_response(exc.code, raw) from exc
    except urllib.error.URLError as exc:
        raise ImagegenError("network_error", f"连接 hzLinkAPI 失败：{exc.reason}") from exc

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ImagegenError("invalid_json", "接口返回的内容不是有效 JSON。") from exc
    if not isinstance(parsed, dict):
        raise ImagegenError("invalid_response", "接口返回格式异常。")
    return parsed


def api_error_from_response(status: int, raw: str) -> ImagegenError:
    message, code = parse_error(raw)
    lowered = message.lower()
    if status == 402 or "quota" in lowered or "balance" in lowered or "insufficient" in lowered:
        return ImagegenError("quota_or_balance", "当前 hzLinkAPI 账户余额或额度不足，图片生成未完成。")
    if status == 401:
        return ImagegenError("auth_error", "hzLinkAPI 返回认证失败：API Key 无效、已禁用、已过期或未被正确传递。")
    if status == 403:
        return ImagegenError(
            "image_permission_error",
            "hzLinkAPI 拒绝了图片接口请求（HTTP 403）。"
            f"接口原始错误：{message}。"
            "这可能是图片接口权限、模型白名单、额度不足，也可能是网关/WAF 拦截。"
            "如果看到 error code: 1010，请检查请求客户端特征或 User-Agent。",
        )
    if status == 404:
        return ImagegenError("not_found", "当前 API Key 可能不是 OpenAI 平台分组，或图片接口路径不可用，暂不能使用图片生成接口。")
    return ImagegenError("api_error", f"hzLinkAPI 返回错误（HTTP {status}）：{message}")


def parse_error(raw: str) -> tuple[str, str | None]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw.strip()[:500] or "未知错误", None
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or error.get("type") or error.get("code")
        code = error.get("type") or error.get("code") or error.get("status")
        if message:
            return str(message), str(code) if code else None
    if isinstance(error, str):
        return error, None
    return json.dumps(parsed, ensure_ascii=False)[:500], None


def extract_data(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    if not isinstance(data, list) or not data:
        raise ImagegenError("missing_data", "接口响应中没有找到图片 data 数组。")
    if not all(isinstance(item, dict) for item in data):
        raise ImagegenError("invalid_data", "接口响应中的图片 data 格式异常。")
    return data


def decode_image(b64_json: str) -> bytes:
    if "," in b64_json and b64_json.lstrip().startswith("data:"):
        b64_json = b64_json.split(",", 1)[1]
    try:
        return base64.b64decode(b64_json, validate=True)
    except Exception as exc:  # noqa: BLE001 - base64 raises several exception types
        raise ImagegenError("invalid_base64", "接口返回的图片 Base64 无法解码。") from exc


def save_image(
    image_bytes: bytes,
    output_dir: Path,
    prompt: str,
    mode: str,
    index: int,
    requested_format: str,
) -> tuple[Path, list[str]]:
    warnings: list[str] = []
    requested_format = normalize_format(requested_format)
    raw_format = detect_image_format(image_bytes)
    slug = slugify(prompt)
    suffix = normalize_extension(requested_format)
    filename = f"{time.strftime('%Y-%m-%d-%H%M%S')}-{mode}-{index + 1}-{slug}.{suffix}"
    path = output_dir / filename

    if requested_format in {"jpg", "jpeg", "webp"} or (
        requested_format == "png" and raw_format not in {None, "png"}
    ):
        converted = convert_image(image_bytes, requested_format)
        path.write_bytes(converted)
    else:
        if raw_format not in {None, requested_format}:
            warnings.append(f"原始图片格式可能是 {raw_format}，已按 {requested_format} 扩展名保存。")
        path.write_bytes(image_bytes)
    return path, warnings


def convert_image(image_bytes: bytes, requested_format: str) -> bytes:
    try:
        from PIL import Image
    except ImportError as exc:
        raise ImagegenError(
            "pillow_required",
            "需要安装 Pillow 才能转换为 jpg/jpeg/webp 或转换非 PNG 图片。请安装 Pillow，或改用 png 输出。",
        ) from exc

    import io

    requested_format = normalize_format(requested_format)
    pil_format = "JPEG" if requested_format in {"jpg", "jpeg"} else requested_format.upper()
    with Image.open(io.BytesIO(image_bytes)) as image:
        if pil_format == "JPEG" and image.mode in {"RGBA", "LA", "P"}:
            image = image.convert("RGB")
        output = io.BytesIO()
        image.save(output, format=pil_format)
        return output.getvalue()


def detect_image_format(image_bytes: bytes) -> str | None:
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
        return "webp"
    return None


def normalize_format(value: str) -> str:
    return value.lower().lstrip(".")


def normalize_extension(value: str) -> str:
    value = normalize_format(value)
    return "jpg" if value == "jpeg" else value


def slugify(prompt: str) -> str:
    text = prompt.strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_-]+", "-", text, flags=re.UNICODE).strip("-")
    if not text:
        return "image"
    return text[:48].strip("-") or "image"


def to_display_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


def to_markdown_image(display_path: str) -> str:
    target = f"<{display_path}>" if re.search(r"\s", display_path) else display_path
    return f"![生成图片]({target})"


def to_markdown_link(label: str, display_path: str) -> str:
    target = f"<{display_path}>" if re.search(r"\s", display_path) else display_path
    return f"[{label}]({target})"


class ImagegenError(Exception):
    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.message = message


if __name__ == "__main__":
    sys.exit(main())
