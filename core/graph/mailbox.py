"""Read-only mailbox helpers (ported subset from ccais-email-service).

Includes: resolve a mailbox to a Graph user, read folder counts, walk the
folder tree, resolve a folder by Inbox-relative path, and fetch messages from a
folder (normalized for LLM input). No move/copy/send here - the demo is
read-only and simulates all write actions.
"""
from __future__ import annotations

import logging
import re
import urllib.parse
from typing import Any

from bs4 import BeautifulSoup

from core.graph.client import GRAPH_HOST_PREFIX, GraphClient, GraphHttpError

logger = logging.getLogger(__name__)

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_USER_SELECT = "id,displayName,mail,userPrincipalName"


def _odata_string(value: str) -> str:
    return value.replace("'", "''")


def _user_base(graph_user_id: str) -> str:
    if graph_user_id == "me":
        return "v1.0/me"
    return f"v1.0/users/{graph_user_id}"


def _same_mailbox_identity(user: dict[str, Any], email: str) -> bool:
    target = (email or "").strip().lower()
    if not target:
        return False
    return target in {
        (user.get("id") or "").strip().lower(),
        (user.get("mail") or "").strip().lower(),
        (user.get("userPrincipalName") or "").strip().lower(),
    }


def _mail_owner_segment(user: dict[str, Any]) -> str:
    """URL-safe Graph path segment for ``/users/{segment}/mailFolders``."""
    upn = (user.get("userPrincipalName") or "").strip()
    if upn:
        return urllib.parse.quote(upn, safe="")
    uid = (user.get("id") or "").strip()
    if uid:
        return urllib.parse.quote(uid, safe="")
    raise RuntimeError("Resolved mailbox user has no id or userPrincipalName.")


def resolve_graph_mailbox(
    client: GraphClient, mailbox_email: str
) -> tuple[dict[str, Any], str]:
    """Resolve the target mailbox for Graph mail APIs.

    The demo signs in via ROPC (``GRAPH_USERNAME``). When that account *is* the
    target mailbox, mail APIs use ``/me``. When a service account reads another
    user's mailbox it has been granted access to, mail APIs use
    ``/users/{target-upn-or-id}`` (requires Exchange delegation +
    ``Mail.Read.Shared`` or equivalent).
    """
    target = resolve_mailbox_user(client, mailbox_email)
    me = client.request_json("GET", f"v1.0/me?$select={_USER_SELECT}")

    if _same_mailbox_identity(me, mailbox_email) or me.get("id") == target.get("id"):
        logger.info("Graph mail scope: /me")
        return target, "me"

    owner = _mail_owner_segment(target)
    signed_in = me.get("userPrincipalName") or me.get("mail") or "unknown"
    logger.info(
        "Graph mail scope: /users/%s (signed in as %s, target %s)",
        owner,
        signed_in,
        mailbox_email,
    )
    return target, owner


def graph_mail_access_error(
    exc: GraphHttpError, *, mailbox_email: str, signed_in: str | None = None
) -> RuntimeError:
    if exc.status == 404 and "Root not found" in exc.body:
        msg = f"Cannot read mail folders for {mailbox_email!r}."
        if signed_in:
            msg += f" Graph is signed in as {signed_in!r}."
        msg += (
            " Ensure the service account has Exchange mailbox access to that user"
            " (Full Access or equivalent) and the Entra app has Mail.Read.Shared"
            " delegated permission (admin-consented)."
        )
        return RuntimeError(msg)
    return RuntimeError(str(exc))


def _endpoint_from_url(url: str) -> str:
    if url.startswith(GRAPH_HOST_PREFIX):
        return url[len(GRAPH_HOST_PREFIX):].lstrip("/")
    return url.lstrip("/")


def resolve_mailbox_user(client: GraphClient, mailbox_email: str) -> dict[str, Any]:
    """Resolve a mailbox (primary SMTP or object id) to a Graph user object."""
    email = (mailbox_email or "").strip()
    if not email:
        raise RuntimeError("Mailbox email is empty.")

    if _UUID_RE.match(email):
        return client.request_json("GET", f"v1.0/users/{email}?$select={_USER_SELECT}")

    filt = urllib.parse.quote(f"mail eq '{_odata_string(email)}'")
    bundle = client.request_json(
        "GET", f"v1.0/users?$filter={filt}&$select={_USER_SELECT}"
    )
    values = bundle.get("value") or []
    if len(values) == 1:
        return values[0]
    if len(values) > 1:
        raise RuntimeError(
            f"Multiple Entra users share mail {email!r}; use the mailbox Object ID (GUID)."
        )

    try:
        seg = urllib.parse.quote(email, safe="")
        return client.request_json("GET", f"v1.0/users/{seg}?$select={_USER_SELECT}")
    except GraphHttpError as e:
        if e.status != 404:
            raise
        raise RuntimeError(
            f"No Entra user found with primary email matching {email!r}."
        ) from e


