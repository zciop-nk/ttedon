"""촬영 이미지 전처리: EXIF 회전 보정 · 기본 리사이즈 · 흐림/잘림 감지.

휴대폰 카메라로 찍은 계약서 사진은 세로/가로 방향이 EXIF에만 적혀 있고, 해상도가 커서
외부 Vision API 비용이 커지며, 흔들린 사진은 OCR 정확도가 크게 떨어진다.
여기서는 원본을 저장하지 않고 OCR에 넘길 bytes만 정리한다.

- `ImageOps.exif_transpose`로 EXIF 방향(1~8)을 픽셀에 반영한다.
- 긴 변이 `max_dim`보다 크면 비율을 유지해 줄인다(기본 2000px).
- 라플라시안 분산으로 흐림 점수를 계산한다. 점수가 기준보다 낮으면 `is_blurry=True`와
  재촬영 안내 문장을 남긴다 (자동으로 성공 처리하지 않는다).
- 테두리 안쪽 고대비(잉크) 비율로 '가장자리에서 글자가 잘렸을 가능성'을 본다.

Pillow를 못 쓰는 환경에서는 원본 bytes를 그대로 돌려주고 `status="unavailable"`로 표시한다.
"""

from __future__ import annotations

import io
import threading
from typing import Any

DEFAULT_MAX_DIM = 2000
DEFAULT_BLUR_THRESHOLD = 80.0
DEFAULT_EDGE_CUT_RATIO = 0.06

# EXIF Orientation 태그
_ORIENTATION_TAG = 0x0112


# 큰 사진은 펼치면 수백 MB까지 쓴다. 작은 서버에서 한꺼번에 펼치지 않게 한다
_DECODE_SLOTS = threading.BoundedSemaphore(2)


def _pil():
    from PIL import Image, ImageOps  # 지연 import: Pillow 미설치 환경에서도 앱이 뜬다

    return Image, ImageOps


def _blur_score(image) -> float:
    """라플라시안 분산(float). 높을수록 선명하다 (선명한 글자 4000~15000, 흐린 사진 <100)."""
    import numpy as np

    gray = image.convert("L")
    if max(gray.size) > 1024:  # 점수 계산은 빠르게, 해상도 영향은 줄인다
        ratio = 1024 / max(gray.size)
        gray = gray.resize((max(1, int(gray.width * ratio)), max(1, int(gray.height * ratio))))
    arr = np.asarray(gray, dtype=np.float32)
    if arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0
    lap = -4 * arr[1:-1, 1:-1] + arr[:-2, 1:-1] + arr[2:, 1:-1] + arr[1:-1, :-2] + arr[1:-1, 2:]
    return round(float(lap.var()), 2)


