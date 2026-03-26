"""
Ollama 客户端封装
支持文本对话和多模态（图文）请求
- 空响应/500错误自动重试（最多 3 次，含退避间隔）
- Session 连接复用（HTTP keep-alive，减少 TCP 握手开销）
"""
import base64
import json
import logging
import time
from typing import List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import get_config

logger = logging.getLogger(__name__)


class OllamaClient:
    def __init__(self):
        cfg = get_config()["ollama"]
        self.base_url = cfg["base_url"].rstrip("/")
        self.vision_model = cfg["vision_model"]
        self.text_model = cfg["text_model"]
        self.timeout = cfg["timeout"]
        self.max_tokens = cfg["max_tokens"]
        # 最大重试次数（空响应/500错误时重试）
        self.max_retries = 3

        # 复用 Session（keep-alive，减少 TCP 握手次数）
        self._session = requests.Session()
        # 仅对网络级别错误做 urllib3 重试（应用层重试由 _chat 控制）
        adapter = HTTPAdapter(
            max_retries=Retry(total=0),  # 不让 urllib3 自动重试，由应用层统一管理
            pool_connections=2,
            pool_maxsize=4,
        )
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def _chat(self, model: str, messages: List[dict], temperature: float = 0.1) -> str:
        """调用 Ollama /api/chat 接口，空响应/500错误时自动重试（含退避）"""
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": self.max_tokens,
            },
        }

        last_error = ""
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self._session.post(url, json=payload, timeout=self.timeout)
                resp.raise_for_status()
                data = resp.json()
                content = data["message"]["content"].strip()
                if content:
                    return content
                # 空响应，重试
                last_error = "空响应"
                logger.warning(f"Ollama 返回空响应 (尝试 {attempt}/{self.max_retries})，模型: {model}")
            except requests.exceptions.Timeout:
                last_error = f"超时(>{self.timeout}s)"
                logger.error(f"Ollama 请求超时 (>{self.timeout}s) (尝试 {attempt}/{self.max_retries})，模型: {model}")
            except requests.exceptions.HTTPError as e:
                status_code = e.response.status_code if e.response is not None else 0
                last_error = f"HTTP {status_code}"
                if status_code == 500:
                    logger.error(f"Ollama 500错误 (尝试 {attempt}/{self.max_retries})，模型: {model}")
                else:
                    logger.error(f"Ollama HTTP错误 {status_code} (尝试 {attempt}/{self.max_retries})，模型: {model}")
            except Exception as e:
                last_error = str(e)
                logger.error(f"Ollama 请求失败 (尝试 {attempt}/{self.max_retries}): {e}")

            if attempt < self.max_retries:
                # 退避等待：2s, 4s, 6s...
                wait = 2 * attempt
                logger.info(f"等待 {wait}s 后重试...")
                time.sleep(wait)

        logger.warning(f"Ollama 全部 {self.max_retries} 次尝试失败，最后错误: {last_error}")
        return ""

    def classify_text(self, prompt: str) -> str:
        """纯文本分类（使用轻量文本模型）"""
        messages = [{"role": "user", "content": prompt}]
        return self._chat(self.text_model, messages)

    def classify_with_images(self, prompt: str, images: List[bytes]) -> str:
        """多模态分类：文本 + 图片（使用视觉模型）"""
        # 将图片转为 base64
        b64_images = [base64.b64encode(img).decode("utf-8") for img in images]

        messages = [
            {
                "role": "user",
                "content": prompt,
                "images": b64_images,
            }
        ]
        return self._chat(self.vision_model, messages)

    def is_available(self) -> bool:
        """检查 Ollama 服务是否在线"""
        try:
            resp = self._session.get(f"{self.base_url}/api/tags", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False

    def list_models(self) -> List[str]:
        """列出已安装的模型"""
        try:
            resp = self._session.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            return [m["name"] for m in resp.json().get("models", [])]
        except Exception:
            return []
