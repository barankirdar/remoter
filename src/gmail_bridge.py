import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import time
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from datetime import datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from mail_attachments import add_requested_files, mail_products


ALLOWED_SENDERS = ("barankirdar99@gmail.com", "baratonremoteis@gmail.com")
HOME_MAIL = "baratonremoteev@gmail.com"
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
WORKER = Path(__file__).with_name("worker.mjs")
POLL_SECONDS = 5
APPROVAL_SECONDS = 600
DECISION = re.compile(r"APPROVE|DENY", re.IGNORECASE)


def connect(config):
    token = config / "token.json"
    credentials = None
    if token.exists():
        credentials = Credentials.from_authorized_user_file(str(token), SCOPES)
        if not credentials.valid and credentials.refresh_token:
            credentials.refresh(Request())
    if not credentials or not credentials.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(config / "credentials.json"), SCOPES)
        credentials = flow.run_local_server(port=0, login_hint=HOME_MAIL)
    service = build("gmail", "v1", credentials=credentials)
    profile = service.users().getProfile(userId="me").execute()
    if profile["emailAddress"].lower() != HOME_MAIL:
        raise SystemExit(f"OAuth girişinde {HOME_MAIL} hesabını seç.")
    token.write_text(credentials.to_json(), encoding="utf-8")
    return service.users().messages()


def verified_text(mail):
    sender = mail.get("From")
    if not sender or len(sender.addresses) != 1:
        return None
    address = sender.addresses[0].addr_spec.lower()
    if address not in ALLOWED_SENDERS:
        return None
    auth = mail.get("Authentication-Results", "").lower()
    if not auth.startswith("mx.google.com;") or "dmarc=pass" not in auth or "header.from=gmail.com" not in auth:
        return None
    body = mail.get_body(preferencelist=("plain",))
    if body is None:
        return None
    return address, body.get_content().strip()


def parse_task(mail):
    sender = verified_text(mail)
    if sender is None:
        return None
    address, text = sender
    lines = text.splitlines()
    if lines and re.match(r"^(APPROVE|DENY)(\s|$)", lines[0], re.IGNORECASE):
        return None
    task = {"screenshot": False, "attachments": [], "zip": False}
    while lines:
        key, separator, value = lines[0].partition(":")
        key = key.strip().casefold()
        if separator and key == "ekran görüntüsü" and value.strip().casefold() == "evet":
            task["screenshot"] = True
        elif separator and key == "ekran görüntüsü" and value.strip().casefold() == "gezgin":
            task["screenshot"] = True
            task["screenshotExplorer"] = True
        elif separator and key == "önizleme adresi":
            task["screenshotUrl"] = value.strip()
            task["screenshot"] = True
        elif separator and key in {"attach", "ek"}:
            task["attachments"].append(value.strip())
        elif separator and key == "zip" and value.strip().casefold() in {"yes", "evet"}:
            task["zip"] = True
        else:
            break
        lines.pop(0)
    task["prompt"] = "\n".join(lines).strip()
    prompt = task["prompt"].lower().replace("\u0307", "")
    if not task["screenshot"] and (
        any(word in prompt for word in ("ekran görüntü", "ekran resmi", "screenshot"))
        and any(word in prompt for word in ("gezgin", "klasör", "folder", "explorer"))
    ):
        task["screenshot"] = True
        task["screenshotExplorer"] = True
    return address, task


def make_reply(original, recipient, reply_id):
    reply = EmailMessage()
    reply["From"] = HOME_MAIL
    reply["To"] = recipient
    subject = str(original.get("Subject", ""))
    reply["Subject"] = subject if subject.lower().startswith("re:") else "Re: " + subject
    reply["Message-ID"] = f"<{reply_id}>"
    if original["Message-ID"]:
        reply["In-Reply-To"] = original["Message-ID"]
        reply["References"] = " ".join(filter(None, [
            str(original.get("References", "")), str(original["Message-ID"])
        ]))
    return reply


def send_reply(messages, item, reply):
    payload = {"raw": base64.urlsafe_b64encode(reply.as_bytes(policy=policy.SMTP)).decode("ascii"),
               "threadId": item["threadId"]}
    return messages.send(userId="me", body=payload).execute()


