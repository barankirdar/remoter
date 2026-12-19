import hashlib
import io
import mimetypes
import os
import stat
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


MAX_BYTES = 1_000_000
MAX_FILES = 16
PRIVATE_DIRS = {".git", ".codex", ".ssh", ".aws", ".gnupg", ".remoter-local", ".venv", ".agents", "products"}
PRIVATE_FILES = {"auth.json", "id_rsa", "id_ed25519", "id_ecdsa", ".netrc", ".npmrc", ".pypirc",
                 "status.json", "explorer-error.txt", "sent", "status.tmp"}


def private(parts):
    for part in parts:
        name = part.casefold()
        if (name in PRIVATE_DIRS or name in PRIVATE_FILES
                or name.startswith((".env", "client_secret", "oauth", "stop-"))
                or any(term in name for term in ("credential", "token", "secret", "password"))
                or Path(name).suffix in {".pem", ".key", ".ppk", ".pfx", ".p12", ".kdbx"}):
            return True
    return False


def same_or_within(path, root):
    return path == root or root in path.parents


def mail_products(project, queue):
    queue_id = hashlib.sha256(str(queue.resolve()).encode("utf-8")).hexdigest()[:16]
    return project / "products" / "mail" / queue_id


def read_attachment(request, project, result, config):
    root = project
    label = request
    from_output = request.casefold().startswith("output/")
    if from_output:
        root = result
        label = request[len("output/"):]
    relative = Path(label)
    if (not relative.parts or relative.anchor or ".." in relative.parts
            or any(":" in part or part.endswith((".", " ")) for part in relative.parts)
            or private(relative.parts)):
        raise ValueError("path is invalid or private")

    config = config.resolve(strict=True)
    queue = config / "queue"
    expected_roots = {project}
    if from_output:
        expected_roots = {queue / "outbox" / result.name, mail_products(project, queue) / result.name}
    root = root.resolve(strict=True)
    if root not in expected_roots:
        raise ValueError("attachment root resolves to an unexpected folder")
    target = root
    for part in relative.parts:
        target = target / part
        entry = target.lstat()
        if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & 0x400:
            raise ValueError("symlinks and junctions are excluded")
    actual = target.resolve(strict=True)
    if not same_or_within(actual, root) or private(actual.relative_to(root).parts):
        raise ValueError("resolved path is outside the allowed folder or private")
    if not from_output and same_or_within(actual, config):
        raise ValueError("Remoter's configuration and queue are private")
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
        raise ValueError("only regular, singly linked files can be attached")
    if entry.st_size > MAX_BYTES:
        raise ValueError("file exceeds 1 MB")
    with actual.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(entry, opened) or opened.st_nlink != 1:
            raise ValueError("file changed while it was being opened")
        content = stream.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("file exceeds 1 MB")

    # Block common key/token formats even if saved under an innocuous filename.
    normalized = content.lower().replace(b"\x00", b"")
    if (b"private key-----" in normalized or b"openssh-key-v1" in normalized
            or any(marker in normalized for marker in
                   (b'"refresh_token"', b'"access_token"', b'"client_secret"', b'"api_key"'))):
        raise ValueError("file contains credential material")
    return target.name, content


def add_requested_files(reply, text, requests, bundle, project, result, config):
    files = []
    errors = []
    for index, request in enumerate(dict.fromkeys(requests)):
        try:
            if index >= MAX_FILES:
                raise ValueError(f"only the first {MAX_FILES} attachment requests are processed")
            files.append(read_attachment(request, project, result, config))
        except FileNotFoundError:
            errors.append(f"{request}: file not found")
        except (OSError, ValueError) as error:
            errors.append(f"{request}: {error.strerror if isinstance(error, OSError) else error}")

    archive = None
    if bundle and len(files) > 1:
        archive = io.BytesIO()
        used = set()
        with ZipFile(archive, "w", ZIP_DEFLATED) as zipped:
            for index, (name, content) in enumerate(files, 1):
                member = f"{index}/{name}" if name.casefold() in used else name
                used.add(name.casefold())
                zipped.writestr(member, content)
        if archive.tell() > MAX_BYTES:
            archive = None
            errors.append("remoter-results.zip: exceeds 1 MB. The files are attached individually.")
    if errors:
        text += "\n\nAttachment details\n" + "\n".join(errors)
    if len(files) > 1 and not bundle:
        text += "\n\nAdd ZIP: yes to a request to bundle the files."
    reply.set_content(text)
    if archive:
        reply.add_attachment(archive.getvalue(), maintype="application", subtype="zip",
                             filename="remoter-results.zip")
        return
    for name, content in files:
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        major, minor = mime.split("/", 1)
        reply.add_attachment(content, maintype=major, subtype=minor, filename=name)