def get_inbox_folder_id(client: GraphClient, graph_user_id: str) -> str:
    try:
        inbox = client.request_json(
            "GET",
            f"{_user_base(graph_user_id)}/mailFolders/inbox?$select=id,displayName",
        )
        if inbox.get("id"):
            return str(inbox["id"])
    except GraphHttpError as e:
        if e.status != 404:
            raise

    for box in _list_top_level_folders(client, graph_user_id):
        if box.get("displayName") == "Inbox" and box.get("id"):
            return str(box["id"])
    raise RuntimeError("Inbox folder not found for mailbox.")


def get_mail_folder_counts(
    client: GraphClient, graph_user_id: str, folder_id: str
) -> dict[str, int]:
    data = client.request_json(
        "GET",
        f"{_user_base(graph_user_id)}/mailFolders/{folder_id}"
        f"?$select=totalItemCount,unreadItemCount",
    )
    return {
        "totalItemCount": int(data.get("totalItemCount") or 0),
        "unreadItemCount": int(data.get("unreadItemCount") or 0),
    }


_FOLDER_SELECT = "id,displayName,totalItemCount,unreadItemCount,childFolderCount"


def _list_all_pages(client: GraphClient, first_url: str) -> list[dict[str, Any]]:
    url: str | None = first_url
    out: list[dict[str, Any]] = []
    while url:
        path = _endpoint_from_url(url) if url.startswith("http") else url
        bundle = client.request_json("GET", path)
        out.extend(bundle.get("value") or [])
        nxt = bundle.get("@odata.nextLink") or ""
        url = nxt or None
    return out


def _list_top_level_folders(
    client: GraphClient, graph_user_id: str
) -> list[dict[str, Any]]:
    return _list_all_pages(
        client,
        f"{_user_base(graph_user_id)}/mailFolders?$top=200&$select={_FOLDER_SELECT}",
    )


def _list_child_folders(
    client: GraphClient, graph_user_id: str, parent_id: str
) -> list[dict[str, Any]]:
    pid = urllib.parse.quote(parent_id, safe="")
    return _list_all_pages(
        client,
        f"{_user_base(graph_user_id)}/mailFolders/{pid}/childFolders"
        f"?$top=200&$select={_FOLDER_SELECT}",
    )


def list_child_mail_folders_by_display_name(
    client: GraphClient, graph_user_id: str, parent_id: str
) -> dict[str, str]:
    out: dict[str, str] = {}
    for box in _list_child_folders(client, graph_user_id, parent_id):
        name, fid = box.get("displayName"), box.get("id")
        if name and fid:
            out[name] = fid
    return out


def get_top_level_folder_id(
    client: GraphClient, graph_user_id: str, display_name: str
) -> str | None:
    esc = urllib.parse.quote(f"displayName eq '{_odata_string(display_name)}'")
    bundle = client.request_json(
        "GET",
        f"{_user_base(graph_user_id)}/mailFolders?$filter={esc}&$select=id,displayName&$top=10",
    )
    for box in bundle.get("value") or []:
        if box.get("displayName") == display_name and box.get("id"):
            return str(box["id"])
    return None


def get_folder_id_root_or_inbox_child(
    client: GraphClient, graph_user_id: str, display_name: str
) -> str | None:
    fid = get_top_level_folder_id(client, graph_user_id, display_name)
    if fid:
        return fid
    inbox_id = get_inbox_folder_id(client, graph_user_id)
    return list_child_mail_folders_by_display_name(
        client, graph_user_id, inbox_id
    ).get(display_name)


def _get_child_folder_id(
    client: GraphClient, graph_user_id: str, parent_id: str, name: str
) -> str | None:
    children = list_child_mail_folders_by_display_name(client, graph_user_id, parent_id)
    if name in children:
        return children[name]
    lower = name.lower()
    for cname, fid in children.items():
        if cname.lower() == lower:
            return fid
    return None


def resolve_inbox_folder_path(
    client: GraphClient, graph_user_id: str, path: str
) -> str:
    """Walk a `/`-separated Inbox-relative path (first segment may be at root)."""
    raw = (path or "").strip()
    if not raw or raw.lower() == "inbox" or raw == ".":
        return get_inbox_folder_id(client, graph_user_id)
    parts = [p for p in re.split(r"[/\\]+", raw) if p.strip()]
    if not parts:
        return get_inbox_folder_id(client, graph_user_id)
    current: str | None = None
    for i, part in enumerate(parts):
        seg = part.strip()
        if i == 0:
            current = get_folder_id_root_or_inbox_child(client, graph_user_id, seg)
        elif current:
            current = _get_child_folder_id(client, graph_user_id, current, seg)
        if not current:
            raise RuntimeError(
                f"Folder {seg!r} not found at step {i + 1}/{len(parts)} of {raw!r}."
            )
    return str(current)


def _folder_node(box: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": box.get("id"),
        "name": box.get("displayName") or "",
        "total": int(box.get("totalItemCount") or 0),
        "unread": int(box.get("unreadItemCount") or 0),
        "has_children": int(box.get("childFolderCount") or 0) > 0,
        "children": [],
    }


