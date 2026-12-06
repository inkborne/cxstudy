# -*- coding: utf-8 -*-
"""本地敏感数据加密：AES-256-GCM。

- 密钥文件首次运行随机生成（32B），落盘到 data/secret.key。
- 密文格式 ``v1:<base64(nonce|ct|tag)>``，nonce 每次随机。
- 可选机器绑定（``bind_machine=True``）：把 key 与机器指纹绑定派生，
  换机后旧密文失效，此时界面提示重新登录即可。
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import os
import platform
import time
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .. import paths

_PREFIX = "v1:"
_NONCE_LEN = 12


def machine_fingerprint() -> bytes:
    raw = "|".join(
        [
            platform.node(),
            platform.machine(),
            str(uuid.getnode()),
            getpass.getuser(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).digest()


class CryptoBox:
    """账号 Cookie / LocalStorage 的加解密入口。"""

    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("AES-256 需要 32 字节密钥")
        self._key = key
        self._aes = AESGCM(key)

    # ---------------------------------------------------------- 构造
    @classmethod
    def load_or_create(cls, key_file: Path | None = None, bind_machine: bool = False) -> "CryptoBox":
        key_file = key_file or paths.KEY_FILE
        key_file.parent.mkdir(parents=True, exist_ok=True)
        if not key_file.exists():
            try:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_BINARY"):
                    flags |= os.O_BINARY
                fd = os.open(str(key_file), flags, 0o600)
                try:
                    os.write(fd, os.urandom(32))
                finally:
                    os.close(fd)
            except FileExistsError:
                # 另一个进程刚刚完成了原子创建，读取同一份密钥即可。
                pass
        # 读侧竞态：另一进程 os.open 之后、os.write 之前我们可能读到 0 字节。
        # 短重试几次等它写完，仍为空才算真损坏。
        raw = b""
        for _ in range(20):
            raw = key_file.read_bytes()
            if len(raw) == 32:
                break
            if len(raw) not in (0, 32):
                break   # 真损坏（长度异常），别重试
            time.sleep(0.05)
        if len(raw) != 32:
            raise ValueError(f"密钥文件损坏（期望 32 字节，实际 {len(raw)}）：{key_file}")
        try:  # 尽量收紧权限（POSIX 生效，Windows 忽略）
            key_file.chmod(0o600)
        except OSError:
            pass
        if bind_machine:
            raw = hashlib.sha256(raw + machine_fingerprint()).digest()
        return cls(raw)

    # ---------------------------------------------------------- 加解密
    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        nonce = os.urandom(_NONCE_LEN)
        ct = self._aes.encrypt(nonce, plaintext.encode("utf-8"), None)
        return _PREFIX + base64.b64encode(nonce + ct).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        if not token.startswith(_PREFIX):
            # 兼容历史明文数据：原样返回，由上层决定是否重写
            return token
        blob = base64.b64decode(token[len(_PREFIX):])
        nonce, ct = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
        try:
            return self._aes.decrypt(nonce, ct, None).decode("utf-8")
        except Exception as exc:  # 密钥变更 / 数据损坏
            raise ValueError(f"解密失败（密钥可能已变更）: {exc}") from exc


_default_box: CryptoBox | None = None


def box() -> CryptoBox:
    global _default_box
    if _default_box is None:
        _default_box = CryptoBox.load_or_create()
    return _default_box