def send_result(messages, item, original, recipient, result, status, reply_id, task, project, config):
    reply = make_reply(original, recipient, reply_id)
    requests = list(task["attachments"])
    if status["ok"]:
        text = (result / "response.txt").read_text(encoding="utf-8")
        if status["screenshotRequested"] and not status["screenshot"]:
            text += "\n\nEkran görüntüsü dosyası oluşmadı."
        if status["screenshot"]:
            requests.insert(0, "output/screenshot.png")
    else:
        text = "Codex görevi tamamlanamadı.\n\n" + status["error"]
    add_requested_files(reply, text, requests, task["zip"], project, result, config)
    send_reply(messages, item, reply)


def decode_message(item):
    raw = item["raw"]
    return BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


def approval_decision(item, recipient, thread_id, approval_message_id, issued, expires):
    received = int(item.get("internalDate", 0))
    if item.get("threadId") != thread_id or not issued < received <= expires:
        return None
    mail = decode_message(item)
    parent_ids = mail.get_all("In-Reply-To", [])
    if len(parent_ids) != 1 or str(parent_ids[0]).strip() != approval_message_id:
        return None
    sender = verified_text(mail)
    if sender is None or sender[0] != recipient:
        return None
    first = sender[1].splitlines()
    command = DECISION.fullmatch(first[0].strip()) if first else None
    if command:
        return "accept" if command[0].upper() == "APPROVE" else "decline"
    return None