def get_child_folder_nodes(
    client: GraphClient, graph_user_id: str, parent_id: str
) -> list[dict[str, Any]]:
    """One level of child folders as tree nodes (children left for lazy loading)."""
    return [
        _folder_node(box)
        for box in _list_child_folders(client, graph_user_id, parent_id)
        if box.get("id")
    ]


def get_folder_tree(
    client: GraphClient, graph_user_id: str, *, max_depth: int = 2
) -> list[dict[str, Any]]:
    """Return the mailbox folder tree with per-folder counts (depth-limited)."""

    def walk(parent_boxes: list[dict[str, Any]], depth: int) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        for box in parent_boxes:
            fid = box.get("id")
            if not fid:
                continue
            node = _folder_node(box)
            if depth < max_depth and node["has_children"]:
                node["children"] = walk(
                    _list_child_folders(client, graph_user_id, str(fid)), depth + 1
                )
            nodes.append(node)
        return nodes

    return walk(_list_top_level_folders(client, graph_user_id), 1)


# --- message normalization (ported from _inbox_message_row) ---

def _body_plain(message: dict[str, Any], body_max_chars: int) -> str:
    body_obj = message.get("body") or {}
    raw = body_obj.get("content") or ""
    ctype = (body_obj.get("contentType") or "html").lower()
    if raw.strip():
        text = raw.strip() if ctype == "text" else BeautifulSoup(raw, "html.parser").get_text("\n", strip=True)
    else:
        text = (message.get("bodyPreview") or "").strip()
    if body_max_chars > 0 and len(text) > body_max_chars:
        return text[:body_max_chars] + "\n[truncated]"
    return text


def _attachment_summaries(message: dict[str, Any]) -> list[dict[str, Any]]:
    raw = message.get("attachments")
    if not raw:
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        if name:
            out.append({"name": name, "content_type": item.get("contentType") or ""})
    return out


def _message_row(message: dict[str, Any], body_max_chars: int) -> tuple[str, dict[str, Any]] | None:
    mid = message.get("id")
    if not mid:
        return None
    sender = message.get("sender") or message.get("from") or {}
    email_block = sender.get("emailAddress") or {}
    return mid, {
        "subject": message.get("subject") or "",
        "sender_name": email_block.get("name") or "",
        "sender_address": (email_block.get("address") or "").lower(),
        "timestamp": message.get("receivedDateTime") or "",
        "body": _body_plain(message, body_max_chars),
        "has_attachments": bool(message.get("hasAttachments")),
        "attachments": _attachment_summaries(message),
        "conversation_id": message.get("conversationId") or "",
    }


def _fetch_message_details(
    client: GraphClient,
    graph_user_id: str,
    message_id: str,
    *,
    include_attachments: bool,
) -> dict[str, Any]:
    """Fetch body (and optional attachment metadata) for one message."""
    mid = urllib.parse.quote(message_id, safe="")
    select = urllib.parse.quote("body,bodyPreview")
    endpoint = f"{_user_base(graph_user_id)}/messages/{mid}?$select={select}"
    if include_attachments:
        expand = urllib.parse.quote("attachments($select=name,contentType,size)")
        endpoint = f"{endpoint}&$expand={expand}"
    try:
        return client.request_json("GET", endpoint)
    except Exception as e:  # noqa: BLE001 - keep list row when one body fetch fails
        logger.warning("Graph body fetch failed for message %s: %s", message_id, e)
        return {}


def fetch_folder_messages(
    client: GraphClient,
    graph_user_id: str,
    folder_id: str,
    *,
    max_messages: int = 15,
    newest_first: bool = True,
    body_max_chars: int = 8000,
) -> dict[str, dict[str, Any]]:
    """Load up to ``max_messages`` from a folder, normalized for LLM input."""
    order = urllib.parse.quote("receivedDateTime desc" if newest_first else "receivedDateTime asc")
    fid = urllib.parse.quote(folder_id, safe="")
    top = max(1, min(int(max_messages), 999))
    # List headers only - fetching full bodies + attachments in one response often
    # produces multi‑100KB JSON that fails to parse (truncated or malformed).
    endpoint = (
        f"{_user_base(graph_user_id)}/mailFolders/{fid}/messages"
        f"?$top={top}&$orderby={order}"
        f"&$select=id,conversationId,subject,receivedDateTime,sender,from,hasAttachments,bodyPreview"
    )
    content = client.request_json("GET", endpoint)
    out: dict[str, dict[str, Any]] = {}
    for message in content.get("value") or []:
        mid = message.get("id")
        if not mid:
            continue
        details = _fetch_message_details(
            client, graph_user_id, str(mid),
            include_attachments=bool(message.get("hasAttachments")),
        )
        merged = {**message, **details}
        row = _message_row(merged, body_max_chars)
        if row:
            out[row[0]] = row[1]
    return out
