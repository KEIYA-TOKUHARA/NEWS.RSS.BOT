"""Queue public article links only. Credentials and addresses stay in Actions secrets."""
import json
import os
import re
import smtplib
import ssl
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit

QUEUE = Path("state/digest.json")
HISTORY = Path("state/digest_delivery.json")
SENDER = "hotel.news.digest@gmail.com"


def pending():
    return json.loads(QUEUE.read_text(encoding="utf-8")) if QUEUE.exists() else {}


def enqueue(items):
    queue = pending()
    for item in items:
        article = item["article"]
        link = article["link"].strip()
        if not link.startswith(("https://", "http://")) or not urlsplit(link).hostname:
            continue
        title = " ".join(article["title"].split())[:250]
        source = " ".join((article.get("source") or "").split())[:90]
        queue.setdefault(link, f"{title}（{source}）" if source else title)
    if queue:
        QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def deliver():
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else {}
    mode = os.environ["EDITION"]
    slots = [(time(8, 5), "朝刊"), (time(13, 5), "昼刊"), (time(20, 5), "夕刊")]
    due = [(datetime.combine(now.date() + timedelta(days=d), t, now.tzinfo), label) for d in (-1, 0) for t, label in slots]
    slot, edition = max((x for x in due if x[0] <= now), key=lambda x: x[0])
    key = slot.isoformat()
    if mode == "manual":
        edition = "臨時便"
        key = "manual:" + now.isoformat()
    elif key in history:
        print("Already processed:", key)
        return

    def record(status, count, recipients=0):
        history[key] = {"status": status, "articles": count, "recipients": recipients, "at": now.isoformat()}
        HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    password = "".join(os.getenv("DIGEST_GMAIL_APP_PASSWORD", "").split())
    raw = os.getenv("DIGEST_RECIPIENTS", "").strip().lower()
    if not raw or not password:
        raise RuntimeError("Digest disabled: missing configuration")
    addresses = list(dict.fromkeys(re.split(r"[,;\s]+", raw)))
    if not all(re.fullmatch(r"[a-z0-9._+-]+@temairazu\.com", a) for a in addresses):
        raise ValueError("Invalid internal address")
    queue = pending()
    if not queue:
        print("No new articles")
        return
    msg = EmailMessage()
    msg["From"] = f"Hotel News Digest <{SENDER}>"
    msg["To"] = ", ".join(addresses)
    msg["Subject"] = f"【{edition}】宿泊業界ニュース｜{len(queue)}件"
    msg.set_content("Hotel News Digest\n\n" + "\n\n".join(
        f"{i}. {title}\n{url}" for i, (url, title) in enumerate(queue.items(), 1)))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=40) as smtp:
            smtp.login(SENDER, password)
            refused = smtp.send_message(msg, from_addr=SENDER, to_addrs=addresses)
            print(f"SMTP accepted: {len(queue)} articles, {len(addresses)-len(refused)} recipients")
            record("partial" if refused else "sent", len(queue), len(addresses)-len(refused))
            QUEUE.write_text("{}\n", encoding="utf-8")
            if refused:
                raise RuntimeError("Partial delivery. Check Gmail before retrying.")
    except (OSError, smtplib.SMTPException):
        raise RuntimeError("Digest SMTP error. Check delivery and credentials.") from None


if __name__ == "__main__":
    deliver()