def _edge_ink_ratio(image) -> float:
    """테두리 2% 띠에서 '잉크'(배경보다 확실히 어두운 픽셀) 비율. 잘린 글자·테두리를 추정한다."""
    gray = image.convert("L")
    w, h = gray.size
    if w < 20 or h < 20:
        return 0.0
    pixels = gray.load()
    total = 0
    dark = 0
    band_x = max(2, int(w * 0.02))
    band_y = max(2, int(h * 0.02))
    step_x = max(1, w // 200)
    step_y = max(1, h // 200)
    # 전체 평균 밝기 기준
    small = gray.resize((64, 64))
    pixels_small = (
        list(small.get_flattened_data())
        if hasattr(small, "get_flattened_data")
        else list(small.getdata())
    )
    stat_mean = sum(pixels_small) / len(pixels_small)
    threshold = stat_mean * 0.62  # 종이(밝음) 대비 확실히 어두운 글자만
    for y in range(0, h, step_y):
        for x in list(range(0, band_x, step_x)) + list(range(w - band_x, w, step_x)):
            if x < 0 or x >= w:
                continue
            total += 1
            if pixels[x, y] < threshold:
                dark += 1
    for x in range(0, w, step_x):
        for y in list(range(0, band_y, step_y)) + list(range(h - band_y, h, step_y)):
            if y < 0 or y >= h:
                continue
            total += 1
            if pixels[x, y] < threshold:
                dark += 1
    return round(dark / total, 4) if total else 0.0


def preprocess_image(
    data: bytes,
    content_type: str,
    *,
    max_dim: int = DEFAULT_MAX_DIM,
    blur_threshold: float = DEFAULT_BLUR_THRESHOLD,
    edge_cut_ratio: float = DEFAULT_EDGE_CUT_RATIO,
) -> tuple[bytes, dict[str, Any]]:
    """`_preprocess`와 같다. 동시에 두 장까지만 처리하고 나머지는 차례를 기다린다."""
    with _DECODE_SLOTS:
        return _preprocess(
            data,
            content_type,
            max_dim=max_dim,
            blur_threshold=blur_threshold,
            edge_cut_ratio=edge_cut_ratio,
        )


def _preprocess(
    data: bytes,
    content_type: str,
    *,
    max_dim: int,
    blur_threshold: float,
    edge_cut_ratio: float,
) -> tuple[bytes, dict[str, Any]]:
    """(OCR에 넘길 이미지 bytes, 품질 정보)를 돌려준다.

    품질 정보의 `ocr_success` 같은 필드는 없다. 전처리 성공은 OCR 성공이 아니다.
    """
    try:
        Image, ImageOps = _pil()
    except Exception:  # pragma: no cover - Pillow 없는 환경
        return data, {
            "status": "unavailable",
            "applied": [],
            "warnings": [],
            "note": "Pillow가 설치되어 있지 않아 이미지 보정을 건너뛰었어요",
        }

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:
        return data, {
            "status": "unreadable",
            "applied": [],
            "warnings": [f"이미지 파일을 열지 못했어요({type(e).__name__})"],
            "note": "손상된 이미지이거나 이미지가 아닌 파일이에요",
        }

    applied: list[str] = []
    warnings: list[str] = []
    exif_orientation = None
    try:
        exif = img.getexif()
        exif_orientation = exif.get(_ORIENTATION_TAG) if exif else None
    except Exception:
        exif_orientation = None
    original_size = [img.width, img.height]
    rotated = exif_orientation not in (None, 1)
    if rotated:
        try:
            img = ImageOps.exif_transpose(img)
            applied.append("exif_transpose")
        except Exception:
            rotated = False

    # PNG 알파는 흰 종이 배경으로 합친다 (검은 배경이면 글자가 사라져 보임)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        try:
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
            applied.append("flatten_alpha")
        except Exception:
            img = img.convert("RGB")
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
        applied.append("convert_rgb")

    resized = False
    if max_dim and max(img.size) > max_dim:
        ratio = max_dim / max(img.size)
        new_size = (max(1, int(img.width * ratio)), max(1, int(img.height * ratio)))
        img = img.resize(new_size, Image.LANCZOS)
        resized = True
        applied.append("resize")

    blur_score = _blur_score(img)
    is_blurry = blur_score < float(blur_threshold)
    edge_ratio = _edge_ink_ratio(img)
    possibly_cropped = edge_ratio >= float(edge_cut_ratio)

    if is_blurry:
        warnings.append(
            "사진이 흐려 보여요. 초점이 맞도록 휴대폰을 고정하고 다시 찍어 주세요 (흐림 점수 "
            f"{blur_score:g} < 기준 {blur_threshold:g})."
        )
    if possibly_cropped:
        warnings.append(
            "계약서 가장자리가 잘렸을 수 있어요. 문서 전체가 화면에 들어오게 다시 찍어 주세요."
        )

    out = io.BytesIO()
    if content_type == "image/png":
        img.save(out, format="PNG", optimize=True)
        out_type = "image/png"
    else:
        img.save(out, format="JPEG", quality=90, optimize=True)
        out_type = "image/jpeg"
    processed = out.getvalue()

    quality: dict[str, Any] = {
        "status": "review" if (is_blurry or possibly_cropped) else "ok",
        "applied": applied,
        "exif_orientation": exif_orientation,
        "exif_rotated": rotated,
        "original_size": original_size,
        "processed_size": [img.width, img.height],
        "resized": resized,
        "blur_score": blur_score,
        "blur_threshold": float(blur_threshold),
        "is_blurry": is_blurry,
        "edge_ink_ratio": edge_ratio,
        "edge_cut_ratio": float(edge_cut_ratio),
        "possibly_cropped": possibly_cropped,
        "output_type": out_type,
        "output_bytes": len(processed),
        "warnings": warnings,
        "retake_recommended": bool(is_blurry or possibly_cropped),
        "note": "흐림·잘림 점수는 품질 안내용이며 OCR 성공 여부가 아니에요",
    }
    return processed, quality


__all__ = ["preprocess_image", "DEFAULT_MAX_DIM", "DEFAULT_BLUR_THRESHOLD"]
