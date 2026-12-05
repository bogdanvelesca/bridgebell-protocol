"""Small dependency-free Python 3 client for any local app using BridgeBell.

No automatic retries or permission grants. Credentials never appear in errors.
Question answers stay bound to both their UUID and originating session.
"""
import base64
import http.client
import json
from pathlib import Path
import stat
import threading
import time
import uuid


class BridgeBellError(RuntimeError):
    pass


class QuestionTimeout(BridgeBellError):
    pass


class QuestionCancelled(BridgeBellError):
    pass


def _connection_path():
    support = Path.home() / "Library/Application Support"
    preferred = support / "BridgeBell/connection.json"
    legacy = support / "VoiceNotify/connection.json"
    if preferred.exists():
        return preferred
    return legacy


class BridgeBellClient:
    def __init__(self):
        path = _connection_path()
        try:
            if stat.S_IMODE(path.stat().st_mode) != 0o600:
                raise BridgeBellError("BridgeBell connection file must be mode 0600.")
            config = json.loads(path.read_text())
            token = config.get("token")
            if (config.get("port") != 47831 or not isinstance(token, str) or len(token) < 32
                    or any(character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=" for character in token)):
                raise BridgeBellError("Invalid local BridgeBell configuration.")
            self._token = token
        except (OSError, ValueError) as error:
            raise BridgeBellError("Start the BridgeBell menu bar app before connecting.") from error

    def _call(self, method, path, body=None):
        payload = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        maximum = 1048576 if path == "/v1/questions" or path.startswith("/v1/questions/") else 32768
        if payload is not None and len(payload) > maximum:
            raise BridgeBellError("Request body exceeds the endpoint limit.")
        connection = http.client.HTTPConnection("127.0.0.1", 47831, timeout=10)
        try:
            headers = {"Authorization": "Bearer " + self._token, "Connection": "close"}
            if payload is not None:
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            content = response.read(1100000)
            if not 200 <= response.status < 300:
                raise BridgeBellError("BridgeBell rejected the request (HTTP " + str(response.status) + ").")
            value = json.loads(content)
            if not isinstance(value, dict):
                raise BridgeBellError("Invalid BridgeBell response.")
            return value
        except (OSError, http.client.HTTPException, ValueError) as error:
            suffix = " Delivery is unknown; the request was not retried." if method != "GET" else ""
            raise BridgeBellError("Local BridgeBell request failed." + suffix) from error
        finally:
            connection.close()

    def request_question(self, request=None, **fields):
        """Create once. Fields match the reusable HTTP QuestionRequest schema."""
        if request is not None and fields:
            raise BridgeBellError("Pass one request dictionary or keyword fields, not both.")
        payload = dict(request) if request is not None else fields
        created = self._call("POST", "/v1/questions", payload)
        try:
            uuid.UUID(created["id"])
        except (ValueError, KeyError, TypeError) as error:
            raise BridgeBellError("Question creation returned no valid UUID; it was not retried.") from error
        return created

    def read_question(self, question_id):
        identifier = str(uuid.UUID(str(question_id)))
        question = self._call("GET", "/v1/questions/" + identifier)
        if str(question.get("id", "")).lower() != identifier.lower():
            raise BridgeBellError("Question identifier does not match its response.")
        return question

    def list_questions(self):
        return self._call("GET", "/v1/questions")["questions"]

    def cancel_question(self, question_id, session_id):
        identifier = str(uuid.UUID(str(question_id)))
        return self._call("POST", "/v1/questions/" + identifier + "/cancel", {"sessionID": session_id})

    def wait_answer(self, question_id, session_id, timeout=120, cancellation=None):
        """Return the complete human answer, including any attachments metadata.

        No returned file is read or executed here. The Mac app materializes and
        verifies attachment files; consumers use their normal file permissions.
        Timeout/cancellation withdraw once.
        """
        if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 86400:
            raise BridgeBellError("Timeout must be between 1 and 86400 seconds.")
        deadline = time.monotonic() + timeout
        while True:
            cancelled = cancellation is not None and cancellation.is_set()
            if cancelled or time.monotonic() >= deadline:
                try:
                    self.cancel_question(question_id, session_id)
                except BridgeBellError:
                    pass
                if cancelled:
                    raise QuestionCancelled("The requesting app cancelled its question.")
                raise QuestionTimeout("The question timed out without an answer.")
            question = self.read_question(question_id)
            request = question.get("request", {})
            if request.get("sessionID") != session_id:
                raise BridgeBellError("Question session does not match its requesting app.")
            status = question.get("status")
            if status == "answered":
                answer = question.get("answer", {})
                if answer.get("sessionID") != session_id:
                    raise BridgeBellError("Answer session does not match its requesting app.")
                return {"id": question["id"], "app": request.get("app"), "sessionID": session_id,
                        "status": status, "answer": answer}
            if status != "pending":
                raise QuestionCancelled("Question ended with status: " + str(status) + ".")
            if cancellation is None:
                time.sleep(0.4)
            else:
                cancellation.wait(0.4)

    def ask(self, request=None, *, timeout=120, cancellation=None, **fields):
        """Create once and wait, preserving attachment-only or mixed replies.

        The caller decides how to interpret the answer and untrusted files.
        """
        if request is not None and fields:
            raise BridgeBellError("Pass one request dictionary or keyword fields, not both.")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 86400:
            raise BridgeBellError("Timeout must be between 1 and 86400 seconds.")
        payload = dict(request) if request is not None else fields
        session_id = payload.get("sessionID")
        if not isinstance(session_id, str) or not session_id:
            raise BridgeBellError("A stable originating sessionID is required.")
        if cancellation is not None and cancellation.is_set():
            raise QuestionCancelled("Question cancelled before sending.")
        created = self.request_question(payload)
        return self.wait_answer(created["id"], session_id, timeout, cancellation)


def reply_attachment_references(answer):
    """Return bounded file metadata for displaying an ordinary human reply.

    This validates the wire shape only. It never reads, opens or executes a
    path, and it does not replace the Mac app's question-bound size/hash check.
    The SDK's answer receipt itself retains the original attachments unchanged.
    """
    attachments = answer.get("attachments", [])
    if not isinstance(attachments, list) or len(attachments) > 5:
        raise BridgeBellError("Invalid reply attachment list.")
    references = []
    identifiers = set()
    total = 0
    for attachment in attachments:
        if not isinstance(attachment, dict):
            raise BridgeBellError("Invalid reply attachment metadata.")
        try:
            identifier = uuid.UUID(attachment["id"])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise BridgeBellError("Invalid reply attachment identifier.") from error
        filename = attachment.get("filename")
        mime_type = attachment.get("mimeType")
        size = attachment.get("byteCount")
        digest = attachment.get("sha256")
        local_path = attachment.get("localPath")
        if (identifier in identifiers
                or not isinstance(filename, str) or not filename.strip() or len(filename.encode("utf-8")) > 1024
                or not isinstance(mime_type, str) or not mime_type.strip() or len(mime_type) > 256
                or not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= 250 * 1024 * 1024
                or not isinstance(digest, str) or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
                or (local_path is not None and (not isinstance(local_path, str)
                    or len(local_path.encode("utf-8")) > 16384 or "\x00" in local_path
                    or not Path(local_path).is_absolute()))):
            raise BridgeBellError("Invalid reply attachment metadata.")
        total += size
        if total > 500 * 1024 * 1024:
            raise BridgeBellError("Reply attachments exceed the combined limit.")
        identifiers.add(identifier)
        reference = {key: attachment[key] for key in ("id", "filename", "mimeType", "byteCount", "sha256")}
        if local_path is not None:
            reference["localPath"] = local_path
        references.append(reference)
    return references


def image_evidence(data, title, *, identifier=None, mime_type=None):
    """Encode explicit caller-provided image bytes; this never reads a local file."""
    if not isinstance(data, bytes) or not 1 <= len(data) <= 262144:
        raise BridgeBellError("Image evidence must contain 1–256 KiB of source-provided bytes.")
    return {"id": identifier or str(uuid.uuid4()), "title": title, "kind": "image",
            "imageData": base64.b64encode(data).decode("ascii"),
            **({"mimeType": mime_type} if mime_type is not None else {})}
