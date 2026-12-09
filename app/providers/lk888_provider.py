"""lk888 image generation provider (tt-image-2.6 / image editing protocol).

The provider talks to the same /v1/media task API used by the local content
engine: submit a job with optional reference images, poll until final, then
download the result. Credentials come from LK888_API_KEY.
"""

from __future__ import annotations

import base64
import logging
import time
from typing import Any

import httpx

from app.providers.base import (
    ImageProvider,
    ProviderError,
    ProviderUnavailable,
    StylizeRequest,
    StylizeResult,
)

log = logging.getLogger(__name__)


def _mime_for(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


class Lk888Provider(ImageProvider):
    id = "lk888"

    def __init__(self, settings: Any):
        super().__init__(settings)
        self.model = getattr(settings, "lk888_image_model", "tt-image-2.6")
        self.base_url = (getattr(settings, "lk888_base_url", "https://api.lk888.ai") or "").rstrip("/")
        self.api_key = (getattr(settings, "lk888_api_key", "") or "").strip()
        self.timeout_s = max(30, int(getattr(settings, "lk888_timeout_s", 240) or 240))

    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "Accept-Language": "zh-CN",
        }

    def _looks_like_gateway_block(self, response: httpx.Response) -> bool:
        # 企业安全网关对已加白域名仍会间歇性返回 HTML 403 拦截页；真实 lk888
        # 错误响应是 JSON。命中拦截页时等几秒重试，可落到放行的网关节点。
        if response.status_code < 400:
            return False
        return "json" not in response.headers.get("content-type", "").lower()

    def _submit_with_retries(self, client: httpx.Client, payload: dict[str, Any]) -> httpx.Response:
        response = httpx.Response(500)
        deadline = time.monotonic() + max(60, self.timeout_s)
        attempt = 0
        while time.monotonic() < deadline:
            attempt += 1
            response = client.post(
                self.base_url + "/v1/media/generate", json=payload, headers=self._headers()
            )
            if not self._looks_like_gateway_block(response):
                return response
            log.warning(
                "lk888 提交命中网关拦截页（第 %d 次，HTTP %s），5s 后继续重试直至 %ds 超时",
                attempt,
                response.status_code,
                self.timeout_s,
            )
            time.sleep(5.0)
        return response

    def _download_with_retries(self, client: httpx.Client, url: str) -> httpx.Response:
        response = httpx.Response(500)
        deadline = time.monotonic() + max(60, self.timeout_s)
        attempt = 0
        while time.monotonic() < deadline:
            attempt += 1
            response = client.get(url)
            if not self._looks_like_gateway_block(response):
                return response
            log.warning(
                "lk888 下载命中网关拦截页（第 %d 次，HTTP %s），5s 后继续重试直至 %ds 超时",
                attempt,
                response.status_code,
                self.timeout_s,
            )
            time.sleep(5.0)
        return response

    def generate(self, request: StylizeRequest) -> StylizeResult:
        if not self.is_configured():
            raise ProviderUnavailable("LK888_API_KEY 未配置")
        if not request.prompt.strip():
            raise ProviderError("lk888 生图失败：提示词为空")

        images = []
        for image_bytes in request.all_images[:4]:
            if image_bytes:
                images.append("data:" + _mime_for(image_bytes) + ";base64," + base64.b64encode(image_bytes).decode("ascii"))
        payload = {"model": self.model, "prompt": request.prompt, "n": 1}
        if images:
            payload["images"] = images

        timeout = httpx.Timeout(connect=15.0, read=90.0, write=90.0, pool=10.0)
        try:
            # The lk888 gateway is reached directly; ignore host proxy variables that
            # may contain bracketed IPv6 NO_PROXY entries httpx cannot parse.
            with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as client:
                response = self._submit_with_retries(client, payload)
                if response.status_code >= 400:
                    raise ProviderError(f"lk888 生图提交失败：HTTP {response.status_code} {response.text[:400]}")
                data = response.json()
                block = data.get("data") or {}
                task_id = block.get("task_id") or (block.get("task_ids") or [None])[0]
                if not task_id:
                    raise ProviderError(f"lk888 生图提交失败：没有 task_id；{response.text[:400]}")
                log.info("lk888 task %s submitted with model %s", task_id, self.model)

                deadline = time.monotonic() + self.timeout_s
                result_url = ""
                cost = None
                state = ""
                while time.monotonic() < deadline:
                    time.sleep(3.0)
                    status = client.get(
                        self.base_url + "/v1/media/status",
                        params={"task_id": task_id},
                        headers=self._headers(),
                    )
                    if status.status_code >= 400:
                        continue
                    try:
                        raw = status.json()
                    except Exception:
                        continue
                    state_block = raw.get("data") or raw
                    state = str(state_block.get("state") or "")
                    if state_block.get("is_final"):
                        cost = state_block.get("cost")
                        error = state_block.get("error")
                        if error:
                            raise ProviderError(f"lk888 生图失败：{error}")
                        result_url = state_block.get("result_url") or (state_block.get("result_urls") or [None])[0] or ""
                        break
                if not result_url:
                    raise ProviderError(f"lk888 生图超时（{self.timeout_s}s，最后状态 {state or 'unknown'}）")

                download = self._download_with_retries(client, result_url)
                if download.status_code >= 400 or not download.content:
                    raise ProviderError(f"lk888 结果下载失败：HTTP {download.status_code}")
                png, width, height = self.normalise_png(download.content, request.size)
                return StylizeResult(
                    image_bytes=png,
                    provider=self.id,
                    model=self.model,
                    mime="image/png",
                    meta={
                        "task_id": task_id,
                        "state": state,
                        "cost": cost,
                        "width": width,
                        "height": height,
                    },
                    prompt=request.prompt,
                )
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderError(f"lk888 生图网络错误：{exc}") from exc
        except Exception as exc:
            raise ProviderError(f"lk888 生图失败：{exc}") from exc
