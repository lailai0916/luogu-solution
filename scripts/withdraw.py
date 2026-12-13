"""Withdraw one existing solution review, preserving and verifying the article."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from luogu_client import LuoguClient, LuoguError
from util import cache_root, pid_normalize


def _pid(article: dict) -> str | None:
    binding = article.get("solutionFor")
    return binding.get("pid") if isinstance(binding, dict) else binding


def _preserved(article: dict) -> dict:
    fields = ("lid", "title", "content", "category", "status", "top", "time")
    return {**{key: article.get(key) for key in fields}, "pid": _pid(article)}


def _validate(article: dict, pid: str, lid: str) -> None:
    if article.get("lid") != lid or _pid(article) != pid:
        raise LuoguError("文章绑定与撤回目标不一致；停止。")
    if article.get("contentFull") is not True or not isinstance(article.get("content"), str):
        raise LuoguError("未取得完整正文；停止。")
    if not isinstance(article.get("title"), str) or any(
        type(article.get(key)) is not int for key in ("category", "status", "top", "time", "promoteStatus")
    ):
        raise LuoguError("文章元数据不完整；停止。")
    if article.get("status") not in (1, 2) or article.get("promoteStatus") not in (0, 1, 2, 3):
        raise LuoguError("无法确认文章公开度或审核状态；停止。")


def withdraw_live(pid: str, lid: str, *, client: LuoguClient | None = None,
                  audit_root: Path | None = None) -> dict:
    pid = pid_normalize(pid)
    if not re.fullmatch(r"[a-z0-9]{8}", lid):
        raise ValueError("撤回需要准确的 8 位文章 lid。")
    client = client or LuoguClient()
    before = client.get_article(lid)
    _validate(before, pid, lid)
    if before["promoteStatus"] in (0, 3):
        return {"changed": False, "before": before, "after": before}

    root = audit_root if audit_root is not None else cache_root() / "withdrawals"
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    journal = root / f"{stamp}-{lid}.json"
    receipt = {"pid": pid, "lid": lid, "startedAt": stamp, "before": before,
               "state": "prepared"}

    def save() -> None:
        journal.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    save()
    try:
        client.withdraw_solution_review(lid)
        after = client.get_article(lid)
        receipt["after"] = after
        _validate(after, pid, lid)
        if after["promoteStatus"] != 0 or _preserved(after) != _preserved(before):
            raise LuoguError("撤回回读失败：审核未撤回，或正文、公开度、元数据发生变化；不自动重试。")
    except (LuoguError, ValueError, OSError):
        receipt["state"] = "unconfirmed"
        save()
        raise
    receipt.update(state="verified", finishedAt=datetime.now(timezone.utc).isoformat())
    save()
    return {"changed": True, "before": before, "after": after, "receipt": str(journal)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid")
    parser.add_argument("--lid", required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        print(f"预览：仅撤回 {args.pid} lid={args.lid} 的题解审核；正文、公开度与链接不变。")
        return 0
    try:
        result = withdraw_live(args.pid, args.lid)
    except (LuoguError, ValueError, OSError) as error:
        print(str(error))
        return 1
    print("已撤回并完整回读；文章保留。" if result["changed"] else "无待撤回审核；未写入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
