import os


def resolve_path_within_directory(
    base_dir: str,
    unsafe_path: str,
    *,
    require_file: bool = True,
) -> str:
    # 用户传入的路径可能是文件名、相对路径、绝对路径，也可能夹带 `../`。
    # 这里统一解析成真实路径，并用 commonpath 判断它是否仍在允许目录内。
    # 这样比简单判断字符串前缀可靠，可以覆盖符号链接、重复分隔符、相对路径
    # 等场景，适用于上传目录、素材目录、任务产物目录这类白名单目录。
    if not unsafe_path:
        raise ValueError("empty path is not allowed")

    base_dir_real = os.path.realpath(base_dir)
    candidate_path = unsafe_path
    if not os.path.isabs(candidate_path):
        candidate_path = os.path.join(base_dir_real, candidate_path)

    resolved_path = os.path.realpath(candidate_path)
    try:
        common_path = os.path.commonpath([base_dir_real, resolved_path])
    except ValueError as exc:
        # Windows 下不同盘符会触发 ValueError，这类路径一定不属于允许目录。
        raise ValueError("path is outside the allowed directory") from exc

    if common_path != base_dir_real:
        raise ValueError("path is outside the allowed directory")

    if require_file and not os.path.isfile(resolved_path):
        raise ValueError("file does not exist")

    return resolved_path


# 常见媒体类型魔数（文件头签名）——用于上传白名单的“内容兜底”校验：
# 扩展名白名单可被改名绕过，魔数校验至少拦截“把任意内容改名成 .mp4/.png”
# 的常见手法。非安全保证（专有格式/加密流可绕过），作为纵深防御一层。
def detect_media_type(head: bytes) -> str:
    """按文件头 16 字节粗判媒体类型；无法识别返回 'unknown'。"""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"RIFF"):
        if head[8:12] == b"WEBP":
            return "webp"
        if head[8:12] == b"WAVE":
            return "wav"
        if head[8:12] == b"AVI ":
            return "avi"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"isom", b"mp42", b"mp41", b"avc1", b"dash", b"iso2"):
            return "mp4"
        if brand in (b"qt  ", b"M4V "):
            return "mov"
        if brand in (b"M4A ", b"mp42", b"isom"):
            return "m4a"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "mkv"
    if head.startswith(b"FLV"):
        return "flv"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"ID3") or head.startswith(b"\xff\xfb") or head.startswith(b"\xff\xf3"):
        return "mp3"
    if head.startswith(b"fLaC"):
        return "flac"
    return "unknown"


def read_head(path: str, size: int = 16) -> bytes:
    """读取文件头若干字节（文件过小返回实际内容）。"""
    try:
        with open(path, "rb") as f:
            return f.read(size)
    except OSError:
        return b""
