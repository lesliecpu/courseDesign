import base64


MAX_IMAGE_BYTES = 1024 * 1024


def decode_image(encoded: str) -> bytes:
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError("图片须为不超过 1 MiB 的 Base64 数据")
    data = base64.b64decode(encoded, validate=True)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 1 MiB")
    if not (data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
            or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")):
        raise ValueError("支持 PNG、JPEG、GIF 和 WebP 图片")
    return data
