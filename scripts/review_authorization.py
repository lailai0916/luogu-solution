"""Fail-closed, account/article/version-scoped review permission; never infer consent."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from util import config_home, load_cookie


def require_review_authorization(lid: str | None, *, uid: str | None = None,
                                 pid: str | None = None, content: str | None = None) -> None:
    """Read uncached permission at every gate, including immediately before the POST."""
    message = "题解审核已锁定：需要用户明确解除禁投并授权具体文章；继续、编号回复、AC 或 Cookie 均不能解锁。"
    try:
        policy = json.loads((config_home() / "review-authorization.json").read_text(encoding="utf-8"))
        if policy.get("version") != 1 or policy.get("mode") != "scoped":
            raise ValueError(message)
        if not isinstance(lid, str) or not re.fullmatch(r"[a-z0-9]{8}", lid):
            raise ValueError("审核只能针对已保存、明确绑定且获授权的文章；先单独保存，不得新建后自动投稿。")
        if uid is None:
            match = re.search(r"(?:^|;)\s*_uid=(\d+)(?:;|$)", load_cookie() or "")
            uid = match.group(1) if match else None
        if not uid or str(policy.get("uid")) != str(uid):
            raise ValueError("审核授权账号不匹配。")
        permits = policy["permits"]
        if not isinstance(permits, list):
            raise ValueError(message)
        found = [item for item in permits if item["lid"] == lid]
        if len(found) != 1:
            raise ValueError("本篇文章没有唯一、明确的审核授权。")
        permit = found[0]
        expires = datetime.fromisoformat(permit["expires_at"].replace("Z", "+00:00"))
        issued = datetime.fromisoformat(permit["issued_at"].replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if (expires.tzinfo is None or issued.tzinfo is None or not issued <= now < expires
                or (expires - issued).total_seconds() > 86400):
            raise ValueError("审核授权无效或已过期；授权有效期最多 24 小时。")
        if (not isinstance(permit["user_instruction"], str) or not permit["user_instruction"].strip()
                or not re.fullmatch(r"[A-Za-z0-9_-]+", permit["pid"])
                or not re.fullmatch(r"[0-9a-f]{64}", permit["content_sha256"])):
            raise ValueError(message)
        if pid is not None and permit["pid"] != pid:
            raise ValueError("审核授权题号不匹配。")
        if content is not None and hashlib.sha256(content.encode("utf-8")).hexdigest() != permit["content_sha256"]:
            raise ValueError("正文版本不在本次审核授权范围内。")
    except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        raise ValueError(message) from None