def wait_for_approval(messages, item, original, recipient, request, config):
    approval_id = secrets.token_hex(16)
    action = json.dumps(request.get("action"), indent=2, ensure_ascii=False)
    reason = request.get("reason") or "Codex did not provide a reason."
    reply = make_reply(original, recipient, f"remoter-approval-{approval_id}@gmail.com")
    if request.get("local") or len(action) + len(reason) > 32_000:
        reply.set_content("This request requires local confirmation in the Codex app. "
                          "Remoter declined it for this email task.\n\n"
                          + request.get("method", "The action is too large to review by email."))
        send_reply(messages, item, reply)
        print("REMOTER_APPROVAL Local confirmation required. Request declined.", flush=True)
        return "decline"

    reply.set_content(f"Codex is waiting for permission for this action.\n\n"
                      f"Reason\n{reason}\n\nAction\n{action}\n\n"
                      "Reply directly to this email within 10 minutes. Type just Approve or Deny.")
    issued = time.time_ns() // 1_000_000
    expires = issued + APPROVAL_SECONDS * 1000
    sent = send_reply(messages, item, reply)
    if sent.get("threadId") != item["threadId"]:
        raise ValueError("Gmail did not put the approval email in the task conversation.")
    metadata = messages.get(userId="me", id=sent["id"], format="metadata",
                            metadataHeaders=["Message-ID"]).execute()
    message_ids = [header["value"].strip() for header in metadata["payload"]["headers"]
                   if header["name"].lower() == "message-id"]
    if len(message_ids) != 1 or not re.fullmatch(r"<[^<>\s]+>", message_ids[0]):
        raise ValueError("Gmail did not return a usable message ID for the approval email.")
    approval_message_id = message_ids[0]
    print(f"REMOTER_APPROVAL Waiting for a reply from {recipient}", flush=True)
    stop = os.environ.get("REMOTER_STOP_FILE")
    checked = set()
    decision = None
    outcome = "expired"
    while time.time_ns() // 1_000_000 < expires:
        if stop and Path(stop).exists():
            outcome = "stopped"
            break
        query = f"from:{recipient} after:{issued // 1000 - 1}"
        try:
            newest = None
            page_token = None
            while True:
                page = messages.list(userId="me", q=query, pageToken=page_token).execute()
                for entry in page.get("messages", []):
                    if entry["id"] in checked or entry.get("threadId") != item["threadId"]:
                        continue
                    candidate = messages.get(userId="me", id=entry["id"], format="raw").execute()
                    checked.add(entry["id"])
                    answer = approval_decision(candidate, recipient, item["threadId"],
                                               approval_message_id, issued, expires)
                    if answer:
                        timestamp = int(candidate["internalDate"])
                        if newest is None or timestamp < newest[0] or (timestamp == newest[0] and answer == "decline"):
                            newest = (timestamp, answer)
                page_token = page.get("nextPageToken")
                if not page_token:
                    break
            if newest and time.time_ns() // 1_000_000 < expires:
                decision = outcome = newest[1]
                break
        except Exception as error:
            checked.clear()
            print(f"Gmail kuyruğu hatası: {error}", flush=True)
        wait_until_next_poll(config, stop, deadline=time.monotonic() + max(
            0, (expires - time.time_ns() // 1_000_000) / 1000))

    audit = {"approval": approval_id, "thread": item["threadId"], "sender": recipient,
             "outcome": outcome, "at": datetime.now().astimezone().isoformat()}
    with (config / "approvals.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(audit) + "\n")
    print(f"REMOTER_APPROVAL Decision: {outcome}", flush=True)
    return decision or "decline"


def run_mail_worker(messages, item, original, recipient, project, queue, job):
    with subprocess.Popen(["node", str(WORKER), str(project), str(queue), "--mail", job],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as worker:
        try:
            for line in worker.stdout:
                request = json.loads(line)["approval"]
                try:
                    decision = wait_for_approval(messages, item, original, recipient, request, queue.parent)
                except Exception as error:
                    print(f"REMOTER_APPROVAL Request declined: {error}", flush=True)
                    decision = "decline"
                worker.stdin.write(json.dumps({"decision": decision}) + "\n")
                worker.stdin.flush()
        except BaseException:
            worker.terminate()
            raise
        finally:
            worker.stdin.close()
        if worker.wait():
            raise RuntimeError("Remoter worker stopped unexpectedly.")


def poll(messages, project, queue, started_at_ms):
    senders = " ".join(f"from:{address}" for address in ALLOWED_SENDERS)
    after = started_at_ms // 1000 - 1
    query = f"in:inbox after:{after}" + " {" + senders + "}"
    page_token = None
    while True:
        page = messages.list(userId="me", q=query,
                             pageToken=page_token).execute()
        if page_token is None:
            print("REMOTER_CHECK " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"), flush=True)
        for entry in reversed(page.get("messages", [])):
            message_id = entry["id"]
            name = f"gmail-{message_id}"
            legacy_result = queue / "outbox" / name
            result = legacy_result if legacy_result.exists() else mail_products(project, queue) / name
            if (result / "sent").exists():
                continue
            item = messages.get(userId="me", id=message_id, format="raw").execute()
            if int(item.get("internalDate", 0)) <= started_at_ms:
                continue
            original = decode_message(item)
            parsed = parse_task(original)
            if parsed is None:
                continue
            recipient, task = parsed
            if not result.exists():
                inbox = queue / "inbox"
                temporary = inbox / f"{name}.tmp"
                temporary.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
                temporary.replace(inbox / f"{name}.json")
                print("REMOTER_BUSY", flush=True)
                run_mail_worker(messages, item, original, recipient, project, queue, f"{name}.json")
            status_file = result / "status.json"
            if not status_file.exists():
                print(f"Görev yarım kaldı: {message_id}", flush=True)
                continue
            reply_id = f"remoter-{message_id}@gmail.com"
            sent = messages.list(userId="me", q=f"in:sent rfc822msgid:{reply_id}").execute()
            if not sent.get("messages"):
                status = json.loads(status_file.read_text(encoding="utf-8"))
                send_result(messages, item, original, recipient, result, status, reply_id, task, project, queue.parent)
            (result / "sent").touch()
            print("REMOTER_SENT", flush=True)
        page_token = page.get("nextPageToken")
        if not page_token:
            return


def wait_until_next_poll(config, stop_file, deadline=None):
    started = time.monotonic()
    while not stop_file or not Path(stop_file).exists():
        try:
            seconds = int((config / "poll-seconds.txt").read_text(encoding="utf-8-sig").strip())
            if not 1 <= seconds <= 3600:
                seconds = POLL_SECONDS
        except (OSError, ValueError):
            seconds = POLL_SECONDS
        remaining = seconds - (time.monotonic() - started)
        if deadline is not None:
            remaining = min(remaining, deadline - time.monotonic())
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.5))


def main():
    started_at_ms = int(os.environ.get("REMOTER_STARTED_AT_MS") or time.time_ns() // 1_000_000)
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    config = args.config.resolve(strict=True)
    queue = config / "queue"
    (queue / "inbox").mkdir(parents=True, exist_ok=True)
    messages = connect(config)
    print(f"{HOME_MAIL} görev bekliyor.", flush=True)
    stop_file = os.environ.get("REMOTER_STOP_FILE")
    while not stop_file or not Path(stop_file).exists():
        try:
            poll(messages, project, queue, started_at_ms)
        except Exception as error:
            print(f"Gmail kuyruğu hatası: {error}", flush=True)
        wait_until_next_poll(config, stop_file)


if __name__ == "__main__":
    main()
