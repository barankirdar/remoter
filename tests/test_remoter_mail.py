import base64
import io
import http.server
import threading
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import gmail_bridge as bridge


def gmail_item(body, sender=bridge.ALLOWED_SENDERS[0], thread="thread", received=101, parent=None):
    mail = EmailMessage()
    mail["From"] = sender
    mail["Subject"] = "Remoter test"
    mail["Message-ID"] = "<test@gmail.com>"
    if parent:
        mail["In-Reply-To"] = parent
    mail["Authentication-Results"] = "mx.google.com; dmarc=pass header.from=gmail.com"
    mail.set_content(body)
    raw = base64.urlsafe_b64encode(mail.as_bytes(policy=policy.SMTP)).decode()
    return {"threadId": thread, "internalDate": str(received), "raw": raw}


class RemoterMailTests(unittest.TestCase):
    def test_codex_protocol_to_gmail_approval_callback(self):
        fake_server = """
const { createInterface } = require('node:readline');
const send = value => console.log(JSON.stringify(value));
for (const stream of [createInterface({ input: process.stdin })]) {
  stream.on('line', line => {
    const msg = JSON.parse(line);
    if (msg.id === 1) send({ id: 1, result: {} });
    if (msg.id === 2) send({ id: 2, result: { thread: { id: 'thread' } } });
    if (msg.id === 3) {
      send({ id: 3, result: { turn: { id: 'turn' } } });
      send({ id: 'server-approval', method: 'item/commandExecution/requestApproval', params: {
        threadId: 'thread', turnId: 'turn', command: 'echo hello', cwd: process.cwd(),
        reason: 'Test command', availableDecisions: ['accept', 'decline']
      } });
    }
    if (msg.id === 'server-approval') {
      send({ method: 'item/completed', params: { threadId: 'thread',
        item: { type: 'agentMessage', text: msg.result.decision } } });
      send({ method: 'turn/completed', params: { threadId: 'thread',
        turn: { id: 'turn', status: 'completed' } } });
    }
  });
}
"""
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            (project / "app-server").write_text(fake_server, encoding="utf-8")
            queue = project / "queue"
            inbox = queue / "inbox"
            inbox.mkdir(parents=True)
            for decision in ("accept", "decline"):
                job = f"gmail-{decision}.json"
                (inbox / job).write_text('{"prompt":"Hello"}', encoding="utf-8")
                completed = subprocess.run(
                    ["node", str(bridge.WORKER), str(project), str(queue), "--mail", job],
                    input=json.dumps({"decision": decision}) + "\n",
                    env={**os.environ, "REMOTER_CODEX": shutil.which("node")},
                    text=True, capture_output=True, timeout=10, check=True,
                )
                approval = json.loads(completed.stdout)["approval"]
                self.assertEqual(approval["action"]["command"], "echo hello")
                self.assertEqual((bridge.mail_products(project, queue) / Path(job).stem / "response.txt").read_text(), decision)

    def test_decisions(self):
        parent = "<approval@gmail.com>"
        for verb, expected in (("Approve", "accept"), ("deny", "decline")):
            item = gmail_item(f"{verb}\n\n> quoted email", parent=parent)
            self.assertEqual(bridge.approval_decision(item, bridge.ALLOWED_SENDERS[0],
                                                      "thread", parent, 100, 200), expected)
            self.assertIsNone(bridge.parse_task(bridge.decode_message(item)))
        for item in (
            gmail_item("Approve", parent=parent, received=201),
            gmail_item("Approve", parent=parent, received=100),
            gmail_item("Approve", parent=parent, sender=bridge.ALLOWED_SENDERS[1]),
            gmail_item("Approve", parent=parent, thread="other"),
            gmail_item("Approve", parent="<previous-approval@gmail.com>"),
            gmail_item("Approve"),
            gmail_item("> Approve", parent=parent),
        ):
            self.assertIsNone(bridge.approval_decision(item, bridge.ALLOWED_SENDERS[0],
                                                       "thread", parent, 100, 200))

    def test_pause_and_record_decision(self):
        code = "a" * 32
        gateway = Mock()
        gateway.list.return_value.execute.return_value = {
            "messages": [{"id": "approval", "threadId": "thread"}]
        }
        parent = "<actual-sent-id@gmail.com>"
        gateway.send.return_value.execute.return_value = {"id": "sent", "threadId": "thread"}
        gateway.get.side_effect = [
            Mock(execute=Mock(return_value={"payload": {"headers": [
                {"name": "Message-ID", "value": parent}
            ]}})),
            Mock(execute=Mock(return_value=gmail_item("Approve", received=1005, parent=parent))),
        ]
        task = gmail_item("Run a command")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(bridge.secrets, "token_hex", return_value=code),
            patch.object(bridge.time, "time_ns", return_value=1_000_000_000),
        ):
            config = Path(folder)
            decision = bridge.wait_for_approval(gateway, task, bridge.decode_message(task),
                                                bridge.ALLOWED_SENDERS[0],
                                                {"action": {"command": "echo hello"}, "reason": "Test command"},
                                                config)
            self.assertEqual(decision, "accept")
            audit = json.loads((config / "approvals.jsonl").read_text())
            self.assertEqual(audit["outcome"], "accept")
        reply = bridge.decode_message(gateway.send.call_args.kwargs["body"])
        self.assertIn("Type just Approve or Deny.", reply.get_content())
        self.assertNotIn(code, reply.get_content())
        self.assertIn("echo hello", reply.get_content())

    def test_preview_only_mail_reaches_capture_without_codex(self):
        class Preview(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(503)
                self.end_headers()

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as folder, http.server.ThreadingHTTPServer(
                ("127.0.0.1", 0), Preview) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                project = Path(folder)
                queue = project / "queue"
                inbox = queue / "inbox"
                inbox.mkdir(parents=True)
                url = f"http://127.0.0.1:{server.server_port}/"
                _, task = bridge.parse_task(bridge.decode_message(gmail_item(f"\u00d6nizleme adresi: {url}")))
                self.assertEqual(task["prompt"], "")
                job = "gmail-preview.json"
                (inbox / job).write_text(json.dumps(task), encoding="utf-8")
                subprocess.run(
                    ["node", str(bridge.WORKER), str(project), str(queue), "--mail", job],
                    env={**os.environ, "REMOTER_CODEX": str(project / "unexpected-codex.exe")},
                    check=True, timeout=15)
                result = bridge.mail_products(project, queue) / "gmail-preview"
                status = json.loads((result / "status.json").read_text(encoding="utf-8"))
                self.assertEqual(status, {"ok": True, "screenshotRequested": True, "screenshot": False})
                self.assertIn("HTTP 503", (result / "response.txt").read_text(encoding="utf-8"))
            finally:
                server.shutdown()

    def test_worker_preserves_existing_outbox_job(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            queue = project / "queue"
            (queue / "inbox").mkdir(parents=True)
            job = queue / "inbox" / "old.json"
            job.write_text(json.dumps({"prompt": "", "attachments": ["README.md"]}), encoding="utf-8")
            legacy = queue / "outbox" / "old"
            legacy.mkdir(parents=True)
            response = legacy / "response.txt"
            response.write_text("previous result", encoding="utf-8")
            subprocess.run(["node", str(bridge.WORKER), str(project), str(queue)],
                           check=True, timeout=10)
            self.assertTrue(job.exists())
            self.assertEqual(response.read_text(encoding="utf-8"), "previous result")
            self.assertEqual(list((project / "products" / "queue").glob("*/old")), [])

    def test_worker_and_gmail_attachments(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            config = project / ".remoter-local"
            queue = config / "queue"
            inbox = queue / "inbox"
            inbox.mkdir(parents=True)
            task = gmail_item("Attach: report.txt\nAttach: second.csv\nAttach: missing.txt\n"
                              "Attach: big.txt\nAttach: .remoter-local/token.json\nAttach: alias.txt\nZIP: yes")
            original = bridge.decode_message(task)
            recipient, job = bridge.parse_task(original)
            other = bridge.mail_products(project, queue) / "gmail-other" / "other.txt"
            other.parent.mkdir(parents=True)
            other.write_text("private output", encoding="utf-8")
            job["attachments"].append(other.relative_to(project).as_posix())
            (project / "report.txt").write_text("report", encoding="utf-8")
            (project / "second.csv").write_bytes(b"a,b")
            (project / "big.txt").write_bytes(b"x" * 1_000_001)
            (config / "token.json").write_text("private", encoding="utf-8")
            try:
                (project / "alias.txt").hardlink_to(config / "token.json")
            except PermissionError:
                pass
            (inbox / "gmail-job.json").write_text(json.dumps(job), encoding="utf-8")
            subprocess.run(["node", str(bridge.WORKER), str(project), str(queue), "--mail", "gmail-job.json"],
                           input="", text=True, check=True, timeout=10)
            result = bridge.mail_products(project, queue) / "gmail-job"
            status = json.loads((result / "status.json").read_text(encoding="utf-8"))
            (result / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            status["screenshot"] = True
            gateway = Mock()
            bridge.send_result(gateway, task, original, recipient, result, status, "reply@gmail.com",
                               job, project, config)
            payload = gateway.send.call_args.kwargs["body"]
            self.assertEqual(payload["threadId"], "thread")
            reply = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(payload["raw"]))
            self.assertEqual(str(reply["To"]), recipient)
            body = reply.get_body().get_content()
            for detail in ("missing.txt", "big.txt", "token.json", "alias.txt", "other.txt"):
                self.assertIn(detail, body)
            attachment, = reply.iter_attachments()
            with ZipFile(io.BytesIO(attachment.get_payload(decode=True))) as archive:
                self.assertEqual(set(archive.namelist()), {"report.txt", "second.csv", "screenshot.png"})
                self.assertEqual(archive.read("report.txt"), b"report")


if __name__ == "__main__":
    unittest.main()
