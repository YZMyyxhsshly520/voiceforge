"""multipart/form-data 的编解码，只用标准库。

RVC 接口、音色上传接口都用它，形状固定为「若干文本字段 + 若干文件」。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass
class FilePart:
    field: str
    filename: str
    data: bytes


def encode_form(fields: dict[str, str], files: list[tuple[str, str, bytes]] = ()) -> tuple[bytes, str]:
    """files 的每一项是 (字段名, 文件名, 内容)。"""
    boundary = "----voiceforge" + uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    for field, filename, data in files:
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def parse_form(body: bytes, content_type: str) -> tuple[dict[str, str], list[FilePart]]:
    lowered = (content_type or "").lower()
    index = lowered.find("boundary=")
    if index < 0:
        raise ValueError("content-type 不是 multipart/form-data")
    boundary = content_type[index + len("boundary="):].split(";")[0].strip().strip('"')
    if not boundary:
        raise ValueError("multipart 缺少 boundary")
    delimiter = b"--" + boundary.encode("utf-8")
    fields: dict[str, str] = {}
    files: list[FilePart] = []
    for raw in body.split(delimiter):
        if raw in (b"", b"--", b"--\r\n", b"\r\n"):
            continue
        if raw.startswith(b"--"):
            break  # 收尾的 --boundary--
        if raw.startswith(b"\r\n"):
            raw = raw[2:]
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        head, separator, payload = raw.partition(b"\r\n\r\n")
        if not separator:
            continue
        headers = head.decode("utf-8", "replace")
        if 'name="' not in headers:
            continue
        name = headers.split('name="', 1)[1].split('"', 1)[0]
        if "filename=" in headers:
            filename = headers.split('filename="', 1)[1].split('"', 1)[0]
            files.append(FilePart(field=name, filename=filename, data=payload))
        else:
            fields[name] = payload.decode("utf-8", "replace")
    return fields, files
