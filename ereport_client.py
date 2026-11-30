#!/usr/bin/env python3
"""Eduardo OS eReport thin connector — API key + docs + generic authenticated requests.

Agents must call `docs` first and craft further calls from the live catalog
(routes + payloadSchema). Convenience aliases remain for the ordered eReport flow.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parent


def load_env() -> None:
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def cfg() -> dict[str, str]:
    load_env()
    base = os.environ.get("EDUARDOOS_BASE_URL", "https://eduardoos.com").rstrip("/")
    return {
        "base": base,
        "key": os.environ.get("EDUARDOOS_API_KEY", "").strip(),
        "org": os.environ.get("EDUARDOOS_ORG_ID", "").strip(),
        "report": os.environ.get("EDUARDOOS_REPORT_ID", "").strip(),
        "branch": (
            os.environ.get("EDUARDOOS_BRANCH_ID", "").strip()
            or os.environ.get("EDUARDOOS_BRANCH_USER", "").strip()
        ),
    }


def env_path() -> Path:
    return ROOT / ".env"


def upsert_env(key: str, value: str) -> None:
    path = env_path()
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    prefix = f"{key}="
    found = False
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(prefix) or stripped.startswith(f"{key} ="):
            out.append(prefix + value)
            found = True
        else:
            out.append(line)
    if not found:
        if out and out[-1].strip() != "":
            out.append("")
        out.append(prefix + value)
    text = "\n".join(out)
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")
    os.environ[key] = value


def remove_env(key: str) -> None:
    path = env_path()
    if path.is_file():
        kept: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith(f"{key}=") or stripped.startswith(f"{key} ="):
                continue
            kept.append(line)
        text = "\n".join(kept)
        if text and not text.endswith("\n"):
            text += "\n"
        path.write_text(text, encoding="utf-8")
    os.environ.pop(key, None)


def require_report(c: dict[str, str]) -> None:
    if not c["org"] or not c["report"]:
        print("Set EDUARDOOS_ORG_ID and EDUARDOOS_REPORT_ID", file=sys.stderr)
        sys.exit(2)


def report_path(c: dict[str, str]) -> str:
    return f"/api/v1/ereport/orgs/{c['org']}/reports/{c['report']}"


def branch_path(c: dict[str, str], user_id: str = "") -> str:
    user_id = (user_id or c.get("branch") or "").strip()
    return report_path(c) + f"/branches/{user_id}"


def pin_branch_read(method: str, path: str, c: dict[str, str]) -> str:
    """When a branch is set, a GET of the connected report reads its snapshot."""
    if method.upper() != "GET" or not c.get("branch"):
        return path
    bare = path.split("?", 1)[0].rstrip("/")
    if bare == report_path(c):
        print(
            f"Rama fija {c['branch']}: bajando el snapshot, no el reporte principal.",
            file=sys.stderr,
        )
        return branch_path(c)
    return path


def require_key() -> dict[str, str]:
    c = cfg()
    if not c["key"]:
        print("Missing EDUARDOOS_API_KEY in .env (required)", file=sys.stderr)
        sys.exit(2)
    return c


def expand_path(path: str, c: dict[str, str]) -> str:
    out = path
    repl = {
        "{orgId}": c["org"],
        "{org}": c["org"],
        "{reportId}": c["report"],
        "{report}": c["report"],
        "$ORG": c["org"],
        "$REPORT": c["report"],
    }
    for k, v in repl.items():
        if k in out and not v:
            print(f"Path needs {k}: set EDUARDOOS_ORG_ID / EDUARDOOS_REPORT_ID", file=sys.stderr)
            sys.exit(2)
        out = out.replace(k, v)
    # Fill bare /orgs/<empty> patterns when env present
    if c["org"]:
        out = re.sub(r"/orgs/\{[^}]+\}", f"/orgs/{c['org']}", out)
    if c["report"]:
        out = re.sub(r"/reports/\{[^}]+\}", f"/reports/{c['report']}", out)
    return out


def _http_error_exit(e: urllib.error.HTTPError) -> None:
    detail = e.read().decode("utf-8", errors="replace")
    retry = e.headers.get("Retry-After")
    msg = f"HTTP {e.code}: {detail}"
    if e.code == 429 and retry:
        msg += f" (Retry-After: {retry})"
    print(msg, file=sys.stderr)
    sys.exit(1)


_live_docs: dict[str, Any] | None = None


def is_docs_path(path: str) -> bool:
    bare = path.split("?", 1)[0].rstrip("/")
    return bare == "/api/v1/docs" or bare.endswith("/api/v1/docs")


def ensure_live_docs() -> dict[str, Any]:
    """Load the Eduardo OS catalog before any other connector action."""
    global _live_docs
    if _live_docs is not None:
        return _live_docs
    out = request("GET", "/api/v1/docs", auth=False, skip_docs=True)
    if not isinstance(out, dict) or not isinstance(out.get("routes"), list) or not out["routes"]:
        print("Live API docs did not return routes. Refusing to continue.", file=sys.stderr)
        sys.exit(2)
    dest = ROOT / "docs.catalog.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    base = cfg()["base"]
    print(
        f"Live docs loaded from {base}/api/v1/docs ({len(out['routes'])} routes).",
        file=sys.stderr,
    )
    _live_docs = out
    return out


def catalog_has(method: str, path_part: str, *, end: bool = False) -> bool:
    catalog = ensure_live_docs()
    for route in catalog.get("routes") or []:
        if not isinstance(route, dict):
            continue
        if str(route.get("method") or "").upper() != method.upper():
            continue
        path = str(route.get("path") or "").rstrip("/")
        if end:
            if path.endswith(path_part.rstrip("/")):
                return True
            continue
        if path_part in path:
            return True
    return False


def require_catalog_route(method: str, path_part: str, *, end: bool = False) -> None:
    if catalog_has(method, path_part, end=end):
        return
    print(
        f"Live docs do not list {method} {path_part}. Refusing.",
        file=sys.stderr,
    )
    sys.exit(2)


def request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    auth: bool = True,
    out_path: Path | None = None,
    multipart_file: Path | None = None,
    multipart_field: str = "file",
    skip_docs: bool = False,
) -> Any:
    if not skip_docs and not is_docs_path(path):
        ensure_live_docs()
    c = cfg()
    if auth:
        c = require_key()
    url = c["base"] + expand_path(path, c)
    data: bytes | None = None
    content_type: str | None = None

    if multipart_file is not None:
        raw_file = multipart_file.read_bytes()
        boundary = f"----eosboundary{uuid4().hex}"
        filename = multipart_file.name
        guessed, _ = mimetypes.guess_type(filename)
        part_ctype = guessed or "application/octet-stream"
        preamble = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{multipart_field}"; filename="{filename}"\r\n'
            f"Content-Type: {part_ctype}\r\n\r\n"
        ).encode("utf-8")
        data = preamble + raw_file + f"\r\n--{boundary}--\r\n".encode("utf-8")
        content_type = f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        content_type = "application/json"

    req = urllib.request.Request(url, data=data, method=method.upper())
    req.add_header("X-Correlation-ID", str(uuid4()))
    if auth:
        req.add_header("Authorization", f"Bearer {c['key']}")
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if out_path is not None:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(raw)
                return {
                    "saved": str(out_path.resolve()),
                    "bytes": len(raw),
                    "mime": ctype or "application/octet-stream",
                    "status": getattr(resp, "status", 200),
                }
            if ctype.startswith("image/") or ctype == "application/octet-stream":
                print(
                    "Binary response: pass --out <path> to save image bytes",
                    file=sys.stderr,
                )
                sys.exit(2)
            text = raw.decode("utf-8")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        _http_error_exit(e)


def print_view(data: dict[str, Any]) -> None:
    view = data.get("viewUrl")
    if not view:
        c = cfg()
        owner = data.get("ownerSafe") or ""
        org = data.get("orgId") or c["org"]
        report = data.get("reportId") or c["report"]
        if owner and org and report:
            view = f"{c['base']}/ereport/workspace?user={owner}&org={org}&report={report}"
    if view:
        print(f"Ver reporte: {view}")


def cmd_docs(_: argparse.Namespace) -> None:
    """Fetch live catalog (no API key). Every other command does this first."""
    out = ensure_live_docs()
    dest = ROOT / "docs.catalog.json"
    print(f"Wrote {dest}")
    print(json.dumps({
        "version": out.get("version"),
        "title": out.get("title"),
        "agentGuidance": out.get("agentGuidance"),
        "routeCount": len(out.get("routes") or []),
        "hasPayloadSchema": bool(out.get("payloadSchema")),
        "hasImageRoutes": any(
            "/images" in str((r or {}).get("path") or "")
            for r in (out.get("routes") or [])
        ),
        "hasBranchCompare": catalog_has("GET", "/branches/compare"),
    }, indent=2, ensure_ascii=False))


def cmd_request(args: argparse.Namespace) -> None:
    """Generic authenticated (or public) HTTP call using catalog paths."""
    method = args.method.upper()
    path = args.path
    body: dict[str, Any] | None = None
    multipart: Path | None = None
    if args.upload:
        multipart = Path(args.upload)
        if not multipart.is_file():
            print(f"Upload file not found: {multipart}", file=sys.stderr)
            sys.exit(2)
    elif args.file:
        raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
        # If file is a bare .ereport payload, wrap for POST report replace.
        if (
            method == "POST"
            and "/reports/" in path
            and "/images" not in path
            and isinstance(raw, dict)
            and "confirmOverwrite" not in raw
            and "payload" not in raw
        ):
            body = {"confirmOverwrite": True, "mode": "append", "payload": raw}
        else:
            body = raw
    c = cfg()
    path = pin_branch_read(method, expand_path(path, c), c)
    if (
        method == "POST"
        and c.get("branch")
        and path.split("?", 1)[0].rstrip("/") == report_path(c)
    ):
        print(
            "Esta escritura va al reporte principal. La rama fijada no cambia.",
            file=sys.stderr,
        )
    auth = path not in ("/api/v1/docs",) and not path.rstrip("/").endswith("/api/v1/docs")
    out_path = Path(args.out) if args.out else None
    out = request(
        method,
        path,
        body,
        auth=auth,
        out_path=out_path,
        multipart_file=multipart,
    )
    if isinstance(out, dict) and out_path is not None and "saved" in out:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return
    if isinstance(out, dict) and method == "GET" and "payload" in out:
        dest = ROOT / "report.payload.json"
        dest.write_text(json.dumps(out.get("payload"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote {dest}")
        summary = {k: v for k, v in out.items() if k != "payload"}
        summary["payloadSaved"] = str(dest)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    if isinstance(out, dict):
        print_view(out)


def cmd_upload_image(args: argparse.Namespace) -> None:
    """POST multipart image; print id + url from JSON."""
    c = require_key()
    if not c["org"] or not c["report"]:
        print("Set EDUARDOOS_ORG_ID and EDUARDOOS_REPORT_ID", file=sys.stderr)
        sys.exit(2)
    path = Path(args.file)
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        sys.exit(2)
    out = request(
        "POST",
        f"/api/v1/ereport/orgs/{c['org']}/reports/{c['report']}/images",
        multipart_file=path,
    )
    print(json.dumps({
        "id": out.get("id"),
        "url": out.get("url"),
        "mime": out.get("mime"),
        "name": out.get("name"),
    }, indent=2, ensure_ascii=False))


def cmd_download_image(args: argparse.Namespace) -> None:
    """GET image bytes to a local path (default .ereport/tmp/{imageId}.bin)."""
    c = require_key()
    if not c["org"] or not c["report"]:
        print("Set EDUARDOOS_ORG_ID and EDUARDOOS_REPORT_ID", file=sys.stderr)
        sys.exit(2)
    image_id = args.image_id.strip()
    if not image_id:
        print("imageId required", file=sys.stderr)
        sys.exit(2)
    dest = Path(args.out) if args.out else (ROOT / "tmp" / f"{image_id}.bin")
    out = request(
        "GET",
        f"/api/v1/ereport/orgs/{c['org']}/reports/{c['report']}/images/{image_id}",
        out_path=dest,
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_access(_: argparse.Namespace) -> None:
    out = request("GET", "/api/v1/ereport/access")
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_orgs(_: argparse.Namespace) -> None:
    out = request("GET", "/api/v1/ereport/orgs")
    for org in out.get("orgs") or []:
        print(f"{org.get('id')}\t{org.get('name')}")
    print(json.dumps({"ownerSafe": out.get("ownerSafe"), "count": len(out.get("orgs") or [])}, indent=2))


def cmd_org_reports(_: argparse.Namespace) -> None:
    c = require_key()
    if not c["org"]:
        print("Set EDUARDOOS_ORG_ID", file=sys.stderr)
        sys.exit(2)
    out = request("GET", f"/api/v1/ereport/orgs/{c['org']}/reports")
    for rep in out.get("reports") or []:
        print(f"{rep.get('id')}\t{rep.get('tema')}\t{rep.get('reportNumber')}")
    print(json.dumps({"orgId": out.get("orgId"), "orgName": out.get("orgName"), "count": len(out.get("reports") or [])}, indent=2))


def save_report_payload(out: dict[str, Any]) -> None:
    payload = out.get("payload")
    dest = ROOT / "report.payload.json"
    dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {dest}")
    source = out.get("source") or "main"
    if source == "branch":
        branch = out.get("branch") if isinstance(out.get("branch"), dict) else {}
        user_id = branch.get("creatorUserId") or cfg().get("branch") or ""
        print(f"Fuente: snapshot de la rama {user_id}")
    else:
        print("Fuente: reporte principal")
    print_view(out)


def cmd_get(_: argparse.Namespace) -> None:
    c = require_key()
    require_report(c)
    path = branch_path(c) if c.get("branch") else report_path(c)
    if c.get("branch"):
        print(
            f"Rama fija {c['branch']}: bajando el snapshot, no el reporte principal.",
            file=sys.stderr,
        )
    out = request("GET", path)
    if not isinstance(out, dict):
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return
    save_report_payload(out)


def cmd_branches(_: argparse.Namespace) -> None:
    require_catalog_route("GET", "/reports/{reportId}/branches", end=True)
    c = require_key()
    require_report(c)
    out = request("GET", report_path(c) + "/branches")
    items = out.get("items") or []
    count = out.get("count", len(items))
    print(f"count\t{count}")
    for item in items:
        if not isinstance(item, dict):
            continue
        print(
            f"{item.get('creatorUserId')}\t{item.get('creatorLabel')}\t{item.get('createdAt')}"
        )
    print(json.dumps({
        "count": count,
        "selected": c.get("branch") or "",
    }, indent=2, ensure_ascii=False))


def cmd_branch(args: argparse.Namespace) -> None:
    action = args.action
    if action == "show":
        c = cfg()
        print(json.dumps({"branchId": c.get("branch") or ""}, indent=2, ensure_ascii=False))
        return
    if action == "clear":
        remove_env("EDUARDOOS_BRANCH_ID")
        remove_env("EDUARDOOS_BRANCH_USER")
        print("Rama quitada. get vuelve a bajar el reporte principal.")
        return
    c = require_key()
    require_report(c)
    if action == "compare":
        require_catalog_route("GET", "/branches/compare", end=True)
        left = str(args.left or "").strip()
        right = str(args.right or "").strip()
        if not left or not right:
            print("branch compare needs two sides: main or a creatorUserId", file=sys.stderr)
            sys.exit(2)
        query = urllib.parse.urlencode({"left": left, "right": right})
        out = request("GET", report_path(c) + "/branches/compare?" + query)
        if not isinstance(out, dict):
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return
        dest = ROOT / "branch-compare.json"
        dest.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote {dest}")
        print(json.dumps({
            "merge": out.get("merge"),
            "left": left,
            "right": right,
            "counts": out.get("counts"),
            "reportChanges": out.get("reportChanges"),
        }, indent=2, ensure_ascii=False))
        return
    if action == "snapshot":
        require_catalog_route("POST", "/reports/{reportId}/branches", end=True)
        out = request("POST", report_path(c) + "/branches", {})
        branch = out.get("branch") if isinstance(out.get("branch"), dict) else {}
        user_id = str(branch.get("creatorUserId") or "")
        if out.get("created"):
            print(f"Snapshot creado: {user_id}")
        else:
            print(f"El snapshot de {user_id} ya existía. No se copió el principal otra vez.")
        if getattr(args, "use", False) and user_id:
            upsert_env("EDUARDOOS_BRANCH_ID", user_id)
            print(f"Rama fijada: {user_id}")
        save_report_payload(out if isinstance(out, dict) else {})
        return
    if action == "use":
        require_catalog_route("GET", "/reports/{reportId}/branches", end=True)
        user_id = args.user_id.strip()
        listed = request("GET", report_path(c) + "/branches")
        known = {
            str(item.get("creatorUserId"))
            for item in (listed.get("items") or [])
            if isinstance(item, dict) and item.get("creatorUserId")
        }
        if user_id not in known:
            print(
                f"No hay una rama {user_id} en este reporte. Ejecuta branches para ver las que existen.",
                file=sys.stderr,
            )
            sys.exit(2)
        upsert_env("EDUARDOOS_BRANCH_ID", user_id)
        print(f"Rama fijada: {user_id}. get baja ese snapshot, no el principal.")
        return
    print(f"Acción desconocida: {action}", file=sys.stderr)
    sys.exit(2)


def cmd_put(args: argparse.Namespace) -> None:
    c = require_key()
    require_report(c)
    if c.get("branch"):
        print(
            "put escribe el reporte principal. La rama fijada sigue siendo su snapshot.",
            file=sys.stderr,
        )
    path = Path(args.file)
    payload = json.loads(path.read_text(encoding="utf-8"))
    mode = (args.mode or "append").strip().lower()
    if mode not in ("append", "replace"):
        print("mode must be append or replace", file=sys.stderr)
        sys.exit(2)
    body = {"confirmOverwrite": True, "mode": mode, "payload": payload}
    out = request("POST", f"/api/v1/ereport/orgs/{c['org']}/reports/{c['report']}", body)
    print(json.dumps({"snapshotId": out.get("snapshotId"), "mode": mode, "tema": (out.get("meta") or {}).get("tema")}, indent=2))
    print_view(out)


def main() -> None:
    p = argparse.ArgumentParser(
        description="Eduardo OS eReport thin connector (API key + docs + request)"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("docs", help="GET /api/v1/docs (no key) — fetch first").set_defaults(func=cmd_docs)

    req = sub.add_parser("request", help="Generic METHOD path [--file json | --upload file] [--out path]")
    req.add_argument("method", help="HTTP method, e.g. GET or POST")
    req.add_argument("path", help="Absolute API path, e.g. /api/v1/ereport/orgs/{orgId}/reports")
    req.add_argument("--file", help="JSON body file (POST). Bare payload auto-wrapped for report POST.")
    req.add_argument("--upload", help="Multipart file for POST …/images (field name: file).")
    req.add_argument("--out", help="Write binary response body to this path (image GET).")
    req.set_defaults(func=cmd_request)

    up = sub.add_parser("upload-image", help="POST multipart image to the configured org/report")
    up.add_argument("--file", required=True, help="Local png|jpeg|webp file")
    up.set_defaults(func=cmd_upload_image)

    dl = sub.add_parser("download-image", help="GET image bytes by imageId")
    dl.add_argument("image_id", help="Image id from payload imagesIncidencia/imagesSolucion")
    dl.add_argument("--out", help="Destination path (default .ereport/tmp/{imageId}.bin)")
    dl.set_defaults(func=cmd_download_image)

    # Convenience aliases (same paths as catalog; prefer docs + request for new fields)
    sub.add_parser("access").set_defaults(func=cmd_access)
    sub.add_parser("orgs").set_defaults(func=cmd_orgs)
    sub.add_parser("org-reports").set_defaults(func=cmd_org_reports)
    sub.add_parser("get").set_defaults(func=cmd_get)
    sub.add_parser("branches", help="Cuántas ramas snapshot tiene el reporte conectado").set_defaults(func=cmd_branches)
    branch = sub.add_parser("branch", help="Fijar el snapshot del que get descarga")
    branch_sub = branch.add_subparsers(dest="action", required=True)
    branch_sub.add_parser("show", help="Muestra EDUARDOOS_BRANCH_ID").set_defaults(func=cmd_branch, action="show")
    branch_sub.add_parser("clear", help="Quita la rama fija; get vuelve al principal").set_defaults(func=cmd_branch, action="clear")
    use = branch_sub.add_parser("use", help="Fija una rama existente para extraer su snapshot")
    use.add_argument("user_id", help="creatorUserId de branches")
    use.set_defaults(func=cmd_branch, action="use")
    snap = branch_sub.add_parser("snapshot", help="Crea el snapshot del dueño de la clave, una sola vez")
    snap.add_argument("--use", action="store_true", help="Además fija esa rama para get")
    snap.set_defaults(func=cmd_branch, action="snapshot")
    cmp = branch_sub.add_parser("compare", help="Compara dos lados sin fusionarlos: main o creatorUserId")
    cmp.add_argument("left", help="main o creatorUserId")
    cmp.add_argument("right", help="main o creatorUserId")
    cmp.set_defaults(func=cmd_branch, action="compare")
    put = sub.add_parser("put")
    put.add_argument("--file", required=True, help="JSON file with full .ereport payload object")
    put.add_argument("--mode", default="append", choices=["append", "replace"], help="POST mode (default append)")
    put.set_defaults(func=cmd_put)

    args = p.parse_args()
    ensure_live_docs()
    args.func(args)


if __name__ == "__main__":
    main()
